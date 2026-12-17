"""Backup e ripristino: rotazione, download, controlli sul file da ripristinare."""
import os
import sqlite3
import time

import pytest

from app import backup_service


@pytest.fixture(autouse=True)
def senza_variabili(monkeypatch):
    for nome in ("BACKUP_DIR", "BACKUP_RETENTION", "BACKUP_INTERVAL_HOURS"):
        monkeypatch.delenv(f"RIEPILOGHI_{nome}", raising=False)


def db_di_prova(percorso):
    con = sqlite3.connect(percorso)
    con.execute("CREATE TABLE t (x)")
    con.execute("INSERT INTO t VALUES (1)")
    con.commit()
    con.close()
    return percorso


# ------------------------------------------------------------------ servizio
def test_backup_verificato_e_rotazione(tmp_path, monkeypatch):
    monkeypatch.setenv("RIEPILOGHI_BACKUP_RETENTION", "2")
    sorgente = db_di_prova(tmp_path / "app.db")
    creati = []
    for i in range(3):
        creati.append(backup_service.create_sqlite_backup(sorgente, tmp_path, "manuale"))
        os.utime(creati[-1], (time.time() + i, time.time() + i))
    rimasti = {b["name"] for b in backup_service.list_backups(tmp_path)}
    assert rimasti == {creati[1].name, creati[2].name}
    con = sqlite3.connect(creati[2])
    assert con.execute("SELECT x FROM t").fetchone() == (1,)
    con.close()
    assert oct(creati[2].stat().st_mode & 0o777) == "0o600"


def test_tipo_di_backup_sconosciuto_diventa_manuale(tmp_path):
    b = backup_service.create_sqlite_backup(db_di_prova(tmp_path / "a.db"), tmp_path, "../x")
    assert b.name.startswith("simi-is-back_manuale_")


def test_backup_automatico_solo_quando_scade_l_intervallo(tmp_path):
    sorgente = db_di_prova(tmp_path / "app.db")
    primo = backup_service.backup_if_due(sorgente, tmp_path)
    assert primo is not None and "_automatico_" in primo.name
    assert backup_service.backup_if_due(sorgente, tmp_path) is None
    vecchio = time.time() - 25 * 3600
    os.utime(primo, (vecchio, vecchio))
    assert backup_service.backup_if_due(sorgente, tmp_path) is not None


@pytest.mark.parametrize("valore, atteso", [("0", 1), ("1000", 365), ("abc", 14), ("7", 7)])
def test_retention_limitata(monkeypatch, valore, atteso):
    monkeypatch.setenv("RIEPILOGHI_BACKUP_RETENTION", valore)
    assert backup_service.backup_retention() == atteso


@pytest.mark.parametrize("valore, atteso", [("0", 1), ("9999", 720), ("x", 24)])
def test_intervallo_limitato(monkeypatch, valore, atteso):
    monkeypatch.setenv("RIEPILOGHI_BACKUP_INTERVAL_HOURS", valore)
    assert backup_service.backup_interval_hours() == atteso


@pytest.mark.parametrize("nome", ["../simi-is-back_x.db", "altro.db", "simi-is-back_x.txt",
                                  "simi-is-back_assente.db"])
def test_nomi_di_backup_rifiutati(tmp_path, nome):
    with pytest.raises((ValueError, FileNotFoundError)):
        backup_service.get_backup_path(tmp_path, nome)


def test_database_assente(tmp_path):
    with pytest.raises(FileNotFoundError):
        backup_service.create_sqlite_backup(tmp_path / "manca.db", tmp_path)


# -------------------------------------------------------------------- pagine
def ripristina(client, contenuto, nome="copia.db", conferma="RIPRISTINA"):
    return client.post("/backup-database/ripristina",
                       data={"csrf": client.csrf, "conferma": conferma},
                       files={"file": (nome, contenuto, "application/octet-stream")})


def test_crea_elenca_e_scarica_backup(admin, tmp_path):
    admin.post("/backup-database/crea", data={"csrf": admin.csrf})
    pagina = admin.get("/backup-database").text
    assert "Backup creato e verificato" in pagina
    nome = next((tmp_path / "backups").glob("simi-is-back_manuale_*.db")).name
    assert nome in pagina
    r = admin.get(f"/backup-database/scarica/{nome}")
    assert r.status_code == 200 and r.content.startswith(b"SQLite format 3")
    assert admin.get("/backup-database/scarica/simi-is-back_nessuno.db").status_code == 404


def test_esporta_database_completo(admin):
    r = admin.get("/backup-database/esporta")
    assert r.status_code == 200 and r.content.startswith(b"SQLite format 3")
    assert 'filename="Simi-is-Back_' in r.headers["content-disposition"]


@pytest.mark.parametrize("contenuto, nome, conferma, messaggio", [
    (b"x", "copia.db", "ripristina", "scrivi RIPRISTINA"),
    (b"x", "copia.zip", "RIPRISTINA", "Seleziona un file database"),
    (b"", "copia.db", "RIPRISTINA", "File vuoto"),
    (b"non sono un database", "copia.db", "RIPRISTINA", "Ripristino non eseguito"),
])
def test_ripristino_rifiutato(admin, contenuto, nome, conferma, messaggio):
    r = ripristina(admin, contenuto, nome, conferma)
    assert r.headers["location"] == "/backup-database"
    assert messaggio in admin.get("/backup-database").text


def test_ripristino_di_un_database_estraneo(admin, tmp_path):
    estraneo = db_di_prova(tmp_path / "estraneo.db").read_bytes()
    ripristina(admin, estraneo)
    assert "mancano tabelle obbligatorie" in admin.get("/backup-database").text


def test_ripristino_senza_amministratori(admin, tmp_path):
    admin.post("/backup-database/crea", data={"csrf": admin.csrf})
    copia = next((tmp_path / "backups").glob("simi-is-back_manuale_*.db"))
    con = sqlite3.connect(copia)
    con.execute("UPDATE utenti SET is_admin = 0")
    con.commit()
    con.close()
    ripristina(admin, copia.read_bytes())
    assert "non contiene un amministratore attivo" in admin.get("/backup-database").text


def test_ripristino_di_una_versione_piu_recente(admin, tmp_path):
    admin.post("/backup-database/crea", data={"csrf": admin.csrf})
    copia = next((tmp_path / "backups").glob("simi-is-back_manuale_*.db"))
    con = sqlite3.connect(copia)
    con.execute("UPDATE schema_versione SET versione = 999")
    con.commit()
    con.close()
    ripristina(admin, copia.read_bytes())
    assert "versione più recente" in admin.get("/backup-database").text
