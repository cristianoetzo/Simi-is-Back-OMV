"""Fixture comuni: app su un database SQLite temporaneo e client già autenticati."""
import re

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import Utente
from app.security import hash_password

PASSWORD = "Password-di-prova-123!"


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("RIEPILOGHI_DATA", str(tmp_path))
    applicazione = create_app(db_url=f"sqlite:///{tmp_path / 'test.db'}",
                              secret="chiave-di-test", https=False, seed_zone=False)
    with applicazione.state.Session() as db:
        db.add(Utente(username="admin", password_hash=hash_password(PASSWORD), is_admin=True))
        db.add(Utente(username="operatore", password_hash=hash_password(PASSWORD)))
        db.commit()
    return applicazione


def csrf_da(html: str) -> str:
    trovato = re.search(r'name="csrf" value="([^"]+)"', html)
    assert trovato, "token CSRF non trovato nella pagina"
    return trovato.group(1)


def accedi(app, username: str) -> TestClient:
    client = TestClient(app, follow_redirects=False)
    r = client.post("/login", data={"username": username, "password": PASSWORD})
    assert r.status_code == 303, r.text
    client.csrf = csrf_da(client.get("/account").text)
    return client


@pytest.fixture()
def admin(app):
    with accedi(app, "admin") as c:
        yield c


@pytest.fixture()
def operatore(app):
    with accedi(app, "operatore") as c:
        yield c
