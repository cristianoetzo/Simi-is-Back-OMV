"""Accesso, CSRF, permessi per ruolo e revoca delle sessioni."""
import pytest

from tests.conftest import PASSWORD, accedi

NUOVA = "Nuova-password-456!"


def test_healthz(app):
    from fastapi.testclient import TestClient
    assert TestClient(app).get("/healthz").json() == {"stato": "ok"}


def test_pagine_protette_senza_login(app):
    from fastapi.testclient import TestClient
    client = TestClient(app, follow_redirects=False)
    for url in ("/dashboard", "/mesi", "/utenti", "/account"):
        r = client.get(url)
        assert r.status_code == 303 and r.headers["location"] == "/login", url


def test_login_errato(app):
    from fastapi.testclient import TestClient
    r = TestClient(app).post("/login", data={"username": "admin", "password": "sbagliata"})
    assert r.status_code == 401


def test_blocco_dopo_troppi_tentativi(app):
    from fastapi.testclient import TestClient
    client = TestClient(app)
    for _ in range(5):
        client.post("/login", data={"username": "admin", "password": "sbagliata"})
    r = client.post("/login", data={"username": "admin", "password": PASSWORD})
    assert r.status_code == 429


def test_post_senza_csrf_rifiutato(admin):
    assert admin.post("/logout").status_code == 403
    assert admin.post("/logout", data={"csrf": "falso"}).status_code == 403
    assert admin.post("/logout", data={"csrf": admin.csrf}).status_code == 303


def test_admin_rimossa(admin):
    # La vecchia rotta /admin rispondeva sempre 500: ora non esiste più.
    assert admin.get("/admin").status_code == 404


@pytest.mark.parametrize("url", [
    "/storico-attivita", "/report", "/costi", "/zone", "/zone/esporta.csv", "/impostazioni",
    "/backup-database", "/utenti",
])
def test_operatore_non_vede_le_pagine_admin(operatore, admin, url):
    assert operatore.get(url).status_code == 403
    assert admin.get(url).status_code == 200


@pytest.mark.parametrize("url", ["/dashboard", "/mesi", "/import", "/lavoratori", "/gruppi",
                                 "/account"])
def test_pagine_comuni(operatore, url):
    assert operatore.get(url).status_code == 200


def test_cambio_password_chiude_le_altre_sessioni(app):
    pc, telefono = accedi(app, "operatore"), accedi(app, "operatore")
    r = pc.post("/account", data={"csrf": pc.csrf, "attuale": PASSWORD, "nuova": NUOVA})
    assert r.status_code == 303
    assert pc.get("/account").status_code == 200                 # la sessione corrente resta
    r = telefono.get("/account")
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_reimpostazione_admin_chiude_le_sessioni_dell_utente(app, admin):
    operatore = accedi(app, "operatore")
    with app.state.Session() as db:
        from sqlalchemy import select

        from app.models import Utente
        uid = db.scalar(select(Utente.id).where(Utente.username == "operatore"))
    r = admin.post(f"/utenti/{uid}/password", data={"csrf": admin.csrf, "password": NUOVA})
    assert r.status_code == 303
    assert operatore.get("/account").status_code == 303
    assert admin.get("/account").status_code == 200


def test_admin_che_reimposta_la_propria_password_resta_collegato(app, admin):
    with app.state.Session() as db:
        from sqlalchemy import select

        from app.models import Utente
        uid = db.scalar(select(Utente.id).where(Utente.username == "admin"))
    admin.post(f"/utenti/{uid}/password", data={"csrf": admin.csrf, "password": NUOVA})
    assert admin.get("/account").status_code == 200


def test_hash_legacy_convertito_al_login(app):
    import hashlib

    from sqlalchemy import select

    from app.models import Utente
    from app.security import LEGACY_PASSWORD_SECRET
    legacy = hashlib.sha256((PASSWORD + LEGACY_PASSWORD_SECRET).encode()).hexdigest()
    with app.state.Session() as db:
        db.scalar(select(Utente).where(Utente.username == "operatore")).password_hash = legacy
        db.commit()
    client = accedi(app, "operatore")
    assert client.get("/account").status_code == 200
    with app.state.Session() as db:
        h = db.scalar(select(Utente.password_hash).where(Utente.username == "operatore"))
    assert h.startswith("pbkdf2_sha256$")
