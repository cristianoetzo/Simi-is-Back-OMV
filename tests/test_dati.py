"""SMTP unificato, indice email, cartella backup e blocco durante il ripristino."""
import base64
import hashlib
import logging

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app import backup_service, config, smtp
from app.db import crea_session_factory
from app.main import create_app
from app.models import Impostazioni, Utente


@pytest.fixture(autouse=True)
def senza_smtp_ambiente(monkeypatch):
    for nome in ("HOST", "USER", "PASSWORD", "FROM", "PORT", "SECURITY", "KEY"):
        monkeypatch.delenv(f"RIEPILOGHI_SMTP_{nome}", raising=False)
    monkeypatch.delenv("RIEPILOGHI_SECRET", raising=False)
    monkeypatch.delenv("RIEPILOGHI_BACKUP_DIR", raising=False)


# ------------------------------------------------------------------ SMTP
def _salva_smtp(Session, password_cifrata):
    with Session() as db:
        imp = db.get(Impostazioni, 1)
        imp.smtp_host, imp.smtp_port, imp.smtp_security = "smtp.esempio.it", 465, "ssl"
        imp.smtp_username, imp.smtp_from = "utente", "app@esempio.it"
        imp.smtp_password_encrypted = password_cifrata
        db.commit()


def test_password_cifrata_con_vecchia_chiave_viene_migrata(tmp_path, monkeypatch):
    monkeypatch.setenv("RIEPILOGHI_DATA", str(tmp_path))
    url = f"sqlite:///{tmp_path / 'x.db'}"
    vecchia = Fernet(base64.urlsafe_b64encode(
        hashlib.sha256(config.secret_key().encode()).digest()))
    _salva_smtp(crea_session_factory(url, False), vecchia.encrypt(b"segreta").decode())

    app = create_app(db_url=url, secret="s", https=False, seed_zone=False)
    with app.state.Session() as db:
        cifrata = db.get(Impostazioni, 1).smtp_password_encrypted
        assert smtp.configurazione(db).password == "segreta"
    nuova = Fernet((tmp_path / "smtp.key").read_text().strip().encode())
    assert nuova.decrypt(cifrata.encode()) == b"segreta"

    # Cambiare secret.key non rende più illeggibile la password SMTP.
    (tmp_path / "secret.key").write_text("un-altra-chiave")
    with app.state.Session() as db:
        assert smtp.configurazione(db).password == "segreta"


def test_impostazioni_hanno_precedenza_sull_ambiente(app, monkeypatch):
    monkeypatch.setenv("RIEPILOGHI_SMTP_HOST", "smtp.ambiente.it")
    monkeypatch.setenv("RIEPILOGHI_SMTP_USER", "env")
    monkeypatch.setenv("RIEPILOGHI_SMTP_PASSWORD", "pw-env")
    with app.state.Session() as db:
        assert smtp.configurazione(db).origine == "ambiente"
    _salva_smtp(app.state.Session, smtp.cifra("pw-db"))
    with app.state.Session() as db:
        cfg = smtp.configurazione(db)
    assert (cfg.origine, cfg.host, cfg.password) == ("impostazioni", "smtp.esempio.it", "pw-db")


def test_recupero_password_usa_la_configurazione_salvata(app, monkeypatch):
    monkeypatch.setenv("RIEPILOGHI_PUBLIC_URL", "https://simi.esempio.it")
    _salva_smtp(app.state.Session, smtp.cifra("pw-db"))
    with app.state.Session() as db:
        db.query(Utente).filter_by(username="operatore").update({"email": "op@esempio.it"})
        db.commit()
    inviate = []
    monkeypatch.setattr(smtp, "invia", lambda cfg, dest, ogg, testo: inviate.append((cfg, dest, testo)))
    r = TestClient(app).post("/recupera-password", data={"email": "OP@esempio.it"})
    assert r.status_code == 200
    assert len(inviate) == 1
    cfg, dest, testo = inviate[0]
    assert cfg.origine == "impostazioni" and dest == ["op@esempio.it"]
    assert "https://simi.esempio.it/reimposta-password?token=" in testo


# ---------------------------------------------------------- indice email
def _db_con_email(tmp_path, emails):
    url = f"sqlite:///{tmp_path / 'e.db'}"
    crea_session_factory(url, False)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP INDEX IF EXISTS ix_utenti_email"))
        conn.execute(text("DROP INDEX IF EXISTS ix_utenti_email_lower"))
        for i, e in enumerate(emails):
            conn.execute(text("INSERT INTO utenti (username, password_hash, is_admin, attivo, "
                              "creato_il, email) VALUES (:u, 'x', 0, 1, '2026-01-01', :e)"),
                         {"u": f"u{i}", "e": e})
    return url, engine


def test_email_duplicate_non_bloccano_l_avvio(tmp_path, caplog):
    url, _ = _db_con_email(tmp_path, ["Mario@Esempio.it", "mario@esempio.it"])
    with caplog.at_level(logging.ERROR):
        crea_session_factory(url, False)
    assert "usata da più utenti" in caplog.text


def test_email_normalizzate_e_uniche(tmp_path):
    url, engine = _db_con_email(tmp_path, [" Mario@Esempio.it ", ""])
    crea_session_factory(url, False)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT email FROM utenti ORDER BY id")).scalars().all() == \
            ["mario@esempio.it", None]
        with pytest.raises(Exception):
            conn.execute(text("INSERT INTO utenti (username, password_hash, is_admin, attivo, "
                              "creato_il, email) VALUES ('x', 'x', 0, 1, '2026-01-01', "
                              "'MARIO@esempio.it')"))


# ---------------------------------------------------------------- backup
def test_cartella_backup_esterna(tmp_path, monkeypatch):
    monkeypatch.setenv("RIEPILOGHI_BACKUP_DIR", str(tmp_path / "altro-disco"))
    assert backup_service.backup_directory(tmp_path / "data") == tmp_path / "altro-disco"
    assert (tmp_path / "altro-disco").is_dir()


def test_backup_manuale_nella_cartella_esterna(admin, tmp_path, monkeypatch):
    monkeypatch.setenv("RIEPILOGHI_BACKUP_DIR", str(tmp_path / "esterni"))
    r = admin.post("/backup-database/crea", data={"csrf": admin.csrf})
    assert r.status_code == 303
    assert len(list((tmp_path / "esterni").glob("simi-is-back_manuale_*.db"))) == 1
    assert "esterni" in admin.get("/backup-database").text


def test_richieste_bloccate_durante_il_ripristino(app):
    client = TestClient(app)
    app.state.attivita["ripristino"] = True
    r = client.get("/healthz")
    assert r.status_code == 503 and r.headers["retry-after"] == "10"
    app.state.attivita["ripristino"] = False
    assert client.get("/healthz").status_code == 200
    assert app.state.attivita["in_corso"] == 0


def test_ripristino_completo_e_sblocco(admin, app, tmp_path):
    admin.post("/backup-database/crea", data={"csrf": admin.csrf})
    copia = next((tmp_path / "backups").glob("simi-is-back_manuale_*.db"))
    r = admin.post("/backup-database/ripristina",
                   data={"csrf": admin.csrf, "conferma": "RIPRISTINA"},
                   files={"file": ("copia.db", copia.read_bytes(), "application/octet-stream")})
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert app.state.attivita == {**app.state.attivita, "ripristino": False, "in_corso": 0}
    assert len(list((tmp_path / "backups").glob("simi-is-back_pre-ripristino_*.db"))) == 1
    assert TestClient(app).get("/healthz").status_code == 200
