"""Casi limite del calcolo di ore, giorni e importi (funzioni pure di app/calcolo.py)."""
import datetime as dt
from types import SimpleNamespace

import pytest

from app import calcolo

TARIFFE = {"CA-OR": 80.0, "SS-NU": 100.0}


def righe(*voci):
    """Righe come quelle salvate nel database: (collaboratore, data, città, ore, viaggio, attività)."""
    return [SimpleNamespace(collaboratore=c, data=dt.date.fromisoformat(d), citta=ci, ore=o,
                            viaggio=v, tipologia_attivita=a)
            for c, d, ci, o, v, a in voci]


def calcola(voci, sede="Cagliari", includi_viaggio=False, tariffa=40.0, scelte=None, zone=None,
            predefinita="CA-OR"):
    df = calcolo.df_da_righe(righe(*voci))
    det = calcolo.dettaglio(df, sede, includi_viaggio, TARIFFE, scelte, predefinita, zone)
    riep = calcolo.riepilogo(df, sede, includi_viaggio, tariffa, det)
    return riep.set_index("Collaboratore"), det


# ------------------------------------------------------------------ trasferte
def test_trasferta_con_tariffa_predefinita():
    riep, det = calcola([("Rossi", "2026-10-01", "Sassari", 8.0, False, "")])
    r = riep.loc["Rossi"]
    assert (r["Ore trasferta"], r["Ore in sede"], r["Giorni di trasferta"]) == (8.0, 0.0, 1)
    assert det.loc[0, ["Tariffa", "Origine", "Importo trasferta"]].tolist() == [
        "CA-OR", "predefinita", 80.0]
    assert (r["Importo sede"], r["Importo trasferta"], r["Importo totale"]) == (0.0, 80.0, 80.0)


def test_mezza_giornata_in_sede_e_mezza_in_trasferta():
    riep, det = calcola([("Rossi", "2026-10-01", "Cagliari", 4.0, False, ""),
                         ("Rossi", "2026-10-01", "Nuoro", 4.0, False, "")],
                        predefinita="SS-NU")
    r = riep.loc["Rossi"]
    assert (r["Giorni lavorati"], r["Giorni di trasferta"]) == (1, 1)
    assert (r["Importo sede"], r["Importo trasferta"], r["Importo totale"]) == (20.0, 50.0, 70.0)


def test_due_citta_nello_stesso_giorno_sono_due_trasferte_ma_un_giorno():
    riep, det = calcola([("Rossi", "2026-10-01", "Sassari", 3.0, False, ""),
                         ("Rossi", "2026-10-01", "Olbia", 5.0, False, "")])
    assert len(det) == 2
    assert riep.loc["Rossi", "Giorni di trasferta"] == 1


def test_sede_confrontata_senza_maiuscole():
    riep, det = calcola([("Rossi", "2026-10-01", "CAGLIARI", 8.0, False, "")])
    assert det.empty
    assert riep.loc["Rossi", "Ore in sede"] == 8.0


def test_priorita_scelta_manuale_poi_zona_poi_predefinita():
    zone = {"tortoli": "SS-NU", "oristano": "CA-OR"}
    scelte = {("Rossi", dt.date(2026, 10, 2), "Oristano"): "SS-NU"}
    _, det = calcola([("Rossi", "2026-10-01", "Tortolì", 8.0, False, ""),
                      ("Rossi", "2026-10-02", "Oristano", 8.0, False, ""),
                      ("Rossi", "2026-10-03", "Bosa", 8.0, False, "")],
                     scelte=scelte, zone=zone)
    assert det[["Città", "Tariffa", "Origine"]].values.tolist() == [
        ["Tortolì", "SS-NU", "zona"],          # zona trovata anche senza accento
        ["Oristano", "SS-NU", "manuale"],      # la scelta manuale vince sulla zona
        ["Bosa", "CA-OR", "predefinita"],
    ]


def test_tariffa_mancante_vale_zero():
    df = calcolo.df_da_righe(righe(("Rossi", "2026-10-01", "Sassari", 8.0, False, "")))
    det = calcolo.dettaglio(df, "Cagliari", tariffe={}, predefinita="CA-OR")
    assert det.loc[0, "Importo trasferta"] == 0.0


# --------------------------------------------------------------------- viaggi
VIAGGIO = [("Rossi", "2026-10-01", "Sassari", 2.0, True, ""),
           ("Rossi", "2026-10-01", "Sassari", 6.0, False, "")]


def test_viaggio_escluso_dalle_ore_ma_conteggiato_a_parte():
    riep, det = calcola(VIAGGIO)
    r = riep.loc["Rossi"]
    assert (r["Ore lavorate"], r["Ore trasferta"], r["di cui viaggio"]) == (6.0, 6.0, 2.0)
    assert det.loc[0, ["Ore attività", "Ore viaggio", "Importo trasferta"]].tolist() == [
        6.0, 2.0, 60.0]


def test_viaggio_incluso_paga_anche_le_ore_di_viaggio():
    riep, det = calcola(VIAGGIO, includi_viaggio=True)
    r = riep.loc["Rossi"]
    assert (r["Ore lavorate"], r["Ore trasferta"], r["di cui viaggio"]) == (8.0, 8.0, 2.0)
    assert det.loc[0, "Importo trasferta"] == 80.0


def test_giorno_di_solo_viaggio():
    """Un giorno con solo viaggio: è un giorno di trasferta ma non un giorno lavorato,
    e senza «includi viaggio» non produce importo."""
    riep, det = calcola([("Rossi", "2026-10-01", "Cagliari", 8.0, False, ""),
                         ("Rossi", "2026-10-02", "Sassari", 3.0, True, "")])
    r = riep.loc["Rossi"]
    assert (r["Giorni lavorati"], r["Giorni di trasferta"]) == (1, 1)
    assert det.loc[0, "Importo trasferta"] == 0.0


# --------------------------------------------------------- formazione ricevuta
def test_formazione_ricevuta_esclusa_da_ore_giorni_e_importi():
    riep, det = calcola([("Rossi", "2026-10-01", "Cagliari", 8.0, False, ""),
                         ("Rossi", "2026-10-02", "Sassari", 8.0, False, " Formazione RICEVUTA "),
                         ("Rossi", "2026-10-03", "Cagliari", 4.0, False, "Formazione erogata")])
    r = riep.loc["Rossi"]
    assert (r["Ore lavorate"], r["Giorni lavorati"], r["Giorni di trasferta"]) == (12.0, 2, 0)
    assert det.empty and r["Importo totale"] == 60.0


def test_solo_formazione_ricevuta_non_genera_righe():
    df = calcolo.df_da_righe(righe(("Rossi", "2026-10-02", "Sassari", 8.0, False,
                                    "Formazione ricevuta")))
    assert df.empty
    assert calcolo.riepilogo(df, "Cagliari").empty
    assert calcolo.dettaglio(df, "Cagliari").empty


def test_formazione_ricevuta_conservata_se_richiesto():
    df = calcolo.df_da_righe(righe(("Rossi", "2026-10-02", "Sassari", 8.0, False,
                                    "Formazione ricevuta")), escludi_formazione=False)
    assert len(df) == 1


# ------------------------------------------------------------- cambio di sede
def test_cambio_di_sede_inverte_sede_e_trasferta():
    voci = [("Rossi", "2026-10-01", "Cagliari", 8.0, False, ""),
            ("Rossi", "2026-10-02", "Sassari", 8.0, False, "")]
    ca, _ = calcola(voci, sede="Cagliari")
    ss, det_ss = calcola(voci, sede="Sassari")
    assert (ca.loc["Rossi", "Ore in sede"], ca.loc["Rossi", "Ore trasferta"]) == (8.0, 8.0)
    assert det_ss["Città"].tolist() == ["Cagliari"]
    assert ss.loc["Rossi", "Importo totale"] == ca.loc["Rossi", "Importo totale"] == 120.0


def test_calcola_mese_usa_la_sede_e_le_tariffe_del_mese():
    mese = SimpleNamespace(sede="Sassari", includi_viaggio=False, includi_formazione=True, tariffa_ca_or=80.0,
                           tariffa_ss_nu=100.0, tariffa_predefinita="SS-NU",
                           tariffa_giornaliera=40.0)
    scelta = SimpleNamespace(collaboratore="Rossi", data=dt.date(2026, 10, 2), citta="Cagliari",
                             tariffa="CA-OR")
    riep, det = calcolo.calcola_mese(
        mese, righe(("Rossi", "2026-10-01", "Sassari", 8.0, False, ""),
                    ("Rossi", "2026-10-02", "Cagliari", 8.0, False, ""),
                    ("Rossi", "2026-10-03", "Nuoro", 8.0, False, "")), [scelta])
    assert det[["Città", "Tariffa", "Origine"]].values.tolist() == [
        ["Cagliari", "CA-OR", "manuale"], ["Nuoro", "SS-NU", "predefinita"]]
    assert riep.loc[0, "Importo totale"] == 40.0 + 80.0 + 100.0


# ----------------------------------------------------------- mesi a cavallo
def _export(*righe_csv):
    testo = "Data;Collaboratore;Città;Dalle;Alle;Tipologia\n" + "\n".join(righe_csv)
    return calcolo.prepara(calcolo.leggi_file(testo.encode(), "export.csv"))


def test_export_a_cavallo_di_due_mesi_e_due_anni():
    df, scartate = _export("2026-12-31;Rossi;Cagliari;08:00;12:00;",
                           "2027-01-01;Rossi;Cagliari;08:00;10:30;",
                           "2027-01-02;Bianchi;Sassari;08:00;09:00;Viaggio")
    assert scartate.empty
    assert calcolo.periodi(df) == {(2026, 12): 1, (2027, 1): 2}
    assert df["Ore"].tolist() == [4.0, 2.5, 1.0]
    assert df["Viaggio"].tolist() == [False, False, True]


def test_date_italiane_gg_mm_aaaa():
    df, _ = _export("31/10/2026;Rossi;Cagliari;08:00;12:00;",
                    "01/11/2026;Rossi;Cagliari;08:00;12:00;")
    assert calcolo.periodi(df) == {(2026, 10): 1, (2026, 11): 1}


def test_turno_oltre_la_mezzanotte_viene_scartato():
    """Comportamento attuale: un'attività 22:00-02:00 ha ore negative e finisce tra le scartate."""
    df, scartate = _export("2026-10-31;Rossi;Cagliari;22:00;02:00;",
                           "2026-10-31;Rossi;Cagliari;08:00;08:00;",
                           "2026-11-01;Rossi;Cagliari;08:00;12:00;")
    assert len(scartate) == 2
    assert calcolo.periodi(df) == {(2026, 11): 1}


@pytest.mark.parametrize("testo, errore", [
    ("Data;Collaboratore;Città\n2026-10-01;Rossi;Cagliari", "Colonne mancanti"),
    ("Data;Collaboratore;Città;Dalle;Alle\n2026-10-01;;Cagliari;08:00;12:00",
     "righe utilizzabili"),
    ("Data;Collaboratore;Città;Dalle;Alle\nieri;Rossi;Cagliari;08:00;12:00", "Date non"),
    ("Data;Collaboratore;Città;Dalle;Alle\n2026-10-01;Rossi;Cagliari;otto;12:00", "Orari non"),
])
def test_export_non_valido(testo, errore):
    with pytest.raises(calcolo.ErroreFile, match=errore):
        calcolo.prepara(calcolo.leggi_file(testo.encode(), "export.csv"))


def test_estensione_non_ammessa():
    with pytest.raises(calcolo.ErroreFile, match="Formato non supportato"):
        calcolo.leggi_file(b"x", "export.pdf")


# --------------------------------------------------------------- aggregazioni
def test_somma_riepiloghi_di_due_mesi():
    ott, _ = calcola([("Rossi", "2026-10-31", "Sassari", 8.0, False, "")])
    nov, _ = calcola([("Rossi", "2026-11-01", "Cagliari", 8.0, False, ""),
                      ("Bianchi", "2026-11-02", "Cagliari", 4.0, False, "")])
    somma = calcolo.somma_riepiloghi([ott.reset_index(), nov.reset_index()]).set_index(
        "Collaboratore")
    assert somma.loc["Rossi", ["Ore lavorate", "Giorni lavorati", "Importo totale"]].tolist() == [
        16.0, 2, 120.0]
    assert somma.loc["Bianchi", "Importo totale"] == 20.0


def test_numero_accetta_virgola_e_punto():
    assert calcolo.numero("1.234,50") == 1234.5
    assert calcolo.numero("80") == 80.0
    assert calcolo.numero("120,50 €") == 120.5
    for non_valido in ("", "abc", "nan", "inf"):
        with pytest.raises(ValueError):
            calcolo.numero(non_valido)
