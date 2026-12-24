"""Logica di calcolo: ore lavorate, giorni di trasferta e importi.

Stessa logica della versione desktop. Una "trasferta" è un giorno di un
collaboratore in una città diversa dalla sede.
"""
import io
import re
import unicodedata
from collections import Counter
from functools import lru_cache

import pandas as pd

COLONNE = ["Data", "Collaboratore", "Città", "Dalle", "Alle"]
ORE_GIORNATA = 8.0
# «Tipologia Attività» le cui righe non si contano (né ore, né giorni, né trasferte, né importi)
FORMAZIONE_RICEVUTA = "formazione ricevuta"
TARIFFE_TRASF = ("CA-OR", "SS-NU")
EST_AMMESSE = (".csv", ".xlsx", ".xlsm")


class ErroreFile(ValueError):
    """Problema nel file caricato, con un messaggio leggibile dall'utente."""


# ---------------------------------------------------------------- lettura file
def _a_minuti(serie: pd.Series) -> pd.Series:
    def conv(v):
        if pd.isna(v) or str(v).strip() == "":
            return None
        if hasattr(v, "hour"):
            return v.hour * 60 + v.minute
        h, m = str(v).strip().split(":")[:2]
        return int(h) * 60 + int(m)

    return serie.map(conv)


def leggi_file(contenuto: bytes, nome: str) -> pd.DataFrame:
    n = nome.lower()
    if not n.endswith(EST_AMMESSE):
        raise ErroreFile("Formato non supportato: usa un file .csv o .xlsx.")
    try:
        if n.endswith(".csv"):
            return pd.read_csv(io.BytesIO(contenuto), sep=None, engine="python",
                               encoding="utf-8-sig", dtype=str, keep_default_na=False)
        return pd.read_excel(io.BytesIO(contenuto))
    except Exception as ex:
        raise ErroreFile(f"Impossibile leggere il file: {ex}") from ex


def prepara(df: pd.DataFrame):
    """Normalizza e valida. Restituisce (righe valide, righe scartate)."""
    df = df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    mancanti = [c for c in COLONNE if c not in df.columns]
    if mancanti:
        raise ErroreFile("Colonne mancanti nel file: " + ", ".join(mancanti))

    df = df[df["Collaboratore"].astype(str).str.strip() != ""].dropna(
        subset=["Collaboratore", "Data"]).copy()
    if df.empty:
        raise ErroreFile("Il file non contiene righe utilizzabili.")
    df["Collaboratore"] = df["Collaboratore"].astype(str).str.strip()
    df["Città"] = df["Città"].astype(str).str.strip()
    try:  # prima il formato ISO (2026-10-09), poi gg/mm/aaaa
        df["Data"] = pd.to_datetime(df["Data"], format="ISO8601")
    except (ValueError, TypeError):
        try:
            df["Data"] = pd.to_datetime(df["Data"], dayfirst=True)
        except (ValueError, TypeError) as ex:
            raise ErroreFile("Date non riconosciute nella colonna Data.") from ex
    df["Data"] = df["Data"].dt.normalize()
    try:
        df["Ore"] = (_a_minuti(df["Alle"]) - _a_minuti(df["Dalle"])) / 60
    except Exception as ex:
        raise ErroreFile("Orari non riconosciuti nelle colonne Dalle/Alle.") from ex
    col_att = next((c for c in df.columns if norm_comune(c) == "tipologia attivita"), None)
    df["TipoAttivita"] = (df[col_att].fillna("").astype(str).str.strip() if col_att else "")
    if "Tipologia" in df.columns:
        df["Viaggio"] = df["Tipologia"].astype(str).str.strip().str.casefold() == "viaggio"
    else:
        df["Viaggio"] = False
    scartate = df[df["Ore"].isna() | (df["Ore"] <= 0)]
    return df.drop(scartate.index), scartate


def periodi(df: pd.DataFrame) -> dict[tuple[int, int], int]:
    """{(anno, mese): numero di righe}"""
    s = df.groupby([df["Data"].dt.year, df["Data"].dt.month]).size()
    return {(int(a), int(m)): int(n) for (a, m), n in s.items()}


def df_da_righe(righe, escludi_formazione: bool = True) -> pd.DataFrame:
    """Costruisce il DataFrame di calcolo dalle righe salvate nel database.

    Con `escludi_formazione` le righe di «Formazione ricevuta» non contano: niente ore, giorni
    né importi. Per un mese salvato lo decide la sua spunta `includi_formazione`.
    """
    df = pd.DataFrame(
        [(r.collaboratore, r.data, r.citta, r.ore, r.viaggio, r.tipologia_attivita or "")
         for r in righe],
        columns=["Collaboratore", "Data", "Città", "Ore", "Viaggio", "TipoAttivita"])
    df["Data"] = pd.to_datetime(df["Data"])
    df["Collaboratore"] = df["Collaboratore"].map(grafia_unica(df["Collaboratore"]))
    if escludi_formazione and not df.empty:
        esclusa = df["TipoAttivita"].astype(str).str.strip().str.casefold() == FORMAZIONE_RICEVUTA
        df = df[~esclusa]
    return df.drop(columns="TipoAttivita").reset_index(drop=True)


# ---------------------------------------------------------------------- calcoli
def _fuori_sede(df: pd.DataFrame, sede: str) -> pd.Series:
    return df["Città"].astype(str).str.casefold() != sede.strip().casefold()


COL_DETTAGLIO = ["Collaboratore", "Data", "Città", "Ore attività", "Ore viaggio",
                 "Tariffa", "Origine", "Importo trasferta"]
COL_RIEPILOGO = ["Collaboratore", "Ore lavorate", "Ore in sede", "Ore trasferta",
                 "di cui viaggio", "Giorni lavorati", "Giorni di trasferta", "Importo sede",
                 "Importo trasferta", "Importo totale"]
# colonne che rivelano importi o tariffe: visibili solo agli amministratori
COL_IMPORTI_RIEPILOGO = ["Importo sede", "Importo trasferta", "Importo totale"]
COL_IMPORTI_DETTAGLIO = ["Tariffa", "Origine", "Importo trasferta"]


def senza_importi(riep: pd.DataFrame, det: pd.DataFrame):
    """Copie di riepilogo e dettaglio con solo ore e giorni (nessun importo o tariffa)."""
    return (riep.drop(columns=COL_IMPORTI_RIEPILOGO, errors="ignore"),
            det.drop(columns=COL_IMPORTI_DETTAGLIO, errors="ignore"))


@lru_cache(maxsize=8192)
def norm_comune(nome: str) -> str:
    """Nome confrontabile: minuscolo, senza accenti né punteggiatura («Tortolì» = «tortoli»)."""
    s = unicodedata.normalize("NFKD", str(nome).casefold())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def chiave_nome(nome: str) -> str:
    """Chiave di un lavoratore: la stessa per «ROSSI Mario» e «Rossi Mario»."""
    return norm_comune(nome) or str(nome).strip().casefold()


def grafia_unica(nomi) -> dict[str, str]:
    """{nome: grafia da mostrare}: le grafie dello stesso lavoratore diventano una sola,
    la più usata (a parità, quella non tutta maiuscola)."""
    per_chiave: dict[str, dict[str, int]] = {}
    for nome, n in Counter(nomi).items():
        per_chiave.setdefault(chiave_nome(nome), {})[nome] = n
    return {nome: max(grafie, key=lambda g: (grafie[g], g))
            for grafie in per_chiave.values() for nome in grafie}


def _scelte_per_chiave(scelte: dict) -> dict:
    """Le scelte manuali valgono per il lavoratore, comunque sia scritto il nome."""
    return {(chiave_nome(c), giorno, citta): t for (c, giorno, citta), t in scelte.items()}


def tariffa_trasferta(citta: str, chiave: tuple, scelte: dict | None, zone: dict | None,
                      predefinita: str) -> tuple[str, str]:
    """(tariffa, origine) di una trasferta. Priorità: scelta manuale, zona del comune,
    tariffa predefinita del mese."""
    if scelte and chiave in scelte:
        return scelte[chiave], "manuale"
    z = (zone or {}).get(norm_comune(citta))
    if z:
        return z, "zona"
    return predefinita, "predefinita"


def dettaglio(df: pd.DataFrame, sede: str, includi_viaggio: bool = False,
              tariffe: dict | None = None, scelte: dict | None = None,
              predefinita: str = "CA-OR", zone: dict | None = None) -> pd.DataFrame:
    """Una riga per trasferta. `scelte`: {(collaboratore, date, città): 'CA-OR'|'SS-NU'};
    `zone`: {nome comune normalizzato: tariffa}."""
    tariffe, scelte = tariffe or {}, _scelte_per_chiave(scelte or {})
    if df.empty:
        return pd.DataFrame(columns=COL_DETTAGLIO)
    t = df[_fuori_sede(df, sede)].copy()
    if t.empty:
        return pd.DataFrame(columns=COL_DETTAGLIO)
    t["Ore viaggio"] = t["Ore"].where(t["Viaggio"], 0.0)
    t["Ore attività"] = t["Ore"].where(~t["Viaggio"], 0.0)
    d = (t.groupby(["Collaboratore", "Data", "Città"], as_index=False)
         [["Ore attività", "Ore viaggio"]].sum()
         .sort_values(["Collaboratore", "Data"]))
    d["Data"] = d["Data"].dt.date
    scelta = [tariffa_trasferta(ci, (chiave_nome(c), dt, ci), scelte, zone, predefinita)
              for c, dt, ci in zip(d["Collaboratore"], d["Data"], d["Città"])]
    d["Tariffa"] = [x[0] for x in scelta]
    d["Origine"] = [x[1] for x in scelta]
    ore = d["Ore attività"] + (d["Ore viaggio"] if includi_viaggio else 0.0)
    d["Importo trasferta"] = (ore / ORE_GIORNATA
                              * d["Tariffa"].map(lambda k: tariffe.get(k, 0.0))).round(2)
    return d.reset_index(drop=True)[COL_DETTAGLIO]


def riepilogo(df: pd.DataFrame, sede: str, includi_viaggio: bool = False,
              tariffa: float = 0.0, det: pd.DataFrame | None = None) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame(columns=COL_RIEPILOGO)
    base = df if includi_viaggio else df[~df["Viaggio"]]
    f = _fuori_sede(base, sede)

    out = pd.DataFrame(index=sorted(df["Collaboratore"].unique()))
    out.index.name = "Collaboratore"
    out["Ore lavorate"] = base.groupby("Collaboratore")["Ore"].sum()
    out["Ore in sede"] = base[~f].groupby("Collaboratore")["Ore"].sum()
    out["Ore trasferta"] = base[f].groupby("Collaboratore")["Ore"].sum()
    out["di cui viaggio"] = df[df["Viaggio"]].groupby("Collaboratore")["Ore"].sum()
    out["Giorni lavorati"] = base.groupby("Collaboratore")["Data"].nunique()
    out["Giorni di trasferta"] = (df[_fuori_sede(df, sede)]
                                  .groupby("Collaboratore")["Data"].nunique())
    out["Importo trasferta"] = (det.groupby("Collaboratore")["Importo trasferta"].sum()
                                if det is not None and len(det) else 0.0)
    out = out.fillna(0)
    out["Importo sede"] = (out["Ore in sede"] / ORE_GIORNATA * tariffa).round(2)
    out["Importo totale"] = (out["Importo sede"] + out["Importo trasferta"]).round(2)
    for c in ["Ore lavorate", "Ore in sede", "Ore trasferta", "di cui viaggio"]:
        out[c] = out[c].round(2)
    out["Giorni lavorati"] = out["Giorni lavorati"].astype(int)
    out["Giorni di trasferta"] = out["Giorni di trasferta"].astype(int)
    return out.reset_index()[COL_RIEPILOGO]


def calcola_mese(mese, righe, scelte_db, zone: dict | None = None):
    """Calcolo completo di un mese salvato. Restituisce (riepilogo, dettaglio)."""
    df = df_da_righe(righe, escludi_formazione=not mese.includi_formazione)
    tariffe = {"CA-OR": mese.tariffa_ca_or, "SS-NU": mese.tariffa_ss_nu}
    scelte = {(s.collaboratore, s.data, s.citta): s.tariffa for s in scelte_db}
    det = dettaglio(df, mese.sede, mese.includi_viaggio, tariffe, scelte,
                    mese.tariffa_predefinita, zone)
    riep = riepilogo(df, mese.sede, mese.includi_viaggio, mese.tariffa_giornaliera, det)
    return riep, det


COL_AGGREGATO = ["Collaboratori", "Ore lavorate", "Ore in sede", "Ore trasferta",
                 "Giorni lavorati", "Giorni di trasferta"]
COL_IMPORTI_AGG = ["Importo sede", "Importo trasferta", "Importo totale"]
SENZA_GRUPPO = "Senza gruppo"
MESI_NOMI = ["", "Gennaio", "Febbraio", "Marzo", "Aprile", "Maggio", "Giugno", "Luglio",
             "Agosto", "Settembre", "Ottobre", "Novembre", "Dicembre"]
MESI_ABB = ["Gen", "Feb", "Mar", "Apr", "Mag", "Giu", "Lug", "Ago", "Set", "Ott", "Nov", "Dic"]


def aggrega(df: pd.DataFrame, colonna: str, sede: str, includi_viaggio: bool = False,
            chiavi: list | None = None) -> pd.DataFrame:
    """Somma ore e giorni per `colonna` (es. Gruppo).

    "Giorni lavorati" = somma dei giorni lavorati da ciascun collaboratore (persona-giorno).
    Con `chiavi` si fissano righe e ordine (le assenti restano a zero).
    """
    if chiavi is None:
        chiavi = sorted(df[colonna].unique()) if not df.empty else []
    importi = "Importo sede" in df.columns      # presenti se il df arriva da importi_righe()
    out = pd.DataFrame(0.0, index=chiavi,
                       columns=COL_AGGREGATO + (COL_IMPORTI_AGG if importi else []))
    out.index.name = colonna
    if not df.empty:
        base = df if includi_viaggio else df[~df["Viaggio"]]
        f = _fuori_sede(base, sede)
        chiave = ["Collaboratore", "Data", colonna]
        out["Collaboratori"] = df.groupby(colonna)["Collaboratore"].nunique()
        out["Ore lavorate"] = base.groupby(colonna)["Ore"].sum()
        out["Ore in sede"] = base[~f].groupby(colonna)["Ore"].sum()
        out["Ore trasferta"] = base[f].groupby(colonna)["Ore"].sum()
        out["Giorni lavorati"] = base.drop_duplicates(chiave).groupby(colonna).size()
        out["Giorni di trasferta"] = (df[_fuori_sede(df, sede)]
                                      .drop_duplicates(chiave).groupby(colonna).size())
        if importi:
            out["Importo sede"] = df.groupby(colonna)["Importo sede"].sum()
            out["Importo trasferta"] = df.groupby(colonna)["Importo trasferta"].sum()
    out = out.fillna(0)
    if importi:
        out["Importo totale"] = out["Importo sede"] + out["Importo trasferta"]
        for c in COL_IMPORTI_AGG:
            out[c] = out[c].round(2)
    for c in ("Ore lavorate", "Ore in sede", "Ore trasferta"):
        out[c] = out[c].round(2)
    for c in ("Collaboratori", "Giorni lavorati", "Giorni di trasferta"):
        out[c] = out[c].astype(int)
    return out.reset_index()


def aggrega_gruppi(df: pd.DataFrame, gruppi: dict, sede: str,
                   includi_viaggio: bool = False) -> pd.DataFrame:
    """`gruppi`: {nome: {nomi normalizzati}}. Un collaboratore può stare in più gruppi."""
    if not gruppi:
        return pd.DataFrame(columns=["Gruppo"] + COL_AGGREGATO)
    parti, assegnati = [], set()
    chiavi_nomi = df["Collaboratore"].map(norm_comune)
    for nome, membri in gruppi.items():
        assegnati |= set(membri)
        sub = df[chiavi_nomi.isin(membri)]
        if not sub.empty:
            parti.append(sub.assign(Gruppo=nome))
    chiavi = sorted(gruppi)
    resto = df[~chiavi_nomi.isin(assegnati)]
    if not resto.empty:
        parti.append(resto.assign(Gruppo=SENZA_GRUPPO))
        chiavi.append(SENZA_GRUPPO)
    espanso = (pd.concat(parti, ignore_index=True) if parti
               else df.iloc[0:0].assign(Gruppo=pd.Series(dtype=object)))
    return aggrega(espanso, "Gruppo", sede, includi_viaggio, chiavi)


def importi_righe(df: pd.DataFrame, mese, scelte_db, zone: dict | None = None) -> pd.DataFrame:
    """Aggiunge a ogni riga il suo importo (sede o trasferta).

    Sede: ore / 8 x tariffa giornaliera. Fuori sede: ore / 8 x tariffa della trasferta
    (scelta a mano per collaboratore, giorno e città; altrimenti la zona del comune;
    altrimenti la predefinita del mese).
    Le righe di viaggio valgono solo se incluse nel totale. La somma per collaboratore
    coincide con il riepilogo.
    """
    df = df.copy()
    if df.empty:
        df["Importo sede"] = pd.Series(dtype=float)
        df["Importo trasferta"] = pd.Series(dtype=float)
        return df
    tariffe = {"CA-OR": mese.tariffa_ca_or, "SS-NU": mese.tariffa_ss_nu}
    scelte = _scelte_per_chiave(
        {(s.collaboratore, s.data, s.citta): s.tariffa for s in scelte_db})
    ore = df["Ore"].where(bool(mese.includi_viaggio) | ~df["Viaggio"], 0.0)
    f = _fuori_sede(df, mese.sede)
    chiavi = list(zip(df["Collaboratore"].map(chiave_nome), df["Data"].dt.date, df["Città"]))
    tar_t = pd.Series(
        [tariffe.get(tariffa_trasferta(k[2], k, scelte, zone, mese.tariffa_predefinita)[0], 0.0)
         for k in chiavi], index=df.index)
    df["Importo sede"] = (ore / ORE_GIORNATA * mese.tariffa_giornaliera).where(~f, 0.0)
    df["Importo trasferta"] = (ore / ORE_GIORNATA * tar_t).where(f, 0.0)
    return df


def aggregati_mese(mese, righe, gruppi: dict, scelte_db=(),
                   zone: dict | None = None) -> pd.DataFrame:
    """Totali per gruppo di un mese salvato, con gli importi."""
    df = importi_righe(df_da_righe(righe, escludi_formazione=not mese.includi_formazione), mese, scelte_db, zone)
    return aggrega_gruppi(df, gruppi, mese.sede, mese.includi_viaggio)


def totali(riep: pd.DataFrame) -> dict:
    if riep.empty:
        return dict(collaboratori=0, ore=0.0, giorni=0, giorni_lavorati=0, sede=0.0,
                    trasferta=0.0, totale=0.0)
    return dict(collaboratori=len(riep), ore=float(riep["Ore lavorate"].sum()),
                giorni_lavorati=int(riep["Giorni lavorati"].sum()),
                giorni=int(riep["Giorni di trasferta"].sum()),
                sede=float(riep["Importo sede"].sum()),
                trasferta=float(riep["Importo trasferta"].sum()),
                totale=float(riep["Importo totale"].sum()))


def numero(testo: str) -> float:
    """Accetta 120, 120.5, 120,50 e 1.200,50; un valore non valido solleva ValueError."""
    s = str(testo).replace("€", "").replace(" ", "").strip()
    if not s:
        raise ValueError("vuoto")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    v = float(s)
    if v != v or v in (float("inf"), float("-inf")):
        raise ValueError("non valido")
    return v


# ------------------------------------------------------------------- esportazione
def _sicuro(v):
    """Evita l'iniezione di formule in Excel/CSV: testi che iniziano con = + - @."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def _pulisci_testi(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in df.columns:
        if df[c].dtype == object or str(df[c].dtype).startswith("str"):
            df[c] = df[c].map(_sicuro)
    return df


def esporta_xlsx(mese, riep: pd.DataFrame, det: pd.DataFrame,
                 con_importi: bool = True, per_gruppo: pd.DataFrame | None = None) -> bytes:
    if not con_importi:
        riep, det = senza_importi(riep, det)
    d = det.copy()
    if not d.empty:
        d["Data"] = pd.to_datetime(d["Data"]).dt.strftime("%d/%m/%Y")
    voci = [("Mese", f"{mese.mese:02d}/{mese.anno}"), ("Sede", mese.sede),
            ("Viaggi inclusi nel totale", "Sì" if mese.includi_viaggio else "No"),
            ("Formazione ricevuta retribuita", "Sì" if mese.includi_formazione else "No")]
    if con_importi:
        voci += [("Ore per giornata", ORE_GIORNATA),
                 ("Tariffa giornaliera (€)", mese.tariffa_giornaliera),
                 ("Tariffa trasferta CA-OR (€)", mese.tariffa_ca_or),
                 ("Tariffa trasferta SS-NU (€)", mese.tariffa_ss_nu),
                 ("Tariffa trasferta predefinita", mese.tariffa_predefinita)]
    parametri = pd.DataFrame(voci, columns=["Parametro", "Valore"])
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        _pulisci_testi(riep).to_excel(w, sheet_name="Riepilogo", index=False)
        _pulisci_testi(d).to_excel(w, sheet_name="Dettaglio trasferte", index=False)
        if per_gruppo is not None and not per_gruppo.empty:
            _pulisci_testi(per_gruppo).to_excel(w, sheet_name="Per gruppo", index=False)
        _pulisci_testi(parametri).to_excel(w, sheet_name="Parametri", index=False)
        for ws in w.book.worksheets:
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = (
                    max(len(str(c.value or "")) for c in col) + 3)
        for nome in ("Riepilogo", "Dettaglio trasferte", "Per gruppo"):
            if nome not in w.book.sheetnames:
                continue
            ws = w.book[nome]
            for c in ws[1]:
                if str(c.value).startswith("Importo"):
                    for cella in list(ws[c.column_letter])[1:]:
                        cella.number_format = "#,##0.00"
    return buf.getvalue()


def esporta_csv(riep: pd.DataFrame) -> bytes:
    return _pulisci_testi(riep).to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")


# ------------------------------------------------------------------ riepilogo annuale
NUM_RIEPILOGO = [c for c in COL_RIEPILOGO if c != "Collaboratore"]


def _arrotonda(df: pd.DataFrame, interi=("Giorni lavorati", "Giorni di trasferta",
                                         "Collaboratori")) -> pd.DataFrame:
    for c in df.columns:
        if c in interi:
            df[c] = df[c].astype(int)
        elif df[c].dtype.kind == "f":
            df[c] = df[c].round(2)
    return df


def somma_riepiloghi(lista: list) -> pd.DataFrame:
    """Riepilogo annuale per collaboratore: somma dei riepiloghi mensili."""
    parti = [r for r in lista if not r.empty]
    if not parti:
        return pd.DataFrame(columns=COL_RIEPILOGO)
    tutti = pd.concat(parti)
    tutti["Collaboratore"] = tutti["Collaboratore"].map(grafia_unica(tutti["Collaboratore"]))
    tot = (tutti.groupby("Collaboratore", as_index=False)[NUM_RIEPILOGO].sum()
           .sort_values("Collaboratore"))
    return _arrotonda(tot)[COL_RIEPILOGO].reset_index(drop=True)


def somma_gruppi(lista: list, gruppi: dict, collaboratori_anno: set) -> pd.DataFrame:
    """Totali annuali per gruppo (somma dei mesi). «Collaboratori» = membri attivi nell'anno.

    `gruppi` ha i nomi normalizzati; `collaboratori_anno` i nomi come nell'export."""
    collaboratori_anno = {norm_comune(n) for n in collaboratori_anno}
    parti = [g for g in lista if not g.empty]
    if not gruppi or not parti:
        return pd.DataFrame(columns=["Gruppo"] + COL_AGGREGATO)
    num = [c for c in parti[0].columns if c not in ("Gruppo", "Collaboratori")]
    tot = pd.concat(parti).groupby("Gruppo")[num].sum()
    chiavi = sorted(gruppi) + ([SENZA_GRUPPO] if SENZA_GRUPPO in tot.index else [])
    tot = tot.reindex(chiavi).fillna(0.0)
    assegnati = set().union(*gruppi.values())
    tot.insert(0, "Collaboratori", [
        len(set(gruppi[k]) & collaboratori_anno) if k in gruppi
        else len(collaboratori_anno - assegnati) for k in chiavi])
    tot.index.name = "Gruppo"
    return _arrotonda(tot.reset_index())


def matrice_ore(riep_per_mese: dict) -> pd.DataFrame:
    """Ore lavorate per collaboratore e mese ({numero mese: riepilogo}); NaN dove assente."""
    grafie = grafia_unica(n for r in riep_per_mese.values() for n in r["Collaboratore"])
    nomi = sorted(set(grafie.values()))
    out = pd.DataFrame(index=nomi, columns=MESI_ABB, dtype=float)
    out.index.name = "Collaboratore"
    for m, r in riep_per_mese.items():
        if not r.empty:
            out[MESI_ABB[m - 1]] = r.set_index(
                r["Collaboratore"].map(grafie))["Ore lavorate"].reindex(nomi)
    out["Totale"] = out[MESI_ABB].sum(axis=1).round(2)
    return out.reset_index()


def tabella_mesi(righe_mesi: list, con_importi: bool) -> pd.DataFrame:
    """righe_mesi: dict con nome, collaboratori, ore, giorni_lavorati, giorni, sede, trasferta, totale."""
    colonne = {"nome": "Mese", "collaboratori": "Collaboratori", "ore": "Ore lavorate",
               "giorni_lavorati": "Giorni lavorati", "giorni": "Giorni di trasferta"}
    if con_importi:
        colonne.update(sede="Importo sede", trasferta="Importo trasferta", totale="Importo totale")
    df = pd.DataFrame([{v: r[k] for k, v in colonne.items()} for r in righe_mesi],
                      columns=list(colonne.values()))
    return _arrotonda(df)


def esporta_xlsx_anno(anno: int, per_mese: pd.DataFrame, matrice: pd.DataFrame,
                      riep: pd.DataFrame, per_gruppo: pd.DataFrame,
                      con_importi: bool) -> bytes:
    if not con_importi:
        riep = riep.drop(columns=COL_IMPORTI_RIEPILOGO, errors="ignore")
        per_gruppo = per_gruppo.drop(columns=COL_IMPORTI_AGG, errors="ignore")
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        _pulisci_testi(per_mese).to_excel(w, sheet_name="Per mese", index=False)
        _pulisci_testi(matrice).to_excel(w, sheet_name="Ore per mese", index=False)
        _pulisci_testi(riep).to_excel(w, sheet_name="Per collaboratore", index=False)
        if not per_gruppo.empty:
            _pulisci_testi(per_gruppo).to_excel(w, sheet_name="Per gruppo", index=False)
        for ws in w.book.worksheets:
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = (
                    max(len(str(c.value or "")) for c in col) + 3)
            for c in ws[1]:
                if str(c.value).startswith("Importo"):
                    for cella in list(ws[c.column_letter])[1:]:
                        cella.number_format = "#,##0.00"
    return buf.getvalue()


def esporta_xlsx_lavoratore(nome: str, anni: list, complessivo: dict, con_importi: bool) -> bytes:
    """Excel con il riepilogo di un lavoratore: un foglio per mese e uno per anno.

    `anni`: [{anno, righe:[{nome (mese), <colonne del riepilogo>}], tot:{...}}], dal più recente.
    """
    colonne = [c for c in COL_RIEPILOGO
               if c != "Collaboratore" and (con_importi or c not in COL_IMPORTI_RIEPILOGO)]
    per_mese = [{"Anno": a["anno"], "Mese": r["nome"], **{c: r[c] for c in colonne}}
                for a in reversed(anni) for r in a["righe"]]
    per_anno = [{"Anno": a["anno"], **{c: a["tot"][c] for c in colonne}} for a in reversed(anni)]
    per_anno.append({"Anno": "Totale", **{c: complessivo[c] for c in colonne}})
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        pd.DataFrame(per_mese).to_excel(w, sheet_name="Per mese", index=False)
        pd.DataFrame(per_anno).to_excel(w, sheet_name="Per anno", index=False)
        for ws in w.book.worksheets:
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = (
                    max(len(str(c.value or "")) for c in col) + 3)
            for c in ws[1]:
                if str(c.value).startswith("Importo"):
                    for cella in list(ws[c.column_letter])[1:]:
                        cella.number_format = "#,##0.00"
    return buf.getvalue()
