"""Import delle note spese mensili (un foglio per dipendente)."""
import io
import re

import openpyxl
import pytest

from app import spese
from tests.conftest import accedi

INTEST_SPESE = ["Viaggio di riferimento", "Categoria di spesa", "Descrizione", "Data",
                "Processata da", "Costo", "Costo rimborsabile", None, "Dipendente", "IBAN",
                "Numero di matricola", "Codice fiscale"]
INTEST_KM = ["Viaggio di riferimento", "Categoria di spesa", "Descrizione", "Data", "Veicolo",
             "Partenza", "Destinazione", "Tipo viaggio", "KM", "Euro/KM", "Processata da", "Costo",
             "Costo rimborsabile", None, "Dipendente", "IBAN", "Numero di matricola",
             "Codice fiscale"]


def _riga_spesa(nome, categoria, data, costo, rimborsabile, descrizione="", viaggio=""):
    nota = "Costo sostenuto con carta aziendale" if rimborsabile == 0 else None
    return [viaggio or None, categoria, descrizione, data, "Ufficio", costo, rimborsabile, nota,
            nome, "IT00X0000000000000000000000", 100, "XXXXXX00X00X000X"]


def _riga_km(nome, data, km, rimborsabile_pieno, destinazione):
    costo = round(km * 0.27, 2)
    return [None, "Rimborso chilometrico", None, data, "Auto AA000AA", "Sede", destinazione,
            "Andata e ritorno", km, 0.27, "Ufficio", costo,
            costo if rimborsabile_pieno else 0.0, None, nome, None, 200, "YYYYYY00Y00Y000Y"]


def file_spese(totale_errato=False) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Rossi_Mario"
    ws.append(["Rimborsi spese"]); ws.append([]); ws.append(["Approvati:"])
    ws.append(INTEST_SPESE)
    ws.append(_riga_spesa("Rossi Mario", "Carburante", "03/11/2026", 50.0, 0.0, "Q8"))
    ws.append(_riga_spesa("Rossi Mario", "Pasti", "04/11/2026", 16.2, 16.2, "Bar", "Trasferta X"))
    ws.append(_riga_spesa("Rossi Mario", "Pasti", "05/11/2026", 9.8, 9.8, "+SOMMA(A1)"))
    ws.append([None] * 6 + [27.0 if totale_errato else 26.0])
    ws2 = wb.create_sheet("Bianchi_Anna")
    ws2.append(["Rimborsi chilometrici"]); ws2.append([]); ws2.append(["Approvati:"])
    ws2.append(INTEST_KM)
    ws2.append(_riga_km("Bianchi Anna", "11/11/2026", 100, True, "Comune di Pula"))
    ws2.append(_riga_km("Bianchi Anna", "12/11/2026", 200, False, "Comune di Giba"))
    ws2.append([None] * 12 + [27.0])
    for _ in range(5):
        ws2.append([])
    ws2.append(["Rimborsi spese"]); ws2.append([]); ws2.append(["Approvati:"])
    ws2.append(INTEST_SPESE)
    ws2.append(_riga_spesa("Bianchi Anna", "Noleggio auto", "16/11/2026", 204.11, 0.0, "Fattura"))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


NOME = "Spese DITTA_DI_PROVA_S.R.L. - Novembre 2026.xlsx"


def test_lettura():
    d = spese.leggi_excel(file_spese(), NOME)
    assert (d["anno"], d["mese"], d["ditta"]) == (2026, 11, "DITTA DI PROVA S.R.L.")
    assert len(d["voci"]) == 6
    km = [v for v in d["voci"] if v["tipo"] == "chilometrico"]
    assert [(v["costo_cent"], v["rimborsabile_cent"], v["km"]) for v in km] == [
        (2700, 2700, 100.0), (5400, 0, 200.0)]
    assert km[0]["descrizione"] == "Comune di Pula"     # destinazione se manca la descrizione
    assert {v["dipendente"] for v in d["voci"]} == {"Rossi Mario", "Bianchi Anna"}
    assert all("iban" not in v and "codice_fiscale" not in v for v in d["voci"])


def test_mese_dalle_date_se_il_nome_non_lo_dice():
    d = spese.leggi_excel(file_spese(), "export.xlsx")
    assert (d["anno"], d["mese"]) == (2026, 11)


def test_totale_del_file_controllato():
    with pytest.raises(spese.ErroreSpese, match="non corrisponde"):
        spese.leggi_excel(file_spese(totale_errato=True), NOME)


def test_file_senza_spese():
    wb = openpyxl.Workbook()
    wb.active.append(["altro"])
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(spese.ErroreSpese, match="non contiene spese"):
        spese.leggi_excel(buf.getvalue(), NOME)


def _carica(client, contenuto=None, **extra):
    return client.post("/spese/carica", data={"csrf": client.csrf, **extra},
                       files={"file": (NOME, contenuto or file_spese(), "application/octet-stream")})


def test_caricamento_e_riepiloghi(admin):
    r = _carica(admin)
    assert r.status_code == 303
    pagina = admin.get(r.headers["location"]).text
    # totale 50 + 16,2 + 9,8 + 27 + 54 + 204,11 = 361,11; rimborsi 16,2 + 9,8 + 27 = 53
    assert "361,11" in pagina and "53,00" in pagina and "308,11" in pagina
    assert "Rossi Mario" in pagina and "Noleggio auto" in pagina
    assert "IT00X" not in pagina and "XXXXXX00X00X000X" not in pagina
    elenco = admin.get("/spese").text
    assert "Novembre 2026" in elenco and "361,11" in elenco


def test_mese_gia_presente(admin):
    _carica(admin)
    r = _carica(admin)
    assert "già presenti" in admin.get("/spese").text
    assert _carica(admin, sostituisci="on").status_code == 303
    assert admin.get("/spese").text.count("/spese/") >= 1
    assert r.status_code == 303


def test_export_senza_formule(admin):
    sid = re.search(r"/spese/(\d+)", _carica(admin).headers["location"]).group(1)
    r = admin.get(f"/spese/{sid}/esporta.xlsx")
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    testi = [c.value for ws in wb for row in ws.iter_rows() for c in row if isinstance(c.value, str)]
    assert "'+SOMMA(A1)" in testi and not any(t[:1] in "=+-@" for t in testi)
    assert wb.sheetnames == ["Per dipendente", "Per categoria", "Voci"]


def test_elimina(admin):
    sid = re.search(r"/spese/(\d+)", _carica(admin).headers["location"]).group(1)
    assert admin.post(f"/spese/{sid}/elimina", data={"csrf": admin.csrf}).status_code == 303
    assert admin.get(f"/spese/{sid}").status_code == 404


def test_solo_admin(app):
    operatore = accedi(app, "operatore")
    assert operatore.get("/spese").status_code == 403
    assert _carica(operatore).status_code == 403
