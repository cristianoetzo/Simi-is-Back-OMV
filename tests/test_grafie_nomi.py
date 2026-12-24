"""Stesso lavoratore con grafie diverse nell'export o con più matricole nel PDF."""
from datetime import date

import pytest

from app import calcolo
from app.confronto import Archivio
from app.models import CostoDipendente, CostoMese, Mese, Riga, SceltaTrasferta
from app.routes.anni import _anno
from app.routes.lavoratori import _scheda
from app.routes.report import _dati_report


@pytest.fixture()
def dati(app):
    def mese(numero, *righe):
        return Mese(anno=2026, mese=numero, sede="Cagliari", tariffa_giornaliera=100,
                    tariffa_ca_or=150, tariffa_ss_nu=200, righe=[
                        Riga(collaboratore=n, data=date(2026, numero, g), citta=c, ore=8)
                        for n, g, c in righe])

    with app.state.Session() as db:
        db.add_all([
            mese(9, ("Mario Rossi", 1, "Cagliari"), ("Anna Bianchi", 1, "Cagliari"),
                 ("ANNA BIANCHI", 2, "Cagliari"), ("ANNA BIANCHI", 3, "Oristano")),
            mese(10, ("BIANCHI", 1, "Cagliari"), ("ANNA BIANCHI", 1, "Cagliari")),
            CostoMese(anno=2026, mese=9, voci=[
                CostoDipendente(codice="1", nome="MARIO ROSSI", totale_cent=100000),
                CostoDipendente(codice="2", nome="MARIO ROSSI", totale_cent=50000),
                CostoDipendente(codice="3", nome="ANNA BIANCHI", totale_cent=70000)])])
        db.commit()
        yield db


def test_scheda_e_report_coincidono(dati):
    report = {calcolo.chiave_nome(r["nome"]): r for r in _dati_report(dati, 2026)["dipendenti"]}
    for nome, importo, costo in (("Mario Rossi", 100, 1500), ("Anna Bianchi", 450, 700)):
        tot = _scheda(dati, nome, True)["complessivo"]
        r = report[calcolo.chiave_nome(nome)]
        assert (tot["Importo totale"], tot["costo_pdf"]) == (importo, costo)
        assert (r["importo"], r["costo"]) == (importo, costo)


def test_riepilogo_annuale_una_riga_per_persona(dati):
    d = _anno(Archivio(dati), 2026, True)
    assert [calcolo.chiave_nome(n) for n in d["riep"]["Collaboratore"]] == [
        "anna bianchi", "bianchi", "mario rossi"]
    assert list(d["matrice"]["Collaboratore"]) == list(d["riep"]["Collaboratore"])
    assert list(d["matrice"]["Totale"]) == [32.0, 8.0, 8.0]


def test_scelta_manuale_vale_per_tutte_le_grafie(dati, admin):
    invio = dict(csrf=admin.csrf, collaboratore="Anna Bianchi", data="2026-09-03", citta="Oristano")
    assert admin.post("/mesi/1/trasferta", data={**invio, "tariffa": "SS-NU"}).status_code == 303
    assert admin.post("/mesi/1/trasferta", data={**invio, "tariffa": "SS-NU"}).status_code == 303
    assert len(dati.query(SceltaTrasferta).all()) == 1
    assert _scheda(dati, "Anna Bianchi", True)["complessivo"]["Importo trasferta"] == 200
    assert 'class="manuale"' in admin.get("/mesi/1").text
    admin.post("/mesi/1/trasferta", data={**invio, "tariffa": ""})
    dati.expire_all()
    assert dati.query(SceltaTrasferta).all() == []


def test_grafia_mostrata():
    assert calcolo.grafia_unica(["ANNA B", "Anna B", "ROSSI", "ROSSI", "Rossi"]) == {
        "ANNA B": "Anna B", "Anna B": "Anna B", "ROSSI": "ROSSI", "Rossi": "ROSSI"}
