"""Gruppi di lavoratori e zone tariffarie dei comuni: pagine e regole."""
import re

import pytest

from app import zone
from tests.test_importazione import importa


# ------------------------------------------------------------------- gruppi
def crea_gruppo(client, nome):
    return client.post("/gruppi/nuovo", data={"csrf": client.csrf, "nome": nome})


def test_gruppo_crea_modifica_ed_elimina(admin):
    importa(admin)                                   # lavoratori noti: =Rossi, Bianchi
    r = crea_gruppo(admin, "Squadra Nord")
    assert r.status_code == 303
    gid = re.search(r"/gruppi/(\d+)", r.headers["location"]).group(1)
    pagina = admin.get(f"/gruppi/{gid}").text
    assert "Bianchi" in pagina

    r = admin.post(f"/gruppi/{gid}", data={
        "csrf": admin.csrf, "nome": "Squadra Nord",
        # «BIANCHI» è la stessa persona di «Bianchi»; «Sconosciuto» non è un lavoratore noto
        "membri": ["Bianchi", "BIANCHI", "Sconosciuto"]})
    assert r.status_code == 303
    assert "(1 lavoratori)" in admin.get("/gruppi").text

    assert admin.post(f"/gruppi/{gid}/elimina", data={"csrf": admin.csrf}).status_code == 303
    assert "eliminato" in admin.get("/gruppi").text
    assert admin.get(f"/gruppi/{gid}").status_code == 404


def test_nomi_di_gruppo_unici_senza_maiuscole(admin):
    crea_gruppo(admin, "Squadra Nord")
    admin.get("/gruppi")
    r = crea_gruppo(admin, "squadra  NORD")
    assert r.headers["location"].endswith("/gruppi")
    assert "errore" in admin.get("/gruppi").text


def test_gruppo_senza_nome(admin):
    crea_gruppo(admin, "   ")
    assert "errore" in admin.get("/gruppi").text


def test_operatore_vede_i_gruppi_ma_non_li_modifica(operatore):
    assert operatore.get("/gruppi").status_code == 200
    assert crea_gruppo(operatore, "X").status_code == 403


# --------------------------------------------------------------------- zone
CSV_ZONE = "comune;provincia;riferimento\nTortolì;NU;ss nu\nBosa;OR;CA-OR\n\nBOSA;OR;SS-NU\n"


def test_interpreta_elenco_normalizza_e_tiene_l_ultima_riga():
    voci = {v["nome_norm"]: v for v in zone.interpreta_elenco(CSV_ZONE.encode("cp1252"))}
    assert set(voci) == {"tortoli", "bosa"}
    assert voci["bosa"]["tariffa"] == "SS-NU"


@pytest.mark.parametrize("testo, messaggio", [
    ("nome;zona\nBosa;CA-OR", "Servono le colonne"),
    ("comune;zona\nBosa;XX-YY", "non valida"),
    ("comune;zona\n;CA-OR", "mancante"),
    ("comune;zona\n", "non contiene comuni"),
])
def test_elenco_non_valido(testo, messaggio):
    with pytest.raises(zone.ErroreElenco, match=messaggio):
        zone.interpreta_elenco(testo.encode())


def test_normalizza_tariffa():
    assert zone.normalizza_tariffa(" ca_or ") == "CA-OR"
    assert zone.normalizza_tariffa("ss\u2013nu") == "SS-NU"


def importa_zone(client, testo=CSV_ZONE, sostituisci=False):
    dati = {"csrf": client.csrf}
    if sostituisci:
        dati["sostituisci"] = "1"
    return client.post("/zone/importa", data=dati,
                       files={"file": ("zone.csv", testo.encode(), "text/csv")})


def test_zone_importa_modifica_esporta_ed_elimina(admin):
    importa_zone(admin)
    assert "2 comuni (2 nuovi, 0 aggiornati)" in admin.get("/zone").text

    admin.post("/zone/nuovo", data={"csrf": admin.csrf, "nome": "Nuoro", "provincia": "NU",
                                    "tariffa": "SS-NU"})
    pagina = admin.get("/zone?q=nuoro").text
    assert "aggiunto alla zona SS-NU" in pagina
    cid = re.search(r"/zone/(\d+)/tariffa", pagina).group(1)

    r = admin.post(f"/zone/{cid}/tariffa", data={"csrf": admin.csrf, "tariffa": "CA-OR",
                                                 "q": "nuoro"})
    assert r.headers["location"].endswith("/zone?q=nuoro")
    csv = admin.get("/zone/esporta.csv").content.decode("utf-8-sig")
    assert "Nuoro;NU;CA-OR" in csv

    assert admin.post(f"/zone/{cid}/elimina", data={"csrf": admin.csrf}).status_code == 303
    assert "Nuoro" not in admin.get("/zone/esporta.csv").content.decode("utf-8-sig")


def test_zone_sostituisci_svuota_l_elenco(admin):
    importa_zone(admin)
    importa_zone(admin, "comune;riferimento\nOlbia;SS-NU\n", sostituisci=True)
    csv = admin.get("/zone/esporta.csv").content.decode("utf-8-sig")
    assert "Olbia" in csv and "Bosa" not in csv


def test_zona_non_valida_rifiutata(admin):
    r = admin.post("/zone/nuovo", data={"csrf": admin.csrf, "nome": "Bosa", "tariffa": "XX"})
    assert r.status_code == 400


def test_zona_aggiornata_vale_per_i_mesi_gia_caricati(admin):
    """La zona di un comune cambia la tariffa delle trasferte già importate."""
    importa(admin)                                   # Bianchi in trasferta a Sassari
    admin.post("/zone/nuovo", data={"csrf": admin.csrf, "nome": "Sassari", "tariffa": "SS-NU"})
    mid = min(int(x) for x in re.findall(r"/mesi/(\d+)", admin.get("/mesi").text))
    assert re.search(r"Sassari.*?SS-NU", admin.get(f"/mesi/{mid}").text, re.S)


def test_operatore_non_gestisce_le_zone(operatore):
    assert operatore.get("/zone").status_code == 403
