"""Aggiornamento di un database della versione 1.1 (prima delle migrazioni versionate)."""
import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from app import migrazioni
from app.main import create_app
from app.models import Base, Gruppo, Impostazioni, Mese
from app.security import hash_password
from tests.conftest import PASSWORD, accedi, csrf_da

SCHEMA_V11 = Path(__file__).parent / "dati" / "schema_v1_1.sql"


def crea_db_v11(percorso: Path) -> None:
    con = sqlite3.connect(percorso)
    con.executescript(SCHEMA_V11.read_text())
    con.executescript(f"""
        INSERT INTO utenti (id, username, password_hash, is_admin, attivo, creato_il, email)
            VALUES (1, 'admin', '{hash_password(PASSWORD)}', 1, 1, '2026-01-01', NULL);
        INSERT INTO impostazioni (id, sede, includi_viaggio, tariffa_giornaliera, tariffa_ca_or,
            tariffa_ss_nu, tariffa_predefinita, smtp_security)
            VALUES (1, 'Cagliari', 0, 182.5, 280.0, 330.1, 'CA-OR', 'ssl');
        INSERT INTO mesi (id, anno, mese, nome_file, caricato_da, caricato_il, sede,
            includi_viaggio, tariffa_giornaliera, tariffa_ca_or, tariffa_ss_nu, tariffa_predefinita)
            VALUES (1, 2026, 9, 'x.csv', 'admin', '2026-10-01', 'Cagliari', 0, 199.99, 280.0,
                    330.0, 'CA-OR');
        INSERT INTO righe (mese_id, collaboratore, data, citta, dalle, alle, viaggio, ore,
            tipologia_attivita) VALUES
            (1, 'Mario Rossi', '2026-09-01', 'Cagliari', '08:00', '16:00', 0, 8.0, ''),
            (1, 'Anna Bianchi', '2026-09-02', 'Sassari', '08:00', '12:00', 0, 4.0, '');
        INSERT INTO gruppi (id, nome, creato_il) VALUES (1, 'Sud', '2026-01-01');
        INSERT INTO gruppi_membri (gruppo_id, collaboratore) VALUES
            (1, 'Mario Rossi'), (1, 'ROSSI, Mario'), (1, 'Mario  Rossì');
    """)
    con.commit()
    con.close()


@pytest.fixture()
def app_v11(tmp_path, monkeypatch):
    monkeypatch.setenv("RIEPILOGHI_DATA", str(tmp_path))
    crea_db_v11(tmp_path / "v11.db")
    return create_app(db_url=f"sqlite:///{tmp_path / 'v11.db'}", secret="s", https=False,
                      seed_zone=False)


def test_versione_e_copia_di_sicurezza(app_v11, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'v11.db'}")
    with engine.connect() as conn:
        assert migrazioni.versione(conn) == migrazioni.VERSIONE_ATTUALE
        assert conn.execute(text("PRAGMA foreign_key_check")).all() == []
    assert len(list((tmp_path / "backups").glob("simi-is-back_pre-migrazione_*.db"))) == 1


def test_tariffe_convertite_in_centesimi(app_v11):
    with app_v11.state.Session() as db:
        imp, m = db.get(Impostazioni, 1), db.get(Mese, 1)
        assert (imp.tariffa_giornaliera_cent, imp.tariffa_ss_nu_cent) == (18250, 33010)
        assert (imp.tariffa_giornaliera, imp.tariffa_ss_nu) == (182.5, 330.1)
        assert m.tariffa_giornaliera_cent == 19999 and m.tariffa_giornaliera == 199.99
        assert imp.includi_formazione is True and m.includi_formazione is True


def test_gruppi_deduplicati_per_nome_normalizzato(app_v11):
    with app_v11.state.Session() as db:
        g = db.get(Gruppo, 1)
        assert [x.collaboratore_norm for x in g.membri] == ["mario rossi", "rossi mario"]


def test_app_funziona_dopo_la_migrazione(app_v11):
    admin = accedi(app_v11, "admin")
    pagina = admin.get("/mesi/1")
    assert pagina.status_code == 200
    assert "199,99" in pagina.text           # tariffa giornaliera del mese
    assert admin.get("/anni/2026").status_code == 200
    assert admin.get("/gruppi/1").status_code == 200


def test_seconda_partenza_non_rimigra(app_v11, tmp_path):
    create_app(db_url=f"sqlite:///{tmp_path / 'v11.db'}", secret="s", https=False,
               seed_zone=False)
    assert len(list((tmp_path / "backups").glob("simi-is-back_pre-migrazione_*.db"))) == 1


def test_database_piu_recente_rifiutato(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'n.db'}")
    migrazioni.aggiorna(engine, Base.metadata)
    with engine.begin() as conn:
        conn.execute(text("UPDATE schema_versione SET versione = 999"))
    with pytest.raises(RuntimeError, match="più recente"):
        migrazioni.aggiorna(engine, Base.metadata)


def test_ripristino_di_un_backup_v11(admin, tmp_path):
    vecchio = tmp_path / "vecchio.db"
    crea_db_v11(vecchio)
    r = admin.post("/backup-database/ripristina",
                   data={"csrf": admin.csrf, "conferma": "RIPRISTINA"},
                   files={"file": ("vecchio.db", vecchio.read_bytes(), "application/octet-stream")})
    assert r.status_code == 303 and r.headers["location"] == "/login", r.text
    nuovo = accedi(admin.app, "admin")
    assert nuovo.get("/mesi/1").status_code == 200


def test_gruppo_con_grafie_diverse(admin, app):
    """Il gruppo riconosce il lavoratore anche se l'export cambia maiuscole o accenti."""
    csv = ("Data;Collaboratore;Città;Dalle;Alle\n"
           "2026-09-01;ROSSI Mario;Cagliari;08:00;16:00\n").encode()
    admin.post("/mesi/carica", data={"csrf": admin.csrf},
               files={"file": ("x.csv", csv, "text/csv")})
    with app.state.Session() as db:
        g = Gruppo(nome="Sud")
        from app.models import GruppoMembro
        g.membri = [GruppoMembro(collaboratore="Rossi Mario")]
        db.add(g)
        db.commit()
    assert "Sud" in admin.get("/lavoratore?nome=ROSSI%20Mario").text
    pagina = admin.get("/gruppi/1").text
    assert pagina.count('name="membri"') == 1 and "checked" in pagina
    assert csrf_da(pagina)


