"""Scrittura dei file Excel e CSV: un solo punto per formati, larghezze e testi sicuri."""
import io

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
    return titolo.startswith("Importo") or "(€)" in titolo or titolo == "G TOTALI GENERALI"


def crea_xlsx(fogli: dict[str, pd.DataFrame], larghezza_massima: int = 255) -> bytes:
    """Un foglio per voce di `fogli`; le colonne di importi hanno il formato in euro."""
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for nome, df in fogli.items():
            pulisci_testi(df).to_excel(w, sheet_name=nome, index=False)
            ws = w.book[nome]
            adatta_colonne(ws, massimo=larghezza_massima)
            for col in ws.columns:
                if _in_euro(col[0].value):
                    for cella in col[1:]:
                        cella.number_format = FORMATO_EURO
    return buf.getvalue()


def crea_csv(df: pd.DataFrame) -> bytes:
    return pulisci_testi(df).to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")
