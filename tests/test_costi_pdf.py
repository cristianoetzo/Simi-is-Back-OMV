"""Costi del personale dai tabulati PDF: lettura, controlli e pagine.

I PDF sono generati al volo con reportlab: nomi e cifre sono inventati.
"""
import io
import re

import pytest
from reportlab.pdfgen import canvas

from app import costi

INTESTAZIONE = "Ditta 0042 DITTA DI PROVA SRL Mese da 10/2026 a 10/2026"


def pdf(*pagine: list[str]) -> bytes:
    """Un PDF con testo selezionabile: una lista di righe per pagina."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for righe in pagine:
        y = 800
        for riga in righe:
            c.drawString(40, y, riga)
            y -= 16
        c.showPage()
    c.save()
    return buf.getvalue()


TABULATO = pdf(
    [INTESTAZIONE,
     "Dipendente 000101 BIANCHI ANNA",
     "Retribuzione 1.500,00",
     "G TOTALI GENERALI 3.027,04 3.027,04"],
    [INTESTAZIONE,
     "Dipendente 000102 ROSSI MARIO",
     "G TOTALI GENERALI 1.250,50 1.250,50",
     "Dipendente 000103 VERDI LUCA",
     "G TOTALI GENERALI 15,00- 15,00-"],
)


# ------------------------------------------------------------------ lettura
def test_legge_tabulato_su_piu_pagine():
    est = costi.leggi_pdf(TABULATO)
    assert (est["ditta_codice"], est["ditta_nome"], est["anno"], est["mese"]) == (
        "0042", "DITTA DI PROVA SRL", 2026, 10)
    assert [(v["codice"], v["nome"], v["totale_cent"]) for v in est["voci"]] == [
        ("000101", "BIANCHI ANNA", 302704),
        ("000102", "ROSSI MARIO", 125050),
        ("000103", "VERDI LUCA", -1500),          # cifra con il meno in fondo
    ]


def test_a_centesimi():
    assert costi.a_centesimi("1.234.567,89") == 123456789
    assert costi.a_centesimi("0,01", negativo=True) == -1


@pytest.mark.parametrize("righe, messaggio", [
    ([INTESTAZIONE, "Dipendente 1 ROSSI MARIO"], "manca la riga H01 COSTO TOTALE DEL MESE o G TOTALI GENERALI"),
    ([INTESTAZIONE, "Dipendente 1 ROSSI MARIO", "G TOTALI GENERALI 10,00 12,00"],
     "sono diversi"),
    ([INTESTAZIONE, "Dipendente 1 ROSSI MARIO", "G TOTALI GENERALI 10,00 10,00",
      "G TOTALI GENERALI 10,00 10,00"], "compare più volte"),
    ([INTESTAZIONE, "Dipendente 1 ROSSI MARIO", "G TOTALI GENERALI"], "nessuna cifra"),
    ([INTESTAZIONE, "G TOTALI GENERALI 10,00 10,00", "Dipendente 1 ROSSI MARIO",
      "G TOTALI GENERALI 10,00 10,00"], "prima di un dipendente"),
    ([INTESTAZIONE, "Dipendente 1 ROSSI MARIO", "G TOTALI GENERALI 1,00 1,00",
      "Dipendente 1 NERI PAOLO"], "due nomi"),
    (["Dipendente 1 ROSSI MARIO", "G TOTALI GENERALI 1,00 1,00"], "Non trovo il mese"),
    (["Ditta 1 A SRL Mese da 10/2026 a 11/2026", "Dipendente 1 ROSSI MARIO",
      "G TOTALI GENERALI 1,00 1,00"], "un solo mese"),
    ([INTESTAZIONE, "Ditta 0042 DITTA DI PROVA SRL Mese da 11/2026 a 11/2026",
      "Dipendente 1 ROSSI MARIO", "G TOTALI GENERALI 1,00 1,00"], "più mesi o più ditte"),
    ([INTESTAZIONE, "Riepilogo generale"], "nessun dipendente"),
])
def test_tabulato_non_valido_non_importa_nulla(righe, messaggio):
    with pytest.raises(costi.ErroreCosti, match=messaggio):
        costi.interpreta_righe([righe])


def leggi_una(*righe) -> dict:
    return costi.interpreta_righe([[INTESTAZIONE, "Dipendente 1 ROSSI MARIO", *righe]])["voci"][0]


def test_h01_ha_la_precedenza_su_g():
    voce = leggi_una("G TOTALI GENERALI 396,89 396,89", "H COSTO TOTALE DEL MESE",
                     "H01 COSTO TOTALE DEL MESE 396,70")
    assert (voce["totale_cent"], voce["da_h01"]) == (39670, True)


def test_senza_h01_si_usa_g():
    voce = leggi_una("G TOTALI GENERALI 396,89 396,89", "H COSTO TOTALE DEL MESE")
    assert (voce["totale_cent"], voce["da_h01"]) == (39689, False)


def test_con_h01_la_riga_g_non_serve():
    assert leggi_una("H01 COSTO TOTALE DEL MESE 10,00")["totale_cent"] == 1000
    assert leggi_una("G TOTALI GENERALI 10,00 12,00",
                     "H01 COSTO TOTALE DEL MESE 9,00")["totale_cent"] == 900


@pytest.mark.parametrize("righe, messaggio", [
    (["H01 COSTO TOTALE DEL MESE"], "nessuna cifra nella riga H01"),
    (["H01 COSTO TOTALE DEL MESE 1,00", "H01 COSTO TOTALE DEL MESE 2,00"], "più volte"),
])
def test_h01_incoerente_non_ripiega_su_g(righe, messaggio):
    with pytest.raises(costi.ErroreCosti, match=messaggio):
        leggi_una("G TOTALI GENERALI 10,00 10,00", *righe)


def test_h01_scelta_dipendente_per_dipendente():
    est = costi.leggi_pdf(pdf(
        [INTESTAZIONE, "Dipendente 1 ROSSI MARIO", "G TOTALI GENERALI 10,00 10,00",
         "H01 COSTO TOTALE DEL MESE 9,00"],
        [INTESTAZIONE, "Dipendente 2 VERDI LUCA", "G TOTALI GENERALI 20,00 20,00"]))
    assert [v["totale_cent"] for v in est["voci"]] == [900, 2000]


def test_troppi_problemi_vengono_riassunti():
    righe = [INTESTAZIONE] + [f"Dipendente {i} PERSONA {i}" for i in range(8)]
    with pytest.raises(costi.ErroreCosti, match=r"\(e altri 3\)"):
        costi.interpreta_righe([righe])


def test_file_che_non_e_un_pdf():
    with pytest.raises(costi.ErroreCosti, match="non è un PDF"):
        costi.leggi_pdf(b"ciao")


def test_pdf_senza_testo():
    with pytest.raises(costi.ErroreCosti, match="non contiene testo"):
        costi.leggi_pdf(pdf([]))


def test_pdf_rovinato():
    with pytest.raises(costi.ErroreCosti, match="Impossibile leggere"):
        costi.leggi_pdf(b"%PDF-1.4\nrotto")


def test_pdf_con_troppe_pagine(monkeypatch):
    monkeypatch.setattr(costi, "MAX_PAGINE", 1)
    with pytest.raises(costi.ErroreCosti, match="troppe pagine"):
        costi.leggi_pdf(TABULATO)


# ------------------------------------------------------------------- pagine
def carica(client, contenuto=TABULATO, sostituisci=False):
    dati = {"csrf": client.csrf}
    if sostituisci:
        dati["sostituisci"] = "1"
    return client.post("/costi/carica", data=dati,
                       files={"file": ("tabulato.pdf", contenuto, "application/pdf")})


def test_carica_mostra_esporta_ed_elimina(admin):
    r = carica(admin)
    assert r.status_code == 303
    pagina = admin.get("/costi").text
    assert "Caricato" in pagina and "3 dipendenti" in pagina
    assert "Per 3 manca la riga H01" in pagina
    cid = re.search(r'href="/costi/(\d+)"', pagina).group(1)

    dettaglio = admin.get(f"/costi/{cid}").text
    assert "BIANCHI ANNA" in dettaglio and "DITTA DI PROVA SRL" in dettaglio
    # nessun lavoratore SIMI nel mese: tutti finiscono tra i «senza ore SIMI»
    assert "ROSSI MARIO" in dettaglio

    xlsx = admin.get(f"/costi/{cid}/esporta.xlsx")
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
    csv = admin.get(f"/costi/{cid}/esporta.csv")
    assert csv.status_code == 200 and "BIANCHI ANNA" in csv.content.decode("utf-8-sig")
    assert admin.get(f"/costi/{cid}/esporta.pdf").status_code == 404

    assert admin.post(f"/costi/{cid}/elimina", data={"csrf": admin.csrf}).status_code == 303
    assert admin.get(f"/costi/{cid}").status_code == 404


def test_mese_gia_presente_richiede_sostituisci(admin):
    carica(admin)
    carica(admin)
    assert "già presente" in admin.get("/costi").text
    carica(admin, sostituisci=True)
    assert len(set(re.findall(r'href="/costi/(\d+)"', admin.get("/costi").text))) == 1


def test_pdf_non_valido_mostra_l_errore(admin):
    carica(admin, contenuto=b"non un pdf")
    assert "non è un PDF" in admin.get("/costi").text


def test_operatore_non_carica_costi(operatore):
    assert carica(operatore).status_code == 403
