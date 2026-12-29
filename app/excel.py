"""Scrittura dei file Excel e CSV: un solo punto per formati, larghezze e testi sicuri."""
import io
import re
from collections.abc import Callable

import pandas as pd

TIPO_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TIPO_CSV = "text/csv; charset=utf-8"
FORMATO_EURO = "#,##0.00"


def sicuro(v):
    """Evita l'iniezione di formule in Excel/CSV: testi che iniziano con = + - @."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def pulisci_testi(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in df.columns:
        if df[c].dtype == object or str(df[c].dtype).startswith("str"):
            df[c] = df[c].map(sicuro)
    return df


def adatta_colonne(ws, margine: int = 3, minimo: int = 0, massimo: int = 255) -> None:
    """Larghezza di ogni colonna in base al testo più lungo."""
    for col in ws.columns:
        larghezza = max(len(str(c.value or "")) for c in col) + margine
        ws.column_dimensions[col[0].column_letter].width = min(massimo, max(minimo, larghezza))


def _in_euro(titolo) -> bool:
    titolo = str(titolo)
    return titolo.startswith("Importo") or "(€)" in titolo or titolo == "Costo totale del mese"


def nome_foglio(nome: str, usati) -> str:
    """Nome accettato da Excel: al massimo 31 caratteri, senza []:*?/\\ e senza doppioni."""
    base = re.sub(r"[\[\]:*?/\\]", " ", nome).strip(" '")[:31].strip(" '") or "Foglio"
    presenti = {u.casefold() for u in usati}
    nome, n = base, 2
    while nome.casefold() in presenti:
        nome = f"{base[:27]} {n}"
        n += 1
    return nome


def traduci_colonne(df: pd.DataFrame, et: Callable) -> pd.DataFrame:
    return df.set_axis([sicuro(et(c)) for c in df.columns], axis=1)


def crea_xlsx(fogli: dict[str, pd.DataFrame], larghezza_massima: int = 255,
              et: Callable = str) -> bytes:
    """Un foglio per voce di `fogli`; le colonne di importi hanno il formato in euro.

    `et` traduce i nomi di fogli e colonne nelle etichette scelte dall'amministratore."""
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for nome, df in fogli.items():
            foglio = nome_foglio(et(nome), w.book.sheetnames)
            traduci_colonne(pulisci_testi(df), et).to_excel(w, sheet_name=foglio, index=False)
            ws = w.book[foglio]
            adatta_colonne(ws, massimo=larghezza_massima)
            for titolo, col in zip(df.columns, ws.columns):
                if _in_euro(titolo):
                    for cella in col[1:]:
                        cella.number_format = FORMATO_EURO
    return buf.getvalue()


def crea_csv(df: pd.DataFrame, et: Callable = str) -> bytes:
    return traduci_colonne(pulisci_testi(df), et).to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")
