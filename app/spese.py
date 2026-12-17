"""Lettura delle note spese mensili (export Excel: un foglio per dipendente).

Ogni foglio ha una o due tabelle, ciascuna preceduta da un titolo:
- «Rimborsi spese»: Viaggio di riferimento, Categoria di spesa, Descrizione, Data,
  Processata da, Costo, Costo rimborsabile, (nota), Dipendente, IBAN, Matricola, CF;
- «Rimborsi chilometrici»: come sopra più Veicolo, Partenza, Destinazione,
  Tipo viaggio, KM, Euro/KM.
Le colonne si riconoscono dall'intestazione, non dalla posizione. Le righe dei totali
(solo un importo, senza categoria) vengono ignorate.

Chi ha pagato: «Costo rimborsabile» a 0 significa spesa pagata dall'azienda; altrimenti
l'ha anticipata il dipendente e gli viene rimborsata in busta paga.

IBAN e codice fiscale non vengono letti né salvati.
"""
import io
import re
from collections import Counter
from datetime import date, datetime

from openpyxl import load_workbook

from .web import MESI_IT


class ErroreSpese(ValueError):
    """Problema nel file delle spese, con un messaggio leggibile dall'utente."""


TITOLI = {"rimborsi spese": "spesa", "rimborsi chilometrici": "chilometrico"}
COLONNE = {
    "viaggio di riferimento": "viaggio",
    "categoria di spesa": "categoria",
    "descrizione": "descrizione",
    "data": "data",
    "costo": "costo",
    "costo rimborsabile": "rimborsabile",
    "dipendente": "dipendente",
    "numero di matricola": "matricola",
    "km": "km",
    "destinazione": "destinazione",
}
OBBLIGATORIE = ("categoria", "data", "costo", "rimborsabile")
MESI = {nome.lower(): i for i, nome in enumerate(MESI_IT) if nome}


def _testo(v) -> str:
    return "" if v is None else str(v).strip()


def _importo_cent(v, dove: str) -> int:
    if v is None or _testo(v) == "":
        return 0
    if isinstance(v, (int, float)):
        return int(round(float(v) * 100))
    s = _testo(v).replace("€", "").replace(" ", "")
    s = s.replace(".", "").replace(",", ".") if "," in s else s
    try:
        return int(round(float(s) * 100))
    except ValueError:
        raise ErroreSpese(f"{dove}: importo non valido «{v}».") from None


def _data(v, dove: str) -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = _testo(v)
    for formato in ("%d/%m/%Y", "%Y-%m-%d", "%d/%m/%y"):
        try:
            return datetime.strptime(s, formato).date()
        except ValueError:
            pass
    raise ErroreSpese(f"{dove}: data non valida «{s}».")


def _periodo_da_nome(nome_file: str) -> tuple[int, int] | None:
    """«Spese NT_SARDEGNA - Novembre 2026.xlsx» → (2026, 11)."""
    for parola, anno in re.findall(r"([A-Za-z]+)[\s_-]+(\d{4})", nome_file or ""):
        if parola.lower() in MESI:
            return int(anno), MESI[parola.lower()]
    return None


def _ditta_da_nome(nome_file: str) -> str:
    m = re.match(r"\s*Spese\s+(.+?)\s+-\s+", nome_file or "", re.IGNORECASE)
    return m.group(1).replace("_", " ").strip() if m else ""


def _voci_foglio(ws) -> list[dict]:
    voci, tipo, colonne = [], "spesa", None
    nome_foglio = ws.title.replace("_", " ").strip()
    somma_tabella = 0           # rimborsabile della tabella in corso, per il controllo col totale
    for riga in ws.iter_rows(values_only=True):
        celle = [_testo(c) for c in riga]
        prima = celle[0].lower() if celle else ""
        if prima in TITOLI:                       # inizio di una nuova tabella
            tipo, colonne, somma_tabella = TITOLI[prima], None, 0
            continue
        intestazioni = {c.lower(): i for i, c in enumerate(celle) if c}
        if "categoria di spesa" in intestazioni and "costo" in intestazioni:
            colonne = {COLONNE[k]: i for k, i in intestazioni.items() if k in COLONNE}
            mancanti = [c for c in OBBLIGATORIE if c not in colonne]
            if mancanti:
                raise ErroreSpese(f"Foglio «{ws.title}»: mancano le colonne {', '.join(mancanti)}.")
            continue
        if colonne is None:
            continue

        def val(nome):
            i = colonne.get(nome)
            return riga[i] if i is not None and i < len(riga) else None

        categoria = _testo(val("categoria"))
        if not categoria:
            # Riga dei totali: solo il rimborsabile complessivo, da confrontare con le voci.
            totale = val("rimborsabile")
            if isinstance(totale, (int, float)) and _importo_cent(totale, "") != somma_tabella:
                raise ErroreSpese(f"Foglio «{ws.title}»: il totale rimborsabile del file "
                                  f"({totale:.2f}) non corrisponde alla somma delle voci "
                                  f"({somma_tabella / 100:.2f}).")
            continue
        dove = f"Foglio «{ws.title}», {categoria}"
        costo = _importo_cent(val("costo"), dove)
        rimborsabile = _importo_cent(val("rimborsabile"), dove)
        if costo < 0 or rimborsabile < 0 or rimborsabile > costo:
            raise ErroreSpese(f"{dove}: costo {costo / 100} e rimborsabile {rimborsabile / 100} incoerenti.")
        descrizione = _testo(val("descrizione"))
        if tipo == "chilometrico" and not descrizione:
            descrizione = _testo(val("destinazione"))
        somma_tabella += rimborsabile
        km = val("km")
        matricola = _testo(val("matricola"))
        voci.append(dict(
            dipendente=(_testo(val("dipendente")) or nome_foglio)[:200],
            matricola=matricola[:30],
            tipo=tipo,
            categoria=categoria[:100],
            descrizione=descrizione[:300],
            viaggio=_testo(val("viaggio"))[:300],
            data=_data(val("data"), dove),
            km=float(km) if isinstance(km, (int, float)) else None,
            costo_cent=costo,
            rimborsabile_cent=rimborsabile,
        ))
    return voci


def leggi_excel(contenuto: bytes, nome_file: str = "") -> dict:
    """Restituisce dict(anno, mese, ditta, voci=[...]). Solleva ErroreSpese."""
    try:
        wb = load_workbook(io.BytesIO(contenuto), read_only=True, data_only=True)
    except Exception as ex:
        raise ErroreSpese(f"Impossibile leggere il file Excel: {ex}") from ex
    voci = []
    try:
        for ws in wb.worksheets:
            voci.extend(_voci_foglio(ws))
    finally:
        wb.close()
    if not voci:
        raise ErroreSpese("Il file non contiene spese: servono le tabelle «Rimborsi spese» "
                          "o «Rimborsi chilometrici» con l'intestazione «Categoria di spesa».")
    periodo = _periodo_da_nome(nome_file)
    if periodo is None:   # il mese più frequente nelle date
        periodo = Counter((v["data"].year, v["data"].month) for v in voci).most_common(1)[0][0]
    anno, mese = periodo
    return dict(anno=anno, mese=mese, ditta=_ditta_da_nome(nome_file), voci=voci)
