"""Divisione dei dipendenti con e senza ore SIMI, con i costi separati."""
import io

import openpyxl
import pytest

from app.confronto import EXPORT_MANCANTE, NESSUNA_ORA
from app.models import CostoDipendente, CostoMese
from app.routes.report import _dati_report

EXPORT = """Data;Collaboratore;Città;Dalle;Alle;Tipologia;Tipologia Attività
2026-09-01;Rossi Mario;Cagliari;08:00;16:00;;Formazione
2026-09-01;Bianchi Anna;Cagliari;08:00;16:00;;Formazione ricevuta
2026-10-01;Bianchi Anna;Cagliari;08:00;16:00;;Formazione
"""
COSTI = {9: [("ROSSI MARIO", 100_000), ("BIANCHI ANNA", 20_000), ("SECCHI GIOVANNI", 5_000)],
         10: [("ROSSI MARIO", 30_000), ("BIANCHI ANNA", 40_000)],
         11: [("ROSSI MARIO", 7_000)]}        # PDF senza export SIMI


@pytest.fixture()
def con_dati(app, admin):
    r = admin.post("/mesi/carica", data={"csrf": admin.csrf},
                   files={"file": ("e.csv", EXPORT.encode(), "text/csv")})
    assert r.status_code == 303
    with app.state.Session() as db:
        for mese, voci in COSTI.items():
            c = CostoMese(anno=2026, mese=mese, ditta="D", nome_file="c.pdf", caricato_da="admin")
            c.voci = [CostoDipendente(codice=str(i), nome=n, totale_cent=t)
                      for i, (n, t) in enumerate(voci)]
            db.add(c)
        db.commit()
    return app


def test_costi_separati_nel_report(con_dati):
    with con_dati.state.Session() as db:
        d = _dati_report(db, 2026)
    assert {r["nome"]: r["costo"] for r in d["dipendenti"]} == {
        "Rossi Mario": 1000.0, "Bianchi Anna": 400.0}
    # la sola «Formazione ricevuta» (Bianchi a settembre) non è un'ora lavorata
    assert [(r["periodo"], r["nome"], r["costo"], r["motivo"])
            for r in d["dipendenti_senza_ore"]] == [
        ("Settembre 2026", "BIANCHI ANNA", 200.0, NESSUNA_ORA),
        ("Settembre 2026", "SECCHI GIOVANNI", 50.0, NESSUNA_ORA),
        ("Ottobre 2026", "ROSSI MARIO", 300.0, NESSUNA_ORA),
        ("Novembre 2026", "ROSSI MARIO", 70.0, EXPORT_MANCANTE)]
    assert (d["tot_costi"], d["tot_senza_ore"]) == (1400.0, 620.0)
    assert d["tot_costi"] + d["tot_senza_ore"] == sum(
        t for voci in COSTI.values() for _, t in voci) / 100
    assert [r["costi_senza_ore"] for r in d["mensili"]] == [250.0, 300.0, 70.0]


def test_stessi_totali_in_tutte_le_pagine(con_dati, admin):
    for url in ("/report?anno=2026", "/dashboard?anno=2026", "/anni/2026"):
        testo = admin.get(url).text
        assert "1.400,00" in testo and "620,00" in testo, url
    wb = openpyxl.load_workbook(io.BytesIO(admin.get("/report/esporta.xlsx?anno=2026").content))
    assert wb.sheetnames == ["Sintesi", "Con ore SIMI", "Senza ore SIMI", "Anomalie"]
    assert wb["Sintesi"]["B3"].value == 1400 and wb["Sintesi"]["B5"].value == 620
    assert admin.get("/report/esporta.pdf?anno=2026").content.startswith(b"%PDF")
    scheda = admin.get("/lavoratore?nome=Bianchi%20Anna").text
    assert "Costo senza ore" in scheda and "200,00" in scheda


def _gruppi(testo):
    con, senza = testo.split('id="lavoratori-senza-ore"')
    return con, senza


def test_lavoratori_divisi_nel_periodo(con_dati, admin, operatore):
    con, senza = _gruppi(admin.get("/lavoratori?anno=2026").text)
    assert "Rossi Mario" in con and "Bianchi Anna" in con
    assert "SECCHI GIOVANNI" in senza and "50,00" in senza
    assert "ROSSI MARIO" not in senza and "BIANCHI ANNA" not in senza
    _, senza = _gruppi(admin.get("/lavoratori?q=rossi").text)
    assert "SECCHI" not in senza
    # nomi e costi dei PDF non arrivano a chi non è amministratore
    testo = operatore.get("/lavoratori").text
    assert "SECCHI" not in testo and "Costo del personale" not in testo
