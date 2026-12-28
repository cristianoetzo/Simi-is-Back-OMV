"""Fotografia delle pagine principali su un insieme di dati realistico.

Serve da rete di sicurezza per i refactoring: se un numero o un testo cambia in
dashboard, report, riepiloghi o schede, il test lo segnala. Dopo una modifica
voluta, rigenera le fotografie con:  AGGIORNA_GOLDEN=1 pytest tests/test_caratterizzazione.py
"""
import io
import os
import re
from datetime import datetime
from pathlib import Path

import openpyxl
import pytest

from app.main import create_app
from app.models import (AuditEvento, CostoDipendente, CostoMese, Gruppo, GruppoMembro, Mese,
                        Utente)
from app.security import hash_password
from tests.conftest import PASSWORD, accedi

GOLDEN = Path(__file__).parent / "golden"
DATA_FISSA = datetime(2026, 12, 1, 9, 30)

RIGHE = [
    # Data, Collaboratore, Città, Dalle, Alle, Tipologia, Tipologia Attività
    ("2026-09-01", "Mario Rossi", "Cagliari", "08:00", "12:00", "", "Formazione"),
    ("2026-09-01", "Mario Rossi", "Cagliari", "13:00", "17:30", "", "Formazione"),
    ("2026-09-02", "Mario Rossi", "Oristano", "08:00", "10:00", "Viaggio", "Formazione"),
    ("2026-09-02", "Mario Rossi", "Oristano", "10:00", "16:00", "", "Formazione"),
    ("2026-09-03", "Anna Bianchi", "Sassari", "09:00", "18:00", "", "Formazione"),
    ("2026-09-04", "Anna Bianchi", "Nuoro", "09:00", "13:00", "", "Formazione ricevuta"),
    ("2026-09-05", "Luca Verdi", "Cagliari", "08:00", "14:00", "", "Formazione"),
    ("2026-10-01", "Mario Rossi", "Iglesias", "08:00", "16:00", "", "Formazione"),
    ("2026-10-02", "Anna Bianchi", "Alghero", "08:00", "16:00", "", "Formazione"),
    ("2026-10-03", "Anna Bianchi", "Cagliari", "08:00", "12:15", "", "Formazione"),
    ("2026-10-04", "Paolo Neri", "Olbia", "07:30", "19:00", "", "Formazione"),
    ("2026-11-02", "Luca Verdi", "Carbonia", "08:00", "17:00", "", "Formazione"),
    ("2026-11-03", "Mario Rossi", "Cagliari", "08:00", "12:00", "", "Formazione"),
]
COSTI = {
    9: [("001", "ROSSI MARIO", 152_345), ("002", "BIANCHI ANNA", 98_010),
        ("009", "SECCHI GIOVANNI", 50_000)],
    10: [("001", "Rossi Mario", 140_000), ("003", "Neri Paolo", 70_055)],
    12: [("001", "Rossi Mario", 120_000)],          # PDF senza export SIMI
}


def _csv() -> bytes:
    righe = ["Data;Collaboratore;Città;Dalle;Alle;Tipologia;Tipologia Attività"]
    righe += [";".join(r) for r in RIGHE]
    return ("\n".join(righe) + "\n").encode()


@pytest.fixture(scope="module")
def dati(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("golden")
    mp = pytest.MonkeyPatch()
    mp.setenv("RIEPILOGHI_DATA", str(tmp))
    app = create_app(db_url=f"sqlite:///{tmp / 'g.db'}", secret="s", https=False, seed_zone=False)
    with app.state.Session() as db:
        db.add(Utente(username="admin", password_hash=hash_password(PASSWORD), is_admin=True))
        db.add(Utente(username="operatore", password_hash=hash_password(PASSWORD)))
        db.commit()
    admin = accedi(app, "admin")
    r = admin.post("/mesi/carica", data={"csrf": admin.csrf},
                   files={"file": ("export.csv", _csv(), "text/csv")})
    assert r.status_code == 303
    with app.state.Session() as db:
        for mese, voci in COSTI.items():
            cm = CostoMese(anno=2026, mese=mese, ditta="Ditta di prova", nome_file="c.pdf",
                           caricato_da="admin", caricato_il=DATA_FISSA)
            cm.voci = [CostoDipendente(codice=c, nome=n, totale_cent=t) for c, n, t in voci]
            db.add(cm)
        g = Gruppo(nome="Sud", creato_il=DATA_FISSA)
        g.membri = [GruppoMembro(collaboratore="Mario Rossi"), GruppoMembro(collaboratore="Luca Verdi")]
        db.add(g)
        for m in db.query(Mese):
            m.caricato_il = DATA_FISSA
        db.commit()
        settembre = db.query(Mese).filter_by(mese=9).one().id
    # una scelta manuale di tariffa
    admin.post(f"/mesi/{settembre}/trasferta",
               data={"csrf": admin.csrf, "collaboratore": "Anna Bianchi", "data": "2026-09-03",
                     "citta": "Sassari", "tariffa": "CA-OR"})
    with app.state.Session() as db:
        db.query(AuditEvento).delete()
        db.commit()
    yield app, settembre
    mp.undo()


def _normalizza(html: str) -> str:
    html = re.sub(r'name="csrf" value="[^"]+"', 'name="csrf" value="X"', html)
    html = re.sub(r'content="[A-Za-z0-9_-]{30,}"', 'content="X"', html)
    # Il numero di versione cambia a ogni rilascio: non fa parte della fotografia.
    html = re.sub(r"Versione <strong>[^<]+</strong>", "Versione <strong>X</strong>", html)
    return html


def _xlsx(contenuto: bytes) -> str:
    wb = openpyxl.load_workbook(io.BytesIO(contenuto))
    return "\n".join(f"{ws.title}!{c.coordinate}={c.value!r}"
                     for ws in wb for row in ws.iter_rows() for c in row if c.value is not None)


def _confronta(nome: str, testo: str) -> None:
    file = GOLDEN / f"{nome}.txt"
    if os.environ.get("AGGIORNA_GOLDEN") or not file.exists():
        file.write_text(testo, encoding="utf-8")
        return
    atteso = file.read_text(encoding="utf-8")
    assert testo == atteso, f"{nome}: il contenuto è cambiato rispetto alla fotografia"


PAGINE = [
    "/dashboard?anno=2026", "/mesi", "/mesi/{settembre}", "/anni/2026", "/lavoratori",
    "/lavoratori?anno=2026", "/lavoratore?nome=Mario%20Rossi", "/lavoratore?nome=Anna%20Bianchi",
    "/report?anno=2026", "/report?anno=2026&mese=9", "/report?anno=2026&mese=10",
    "/costi", "/gruppi",
]
EXCEL = [
    "/mesi/{settembre}/esporta.xlsx", "/anni/2026/esporta.xlsx",
    "/lavoratore/esporta.xlsx?nome=Mario%20Rossi", "/report/esporta.xlsx?anno=2026",
    "/report/esporta.xlsx?anno=2026&mese=10",
]


def _nome(ruolo, url):
    return ruolo + "_" + re.sub(r"[^A-Za-z0-9]+", "_", url).strip("_")


@pytest.mark.parametrize("ruolo", ["admin", "operatore"])
def test_pagine(dati, ruolo):
    app, settembre = dati
    client = accedi(app, ruolo)
    for url in PAGINE:
        r = client.get(url.format(settembre=settembre))
        if r.status_code == 403:
            continue
        assert r.status_code == 200, url
        _confronta(_nome(ruolo, url), _normalizza(r.text))


@pytest.mark.parametrize("ruolo", ["admin", "operatore"])
def test_excel(dati, ruolo):
    app, settembre = dati
    client = accedi(app, ruolo)
    for url in EXCEL:
        r = client.get(url.format(settembre=settembre))
        if r.status_code == 403:
            continue
        assert r.status_code == 200, url
        _confronta(_nome(ruolo, url) + "_xlsx", _xlsx(r.content))


def test_pdf_report(dati):
    app, _ = dati
    r = accedi(app, "admin").get("/report/esporta.pdf?anno=2026")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")


def test_csv_mese(dati):
    app, settembre = dati
    for ruolo in ("admin", "operatore"):
        r = accedi(app, ruolo).get(f"/mesi/{settembre}/esporta.csv")
        _confronta(f"{ruolo}_csv_settembre", r.content.decode("utf-8-sig"))
