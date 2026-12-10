"""Elenco dei comuni con la zona tariffaria (CA-OR / SS-NU): lettura, importazione, precarico."""
import io
import re
from pathlib import Path

import pandas as pd
from sqlalchemy import delete, select

from .calcolo import TARIFFE_TRASF, norm_comune
from .models import Comune

ELENCO_PREDEFINITO = Path(__file__).parent / "data" / "comuni_sardegna.csv"
MAX_RIGHE = 5000


class ErroreElenco(ValueError):
    """Problema nell'elenco caricato, con un messaggio leggibile dall'utente."""


def normalizza_tariffa(valore: str) -> str:
    """«ca-or», «CA OR», «ca_or» -> «CA-OR»."""
    return re.sub(r"[\s_\u2010-\u2015]+", "-", str(valore).strip().upper())


def interpreta_elenco(contenuto: bytes) -> list[dict]:
    """Legge un CSV con le colonne comune, [provincia], riferimento (o tariffa / zona).

    Accetta «,» o «;» come separatore e UTF-8 (anche con BOM) o Windows-1252. Le righe vuote
    si ignorano; se un comune ripetuto compare più volte vale l'ultima riga. Tutto o niente:
    una riga con zona non valida annulla l'importazione.
    """
    for codifica in ("utf-8-sig", "cp1252"):
        try:
            testo = contenuto.decode(codifica)
            break
        except UnicodeDecodeError:
            continue
    try:
        df = pd.read_csv(io.StringIO(testo), sep=None, engine="python", dtype=str,
                         keep_default_na=False)
    except Exception as ex:
        raise ErroreElenco(f"Impossibile leggere il file: {ex}") from ex
    df.columns = [str(c).strip().lower() for c in df.columns]
    col_zona = next((c for c in ("riferimento", "tariffa", "zona") if c in df.columns), None)
    if "comune" not in df.columns or col_zona is None:
        raise ErroreElenco("Servono le colonne «comune» e «riferimento» (la zona CA-OR o SS-NU); "
                           "«provincia» è facoltativa.")
    if len(df) > MAX_RIGHE:
        raise ErroreElenco(f"Troppe righe (massimo {MAX_RIGHE}).")

    voci, errori = {}, []
    for i, riga in enumerate(df.to_dict("records"), start=2):     # riga 1 = intestazione
        nome = " ".join(str(riga["comune"]).split())
        zona_grezza = str(riga[col_zona]).strip()
        if not nome and not zona_grezza:
            continue                                               # riga vuota
        zona = normalizza_tariffa(zona_grezza)
        if not nome or len(nome) > 200:
            errori.append(f"riga {i}: nome del comune mancante o troppo lungo")
        elif zona not in TARIFFE_TRASF:
            errori.append(f"riga {i} ({nome}): zona «{zona_grezza}» non valida")
        else:
            voci[norm_comune(nome)] = dict(
                nome=nome, nome_norm=norm_comune(nome), tariffa=zona,
                provincia=" ".join(str(riga.get("provincia", "")).split())[:100])
    if errori:
        altri = f" (e altri {len(errori) - 5})" if len(errori) > 5 else ""
        raise ErroreElenco("Elenco non importato: " + "; ".join(errori[:5]) + altri
                           + f". Le zone ammesse sono {' e '.join(TARIFFE_TRASF)}.")
    if not voci:
        raise ErroreElenco("Il file non contiene comuni.")
    return list(voci.values())


def importa_elenco(db, voci: list[dict], sostituisci: bool) -> tuple[int, int]:
    """Salva i comuni. Con `sostituisci` svuota prima l'elenco. Restituisce (nuovi, aggiornati)."""
    if sostituisci:
        db.execute(delete(Comune))
        db.flush()
    esistenti = {c.nome_norm: c for c in db.scalars(select(Comune))}
    nuovi = aggiornati = 0
    for v in voci:
        c = esistenti.get(v["nome_norm"])
        if c is None:
            db.add(Comune(**v))
            nuovi += 1
        else:
            if (c.tariffa, c.provincia, c.nome) != (v["tariffa"], v["provincia"] or c.provincia,
                                                    v["nome"]):
                aggiornati += 1
            c.nome, c.tariffa = v["nome"], v["tariffa"]
            c.provincia = v["provincia"] or c.provincia
    db.commit()
    return nuovi, aggiornati


def carica_predefinito(db) -> int:
    """Precarica l'elenco dei comuni della Sardegna se la tabella è vuota."""
    if db.scalar(select(Comune.id).limit(1)) is not None or not ELENCO_PREDEFINITO.exists():
        return 0
    voci = interpreta_elenco(ELENCO_PREDEFINITO.read_bytes())
    importa_elenco(db, voci, sostituisci=False)
    return len(voci)


def mappa_zone(db) -> dict:
    """{nome normalizzato: tariffa} per il calcolo."""
    return {c.nome_norm: c.tariffa for c in db.scalars(select(Comune))}
