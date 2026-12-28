"""Report limitato a un gruppo di lavoratori: pagina, Excel e PDF."""
import io

import openpyxl
import pytest

from app.models import Gruppo, GruppoMembro
from app.routes.report import _dati_report
from tests.test_ore_simi import con_dati  # noqa: F401  (fixture)


@pytest.fixture()
def gruppi(con_dati):  # noqa: F811
    with con_dati.state.Session() as db:
        for nome, membri in (("Nord & <Sud>", ["ROSSI Mario", "Secchi Giovanni"]),
                             ("Altri", ["Bianchi Anna"]), ("Vuoto", [])):
            g = Gruppo(nome=nome)
            g.membri = [GruppoMembro(collaboratore=x) for x in membri]
            db.add(g)
        db.commit()
        return {g.nome: g.id for g in db.query(Gruppo)}


def test_conta_solo_i_membri(con_dati, gruppi):  # noqa: F811
    with con_dati.state.Session() as db:
        d = _dati_report(db, 2026, None, gruppi["Nord & <Sud>"])
    assert [r["nome"] for r in d["dipendenti"]] == ["Rossi Mario"]
    assert (d["tot_importi"], d["tot_costi"], d["differenza"]) == (180.0, 1000.0, -820.0)
    # anche chi non ha ore SIMI, sempre fuori dal margine operativo
    assert [(r["nome"], r["costo"]) for r in d["dipendenti_senza_ore"]] == [
        ("SECCHI GIOVANNI", 50.0), ("ROSSI MARIO", 300.0), ("ROSSI MARIO", 70.0)]
    assert d["tot_senza_ore"] == sum(r["costi_senza_ore"] for r in d["mensili"]) == 420.0


def test_i_gruppi_sommati_danno_il_report_completo(con_dati, gruppi):  # noqa: F811
    campi = ("tot_importi", "tot_costi", "differenza", "tot_senza_ore")
    with con_dati.state.Session() as db:
        for mese in (None, 9, 10, 11):
            tutti = _dati_report(db, 2026, mese)
            parti = [_dati_report(db, 2026, mese, i) for i in gruppi.values()]
            for c in campi:
                assert tutti[c] == pytest.approx(sum(p[c] for p in parti)), (mese, c)


def test_anomalie_del_gruppo(con_dati, admin, gruppi):  # noqa: F811
    # Verdi ha ore ma nessun costo: l'anomalia riguarda solo il suo gruppo.
    testo = ("Data;Collaboratore;Città;Dalle;Alle;Tipologia;Tipologia Attività\n"
             "2026-11-02;Verdi Luca;Cagliari;08:00;16:00;;Formazione\n")
    admin.post("/mesi/carica", data={"csrf": admin.csrf},
               files={"file": ("n.csv", testo.encode(), "text/csv")})
    with con_dati.state.Session() as db:
        assert [a["dipendente"] for a in _dati_report(db, 2026)["anomalie"]] == ["Verdi Luca"]
        assert _dati_report(db, 2026, None, gruppi["Altri"])["anomalie"] == []


def test_pagina_ed_esportazioni(admin, gruppi):
    gid = gruppi["Nord & <Sud>"]
    pagina = admin.get(f"/report?anno=2026&mese=9&gruppo={gid}").text
    assert f'<option value="{gid}" selected>' in pagina
    assert "Rossi Mario" in pagina and "Bianchi Anna" not in pagina
    for est in ("xlsx", "pdf"):
        url = f"/report/esporta.{est}?anno=2026&mese=9&gruppo={gid}"
        assert url in pagina
        r = admin.get(url)
        assert r.status_code == 200
        assert f'filename="Report_Simi_2026_09_nord_sud.{est}"' in r.headers["content-disposition"]
        if est == "pdf":
            assert r.content.startswith(b"%PDF")
        else:
            wb = openpyxl.load_workbook(io.BytesIO(r.content))
            assert wb["Sintesi"]["B1"].value == "Settembre 2026 · Gruppo Nord & <Sud>"
            assert [c.value for c in wb["Con ore SIMI"]["A"]] == ["Dipendente", "Rossi Mario"]


def test_gruppo_vuoto_tutti_e_inesistente(admin, gruppi):
    for est in ("", "/esporta.xlsx", "/esporta.pdf"):
        assert admin.get(f"/report{est}?anno=2026&gruppo={gruppi['Vuoto']}").status_code == 200
        assert admin.get(f"/report{est}?anno=2026&gruppo=0").status_code == 200
        assert admin.get(f"/report{est}?anno=2026&gruppo=999").status_code == 404


def test_report_di_gruppo_solo_per_amministratori(operatore, gruppi):
    assert operatore.get(f"/report?anno=2026&gruppo={gruppi['Altri']}").status_code == 403
