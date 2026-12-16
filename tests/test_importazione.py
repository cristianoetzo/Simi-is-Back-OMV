"""Importazione di un export SIMI, calcoli ed esportazioni senza formule."""
import io
import re

import openpyxl

from tests.conftest import accedi

CSV = (
    "Data;Collaboratore;Città;Dalle;Alle\n"
    "2026-10-01;=Rossi;Cagliari;08:00;12:00\n"
    "2026-10-02;Bianchi;Sassari;08:00;17:00\n"
    "2026-11-03;Bianchi;Cagliari;09:00;13:00\n"
)


def importa(client, contenuto=CSV, nome="export.csv"):
    return client.post("/mesi/carica", data={"csrf": client.csrf},
                       files={"file": (nome, contenuto.encode(), "text/csv")})


def id_mesi(client):
    return sorted({int(x) for x in re.findall(r'/mesi/(\d+)', client.get("/mesi").text)})


def _testi_xlsx(contenuto: bytes) -> list[str]:
    wb = openpyxl.load_workbook(io.BytesIO(contenuto))
    return [c.value for ws in wb for row in ws.iter_rows() for c in row if isinstance(c.value, str)]


def test_import_divide_per_mese(admin):
    assert importa(admin).status_code == 303
    assert len(id_mesi(admin)) == 2


def test_file_non_supportato(admin):
    r = importa(admin, "ciao", "export.txt")
    assert r.status_code in (303, 400)
    assert id_mesi(admin) == []


def test_operatore_non_riceve_importi(app, admin):
    importa(admin)
    operatore = accedi(app, "operatore")
    mese = id_mesi(admin)[0]
    csv_admin = admin.get(f"/mesi/{mese}/esporta.csv").content.decode("utf-8-sig")
    csv_op = operatore.get(f"/mesi/{mese}/esporta.csv").content.decode("utf-8-sig")
    assert "Importo totale" in csv_admin
    assert "Importo" not in csv_op
    assert "Importo" not in " ".join(_testi_xlsx(operatore.get(f"/mesi/{mese}/esporta.xlsx").content))


def test_esportazioni_senza_formule(admin):
    importa(admin)
    mese = id_mesi(admin)[0]
    csv = admin.get(f"/mesi/{mese}/esporta.csv").content.decode("utf-8-sig")
    assert "\n'=Rossi;" in csv
    for url in (f"/mesi/{mese}/esporta.xlsx", "/anni/2026/esporta.xlsx",
                "/report/esporta.xlsx?anno=2026"):
        r = admin.get(url)
        assert r.status_code == 200, url
        testi = _testi_xlsx(r.content)
        assert not any(t.startswith("=") for t in testi), url
        assert any("Rossi" in t for t in testi), url


def test_solo_admin_sostituisce_i_mesi(app, admin):
    importa(admin)
    operatore = accedi(app, "operatore")
    assert 'name="sostituisci"' not in operatore.get("/import").text
    assert 'name="sostituisci"' in admin.get("/import").text
    r = operatore.post("/mesi/carica", data={"csrf": operatore.csrf, "sostituisci": "on"},
                       files={"file": ("export.csv", CSV.encode(), "text/csv")})
    assert r.status_code == 403
    # Senza «Sostituisci» l'operatore può caricare: i mesi esistenti restano invariati.
    r = operatore.post("/mesi/carica", data={"csrf": operatore.csrf},
                       files={"file": ("export.csv", CSV.encode(), "text/csv")})
    assert r.status_code == 303
    r = admin.post("/mesi/carica", data={"csrf": admin.csrf, "sostituisci": "on"},
                   files={"file": ("export.csv", CSV.encode(), "text/csv")})
    assert r.status_code == 303
