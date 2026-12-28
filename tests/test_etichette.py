"""Etichette modificabili dagli amministratori."""
import io
import re

import openpyxl
import pytest

from app import etichette
from app.etichette import Traduttore, codice, pulisci, scomponi
from app.excel import nome_foglio
from app.models import CostoDipendente, CostoMese, Etichetta, Gruppo, GruppoMembro
from app.routes.etichette import catalogo
from app.web import templates
from tests.conftest import accedi

CSV = ("Data;Collaboratore;Città;Dalle;Alle\n"
       "2026-09-01;Mario Rossi;Cagliari;08:00;16:00\n"
       "2026-09-02;Mario Rossi;Sassari;08:00;16:00\n"
       "2026-09-02;Luca Verdi;Cagliari;08:00;16:00\n").encode()


def carica(admin):
    r = admin.post("/mesi/carica", data={"csrf": admin.csrf},
                   files={"file": ("export.csv", CSV, "text/csv")})
    assert r.status_code == 303
    return r.headers["location"]


def salva(client, testi: dict[str, str], **extra):
    return client.post("/etichette", data={"csrf": client.csrf, **extra,
                                           **{codice(k): v for k, v in testi.items()}})


def fogli(risposta):
    assert risposta.status_code == 200
    return openpyxl.load_workbook(io.BytesIO(risposta.content))


@pytest.fixture()
def dati(app, admin):
    """Un mese con ore, gruppo, costi (anche senza ore) e un secondo mese solo con costi."""
    mese = carica(admin)
    with app.state.Session() as db:
        for n, nomi in ((9, ["Mario Rossi", "Anna Bianchi"]), (10, ["Mario Rossi"])):
            cm = CostoMese(anno=2026, mese=n, ditta="Prova")
            cm.voci = [CostoDipendente(codice=str(i), nome=x, totale_cent=10_000)
                       for i, x in enumerate(nomi)]
            db.add(cm)
        g = Gruppo(nome="Sud")
        g.membri = [GruppoMembro(collaboratore="Mario Rossi")]
        db.add(g)
        db.commit()
    return mese


@pytest.mark.parametrize("testo, atteso", [
    ("Margine operativo (€)", ("", "Margine operativo", " (€)")),
    (" · Ore di\n  viaggio: ", (" · ", "Ore di viaggio", ": ")),
    ("← Storico mesi", ("← ", "Storico mesi", "")),
    ("Totale (", ("", "Totale", " (")),
    ("Trasferta CA-OR (€/giornata) ", ("", "Trasferta CA-OR (€/giornata)", " ")),
    (" ).", (" ).", "", "")), ("—", ("—", "", "")),
])
def test_scomponi(testo, atteso):
    assert scomponi(testo) == atteso


def test_traduttore_conserva_bordi_e_valori_non_testuali():
    et = Traduttore({"Margine operativo": "Utile"})
    assert et("Margine operativo (€)") == "Utile (€)"
    assert et("Altro") == "Altro" and et(12.5) == 12.5
    assert pulisci("  a\n b\x07 ") == "a b"


def test_nome_foglio_valido_e_senza_doppioni():
    assert nome_foglio("Ore/mese: [x]", []) == "Ore mese   x"
    assert nome_foglio("a" * 40, ["A" * 31]) == "a" * 27 + " 2"
    assert nome_foglio("?", []) == "Foglio"


def test_solo_amministratori(operatore):
    assert operatore.get("/etichette").status_code == 403
    assert salva(operatore, {"Mesi": "X"}).status_code == 403
    assert operatore.post("/etichette/ripristina",
                          data={"csrf": operatore.csrf}).status_code == 403
    assert "/etichette" not in operatore.get("/mesi").text


def test_csrf(admin):
    assert admin.post("/etichette", data={"csrf": "x", codice("Mesi"): "Y"}).status_code == 403


def test_modifica_visibile_a_tutti_e_ripristino(app, admin, operatore):
    r = salva(admin, {"Lavoratori": "Personale"}, sezione="menu")
    assert r.headers["location"] == "/etichette?sezione=menu"
    for client in (admin, operatore):
        pagina = client.get("/lavoratori").text
        assert "<span>Personale</span>" in pagina and "<h1>Personale</h1>" in pagina
        assert "<title>Personale · " in pagina
    assert 'value="Personale"' in admin.get("/etichette?sezione=modificate").text
    salva(admin, {"Lavoratori": "  "})          # campo vuoto = testo originale
    assert "<h1>Lavoratori</h1>" in admin.get("/lavoratori").text
    with app.state.Session() as db:
        assert db.query(Etichetta).count() == 0


def test_ripristina_tutte(admin):
    salva(admin, {"Mesi": "Periodi", "Gruppi": "Squadre"})
    assert "Squadre" in admin.get("/mesi").text
    admin.post("/etichette/ripristina", data={"csrf": admin.csrf})
    assert "Squadre" not in admin.get("/mesi").text


def test_pagina_di_accesso_e_attributi(app, admin):
    salva(admin, {"Accedi": "Entra", "Esci": 'Chiudi "ora"'})
    assert 'title="Chiudi &#34;ora&#34;"' in admin.get("/mesi").text
    from fastapi.testclient import TestClient
    assert ">Entra</button>" in TestClient(app).get("/login").text


def test_html_e_formule_non_eseguiti(admin, dati):
    salva(admin, {"Collaboratore": "<script>x</script>", "Ore lavorate": "=1+1"})
    pagina = admin.get(dati).text
    assert "<script>x" not in pagina and "&lt;script&gt;x" in pagina
    ws = fogli(admin.get(dati + "/esporta.xlsx")).worksheets[0]
    assert ws["B1"].value == "'=1+1" and ws["B1"].data_type == "s"


def test_testo_troppo_lungo(app, admin):
    salva(admin, {"Mesi": "Periodi", "Gruppi": "x" * 1001})
    with app.state.Session() as db:
        assert db.query(Etichetta).count() == 0


def test_campi_sconosciuti_ignorati(app, admin):
    salva(admin, {"Etichetta che non esiste": "X"})
    with app.state.Session() as db:
        assert db.query(Etichetta).count() == 0


def test_esportazioni(admin, dati):
    salva(admin, {"Margine operativo": "Utile & resa", "Sintesi": "Quadro", "Riepilogo": "Somma",
                  "Importo totale": "Compenso", "Ore senza costo": "Manca il costo",
                  "Senza gruppo": "Altri"})
    wb = fogli(admin.get("/report/esporta.xlsx?anno=2026"))
    assert wb.sheetnames[0] == "Quadro"
    assert "Utile & resa (€)" in [c.value for c in wb["Quadro"][7]]
    assert "Manca il costo" in [c.value for c in wb["Con ore SIMI"]["G"]]
    wb = fogli(admin.get(dati + "/esporta.xlsx"))
    colonna = next(c for c in wb["Somma"].iter_cols() if c[0].value == "Compenso")
    assert colonna[1].number_format == "#,##0.00"       # resta un importo
    assert "Altri" in [c.value for c in wb["Per gruppo"]["A"]]
    assert "Compenso" in admin.get(dati + "/esporta.csv").content.decode("utf-8-sig")
    assert admin.get("/report/esporta.pdf?anno=2026").content.startswith(b"%PDF")


def test_importazione_indipendente_dalle_etichette(admin):
    """Colonne e valori dei file si riconoscono dai testi originali."""
    salva(admin, {"Data": "Giorno", "Collaboratore": "Persona", "Città": "Luogo",
                  "comune": "x", "Viaggio": "Tragitto"})
    pagina = admin.get(carica(admin)).text
    assert "Mario Rossi" in pagina and ">Persona</th>" in pagina


def test_csv_delle_zone_invariato(admin):
    salva(admin, {v: "ZZ" for v in catalogo()})
    assert admin.get("/zone/esporta.csv").content.decode("utf-8-sig").startswith(
        "comune;provincia;riferimento")


def test_ogni_template_ha_una_sezione():
    in_sezione = {f for _, _, file in etichette.SEZIONI_PAGINE for f in file}
    assert in_sezione == set(templates.env.list_templates())


def test_il_catalogo_copre_tutti_i_testi_tradotti(admin, dati, monkeypatch):
    """Ogni testo che passa dal traduttore deve comparire nella pagina Etichette."""
    chiesti = set()
    originale = Traduttore.__call__

    def registra(self, testo):
        if isinstance(testo, str) and scomponi(testo)[1]:
            chiesti.add(scomponi(testo)[1])
        return originale(self, testo)

    monkeypatch.setattr(Traduttore, "__call__", registra)
    salva(admin, {"Mesi": "Periodi"})       # con una modifica attiva passano anche i template
    for url in ("/dashboard", "/report", "/mesi", "/import", dati, "/anni/2026", "/lavoratori",
                "/lavoratori?anno=2026", "/lavoratore?nome=Mario%20Rossi", "/gruppi", "/gruppi/1",
                "/costi", "/costi/1", "/spese", "/zone", "/impostazioni", "/etichette", "/utenti",
                "/backup-database", "/storico-attivita", "/account", "/report/esporta.xlsx?anno=2026",
                "/report/esporta.pdf?anno=2026", dati + "/esporta.xlsx", dati + "/esporta.csv",
                "/anni/2026/esporta.xlsx", "/lavoratore/esporta.xlsx?nome=Mario%20Rossi",
                "/costi/1/esporta.xlsx", "/costi/1/esporta.csv"):
        assert admin.get(url).status_code == 200, url
    assert len(chiesti) > 200
    assert chiesti - set(catalogo()) == set()


def test_tutte_le_etichette_modificate_insieme(app, admin, dati):
    """Con ogni etichetta cambiata le pagine funzionano e non resta testo fisso originale."""
    salva(admin, {v: f"§{i}§" for i, v in enumerate(catalogo())})
    operatore = accedi(app, "operatore")
    for client in (admin, operatore):
        for url in ("/dashboard", "/mesi", dati, "/anni/2026", "/lavoratori", "/gruppi"):
            r = client.get(url)
            assert r.status_code == 200
            for titolo in re.findall(r"<(?:h1|h2|th|button)[^>]*>([^<]+)<", r.text):
                assert "§" in titolo or not re.search(r"[a-z]{3,}", titolo) or "2026" in titolo, \
                    (url, titolo)
    for url in ("/report/esporta.xlsx?anno=2026", "/report/esporta.pdf?anno=2026",
                dati + "/esporta.xlsx", "/anni/2026/esporta.xlsx"):
        assert admin.get(url).status_code == 200
