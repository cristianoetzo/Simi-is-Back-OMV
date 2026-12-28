"""Divisione dei dipendenti con e senza ore SIMI, con i costi separati."""
import io
import re
from datetime import date

import openpyxl
import pytest

from app.confronto import EXPORT_MANCANTE, NESSUNA_ORA
from app.models import (CostoDipendente, CostoMese, Gruppo, GruppoMembro, Impostazioni, Mese,
                        SpesaVoce, SpeseMese)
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


def imposta_formazione(app, admin, attiva):
    """Salva i parametri di settembre dalla pagina del mese, con o senza la spunta."""
    with app.state.Session() as db:
        mid = db.query(Mese).filter_by(mese=9).one().id
    dati = {"csrf": admin.csrf, "sede": "Cagliari", "tariffa_giornaliera": "180",
            "tariffa_ca_or": "280", "tariffa_ss_nu": "330"}
    if attiva:
        dati["includi_formazione"] = "on"
    assert admin.post(f"/mesi/{mid}/parametri", data=dati).status_code == 303
    return admin.get(f"/mesi/{mid}").text


@pytest.fixture()
def senza_formazione(con_dati, admin):
    imposta_formazione(con_dati, admin, False)
    return con_dati


def test_formazione_ricevuta_retribuita_con_spunta(con_dati, admin):
    def settembre():
        with con_dati.state.Session() as db:
            d = _dati_report(db, 2026, 9)
        return d["tot_importi"], d["tot_costi"], d["tot_senza_ore"]
    # attiva di base: Bianchi ha 8 ore di formazione, quindi importo e costo contano
    assert settembre() == (360.0, 1200.0, 50.0)
    assert "Non contate" in imposta_formazione(con_dati, admin, False)
    assert settembre() == (180.0, 1000.0, 250.0)
    assert "Comprende 1 righe" in imposta_formazione(con_dati, admin, True)
    assert settembre() == (360.0, 1200.0, 50.0)


def test_nuovi_mesi_seguono_le_impostazioni(app, admin):
    r = admin.post("/impostazioni", data={
        "csrf": admin.csrf, "sede": "Cagliari", "tariffa_giornaliera": "180",
        "tariffa_ca_or": "280", "tariffa_ss_nu": "330"})
    assert r.status_code == 303
    admin.post("/mesi/carica", data={"csrf": admin.csrf},
               files={"file": ("e.csv", EXPORT.encode(), "text/csv")})
    with app.state.Session() as db:
        assert db.get(Impostazioni, 1).includi_formazione is False
        assert {m.includi_formazione for m in db.query(Mese)} == {False}


def test_costi_separati_nel_report(senza_formazione):
    with senza_formazione.state.Session() as db:
        d = _dati_report(db, 2026)
    assert {r["nome"]: r["costo"] for r in d["dipendenti"]} == {
        "Rossi Mario": 1000.0, "Bianchi Anna": 400.0}
    # senza la spunta, la sola «Formazione ricevuta» (Bianchi a settembre) non conta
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


def test_stessi_totali_in_tutte_le_pagine(senza_formazione, admin):
    for url in ("/report?anno=2026", "/dashboard?anno=2026", "/anni/2026"):
        testo = admin.get(url).text
        assert "1.400,00" in testo and "620,00" in testo, url
    wb = openpyxl.load_workbook(io.BytesIO(admin.get("/report/esporta.xlsx?anno=2026").content))
    assert wb.sheetnames == ["Sintesi", "Con ore SIMI", "Senza ore SIMI", "Anomalie"]
    assert wb["Sintesi"]["B3"].value == 1400 and wb["Sintesi"]["B5"].value == 620
    assert admin.get("/report/esporta.pdf?anno=2026").content.startswith(b"%PDF")
    scheda = admin.get("/lavoratore?nome=Bianchi%20Anna").text
    assert "Costo senza ore" in scheda and "200,00" in scheda


def test_differenza_e_margine_operativo_non_anomalia(con_dati, admin):
    with con_dati.state.Session() as db:
        d = _dati_report(db, 2026)
    # Importi meno costi con ore SIMI, anche se negativo; restano anomalie solo i dati mancanti.
    assert d["differenza"] == round(d["tot_importi"] - d["tot_costi"], 2) == -1060.0
    assert {a["tipo"] for a in d["anomalie"]} == {"Export SIMI mancante"}
    for url in ("/report?anno=2026", "/dashboard?anno=2026", "/anni/2026",
                "/lavoratore?nome=Rossi%20Mario"):
        testo = admin.get(url).text
        assert "Margine operativo" in testo and "Differenza" not in testo, url
    wb = openpyxl.load_workbook(io.BytesIO(admin.get("/report/esporta.xlsx?anno=2026").content))
    assert wb["Sintesi"]["A4"].value.startswith("Margine operativo")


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


def test_gruppo_con_lavoratori_senza_ore(con_dati, admin):
    with con_dati.state.Session() as db:
        s = SpeseMese(anno=2026, mese=9, nome_file="s.xlsx", caricato_da="admin")
        s.voci = [SpesaVoce(dipendente="Verdi Luca", dipendente_norm="verdi luca", categoria="Pasti",
                            data=date(2026, 9, 1), costo_cent=1000)]
        g = Gruppo(nome="Nord")
        g.membri = [GruppoMembro(collaboratore="Neri Paolo")]
        db.add_all([s, g, Gruppo(nome="Sud")])
        db.commit()
        gid = db.query(Gruppo).filter_by(nome="Sud").one().id
    pagina = admin.get(f"/gruppi/{gid}").text
    # una voce sola per chi è sia in SIMI sia nei PDF, con la grafia di SIMI
    assert re.findall(r'name="membri" value="([^"]+)"', pagina) == [
        "Bianchi Anna", "Rossi Mario", "Neri Paolo", "SECCHI GIOVANNI", "Verdi Luca"]
    scelti = ["Rossi Mario", "SECCHI GIOVANNI", "Verdi Luca", "Neri Paolo", "Inventato"]
    r = admin.post(f"/gruppi/{gid}", data={"csrf": admin.csrf, "nome": "Sud", "membri": scelti})
    assert r.status_code == 303
    assert admin.get(f"/gruppi/{gid}").text.count("checked") == 4
    # chi non ha ore non altera i totali del gruppo
    riga = re.search(r"<td>Sud</td>\s*<td class=\"n\">(\d+)</td>\s*<td class=\"n\">([^<]+)",
                     admin.get("/mesi/1").text)
    assert riga.groups() == ("1", "8,00")


def test_lavoratori_non_lascia_fuori_nessuno(con_dati, admin, operatore):
    """Chi è solo in note spese, gruppi o altri anni compare comunque tra i «senza ore»."""
    with con_dati.state.Session() as db:
        s = SpeseMese(anno=2026, mese=9, nome_file="s.xlsx", caricato_da="admin")
        s.voci = [SpesaVoce(dipendente="Verdi Luca", dipendente_norm="verdi luca", categoria="Pasti",
                            data=date(2026, 9, 1), costo_cent=1000)]
        g = Gruppo(nome="Sud")
        g.membri = [GruppoMembro(collaboratore="Neri Paolo")]
        db.add_all([s, g])
        db.commit()
    altro_anno = EXPORT.splitlines()[0] + "\n2025-05-01;Gialli Eva;Cagliari;08:00;16:00;;Formazione\n"
    admin.post("/mesi/carica", data={"csrf": admin.csrf},
               files={"file": ("x.csv", altro_anno.encode(), "text/csv")})

    con, senza = _gruppi(admin.get("/lavoratori?anno=2026").text)
    for nome in ("Verdi Luca", "Neri Paolo", "Gialli Eva", "SECCHI GIOVANNI"):
        assert nome in senza and nome not in con, nome
    con, senza = _gruppi(admin.get("/lavoratori").text)
    assert "Gialli Eva" in con and "Gialli Eva" not in senza
    # ogni collegamento porta a una scheda esistente
    for url in re.findall(r'href="(/lavoratore\?[^"]+)"', con + senza):
        assert admin.get(url).status_code == 200, url
    # note spese e PDF restano riservati
    testo = operatore.get("/lavoratori").text
    assert "Verdi Luca" not in testo and "SECCHI" not in testo and "Neri Paolo" in testo
