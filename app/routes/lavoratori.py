"""Elenco lavoratori e scheda del singolo lavoratore."""
import re

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select

from .. import calcolo, etichette
from ..confronto import ORE_E_COSTO, SOLO_COSTO, SOLO_ORE, Archivio
from ..excel import TIPO_XLSX
from ..models import GruppoMembro, SpesaVoce
from ..web import MESI_IT, allegato, get_db, render, utente_corrente

router = APIRouter()


# ------------------------------------------------------------- lavoratori
def _nomi_con_ore(archivio: Archivio, anno: int | None = None) -> set[str]:
    return {calcolo.chiave_nome(n) for m in archivio.mesi(anno)
            for n in archivio.riepilogo(m)["Collaboratore"]}


def _lavoratori_senza_ore(archivio: Archivio, anno: int | None, con_costi: bool) -> list[dict]:
    """Tutti i lavoratori noti all'app che non hanno ore SIMI nel periodo.

    I nomi si cercano in ogni anno, così il filtro non fa sparire nessuno; i costi sono solo
    quelli del periodo. PDF dei costi e note spese sono riservati agli amministratori: senza
    `con_costi` non si leggono."""
    con_ore, con_scheda = _nomi_con_ore(archivio, anno), _nomi_con_ore(archivio)
    trovati = {}

    def voce(nome, fonte):
        chiave = calcolo.chiave_nome(nome)
        if not chiave or chiave in con_ore:
            return None
        r = trovati.setdefault(chiave, dict(nome=nome.strip(), fonti=[], mesi=set(), cent=0,
                                            scheda=chiave in con_scheda))
        if fonte not in r["fonti"]:
            r["fonti"].append(fonte)
        return r

    for m in archivio.mesi():
        for nome in archivio.nomi_simi(m):
            voce(nome, "Export SIMI")
    if con_costi:
        for c in archivio.costi():
            for v in c.voci:
                r = voce(v.nome, "Costi del personale")
                if r is not None:
                    r["scheda"] = True
                    if anno is None or c.anno == anno:
                        r["mesi"].add((c.anno, c.mese))
                        r["cent"] += v.totale_cent
        for nome in archivio.db.scalars(select(SpesaVoce.dipendente).distinct()
                                        .order_by(SpesaVoce.dipendente)):
            voce(nome, "Costi (note spese)")
    for nome in archivio.db.scalars(select(GruppoMembro.collaboratore).distinct()
                                    .order_by(GruppoMembro.collaboratore)):
        voce(nome, "Gruppi")
    return sorted((dict(nome=r["nome"], fonti=r["fonti"], scheda=r["scheda"],
                        mesi_costo=len(r["mesi"]), costo=r["cent"] / 100)
                   for r in trovati.values()), key=lambda r: r["nome"].casefold())

def _senza_importi_dict(d: dict) -> dict:
    return {k: v for k, v in d.items() if not k.startswith("Importo")}

@router.get("/lavoratori")
def elenco_lavoratori(request: Request, q: str = "", anno: str = "",
                      u=Depends(utente_corrente), db=Depends(get_db)):
    archivio = Archivio(db)
    anni = {m.anno for m in archivio.mesi()}
    if u.is_admin:
        anni |= {c.anno for c in archivio.costi()}
    anni = sorted(anni, reverse=True)
    sel = int(anno) if anno.isdigit() and int(anno) in anni else None
    parti = [archivio.riepilogo(m) for m in archivio.mesi(sel)]
    tot = calcolo.somma_riepiloghi(parti)
    mesi_n = {}
    for r in parti:
        for n in r["Collaboratore"]:
            chiave = calcolo.chiave_nome(n)
            mesi_n[chiave] = mesi_n.get(chiave, 0) + 1
    gruppi = archivio.gruppi
    qn = calcolo.norm_comune(q)
    righe = []
    for r in tot.to_dict("records"):
        nome = r["Collaboratore"]
        if qn and qn not in calcolo.norm_comune(nome):
            continue
        r["Mesi"] = mesi_n.get(calcolo.chiave_nome(nome), 0)
        r["Gruppi"] = ", ".join(sorted(g for g, membri in gruppi.items()
                                       if calcolo.norm_comune(nome) in membri))
        righe.append(r if u.is_admin else _senza_importi_dict(r))
    senza_ore = [r for r in _lavoratori_senza_ore(archivio, sel, u.is_admin)
                 if qn in calcolo.norm_comune(r["nome"])]
    return render(request, "lavoratori.html", u, lavoratori=righe, senza_ore=senza_ore, anni=anni, anno=sel,
                  q=q[:100])

def _riepilogo_di(riep: pd.DataFrame, chiave: str) -> pd.DataFrame:
    return riep[riep["Collaboratore"].map(calcolo.chiave_nome) == chiave]


def _totale(nome: str, riepiloghi: list) -> dict:
    """Somma dei riepiloghi del lavoratore; tutto a zero se non ha mesi con ore."""
    somma = calcolo.somma_riepiloghi(riepiloghi)
    if somma.empty:
        return {c: 0.0 for c in calcolo.COL_RIEPILOGO} | {
            "Collaboratore": nome, "Giorni lavorati": 0, "Giorni di trasferta": 0}
    return somma.to_dict("records")[0]


def _confronto_periodo(costo_mese, chiave: str, importo: float | None) -> dict:
    """Costo del lavoratore nel PDF del mese. `importo` è None se non ha ore SIMI."""
    # Un dipendente può avere più matricole nello stesso PDF: si sommano.
    centesimi = [v.totale_cent for v in (costo_mese.voci if costo_mese else [])
                 if calcolo.chiave_nome(v.nome) == chiave]
    totale = sum(centesimi) / 100
    if costo_mese is None:
        stato = "PDF costi non caricato"
    elif importo is not None:
        stato = ORE_E_COSTO if centesimi else SOLO_ORE
    else:
        stato = SOLO_COSTO if totale > 0 else "Né ore né costo"
    costo, senza_ore = (totale, 0.0) if importo is not None else (0.0, totale)
    return dict(costo_pdf=costo, costo_senza_ore=senza_ore,
                differenza=round((importo or 0.0) - costo, 2), stato_confronto=stato)


def _somma_costi(tot: dict, righe: list[dict]) -> dict:
    costo = round(sum(r["costo_pdf"] for r in righe), 2)
    return tot | dict(costo_pdf=costo,
                      costo_senza_ore=round(sum(r["costo_senza_ore"] for r in righe), 2),
                      differenza=round(tot["Importo totale"] - costo, 2))


def _righe_anno(archivio: Archivio, anno: int, nome: str, con_importi: bool) -> tuple:
    """(righe, riepiloghi) dei mesi dell'anno con ore o, per gli amministratori, con un PDF."""
    chiave = calcolo.chiave_nome(nome)
    righe, riepiloghi = [], []
    for n in archivio.periodi(anno):
        m = archivio.mese(anno, n)
        costo_mese = archivio.costo(anno, n) if con_importi else None
        riep = _riepilogo_di(archivio.riepilogo(m), chiave) if m else None
        attivo = riep is not None and not riep.empty
        if not attivo and costo_mese is None:
            continue
        if attivo:
            riepiloghi.append(riep)
        riga = _totale(nome, [riep] if attivo else []) | dict(
            id=m.id if m else None, nome=MESI_IT[n])
        if con_importi:
            riga |= _confronto_periodo(costo_mese, chiave,
                                       riga["Importo totale"] if attivo else None)
        righe.append(riga)
    return righe, riepiloghi


def _scheda(db, nome: str, con_importi: bool) -> dict:
    """Storico individuale; per gli amministratori include anche il confronto con i PDF."""
    archivio = Archivio(db)

    def totale(righe, riepiloghi):
        tot = _totale(nome, riepiloghi)
        return _somma_costi(tot, righe) if con_importi else _senza_importi_dict(tot)

    anni, tutte, tutti_riepiloghi = [], [], []
    for anno in reversed(archivio.anni()):
        righe, riepiloghi = _righe_anno(archivio, anno, nome, con_importi)
        if not righe:
            continue
        anni.append(dict(
            anno=anno, tot=totale(righe, riepiloghi),
            righe=righe if con_importi else [_senza_importi_dict(r) for r in righe],
            mesi_costi=len(archivio.costi(anno)) if con_importi else 0,
            mesi_importi=len(riepiloghi),
            mesi_confrontati=sum(r.get("stato_confronto") == ORE_E_COSTO for r in righe)))
        tutte += righe
        tutti_riepiloghi += riepiloghi
    if not nome or not anni:
        raise HTTPException(404, "Lavoratore non trovato.")
    chiave = calcolo.chiave_nome(nome)
    gruppi = sorted(g for g, membri in archivio.gruppi.items() if chiave in membri)
    return dict(anni=anni, complessivo=totale(tutte, tutti_riepiloghi), gruppi=gruppi,
                n_mesi=len(tutti_riepiloghi))

@router.get("/lavoratore")
def scheda_lavoratore(request: Request, nome: str = "", u=Depends(utente_corrente),
                      db=Depends(get_db)):
    nome = nome.strip()[:200]
    return render(request, "lavoratore.html", u, nome=nome, **_scheda(db, nome, u.is_admin))

@router.get("/lavoratore/esporta.xlsx")
def esporta_lavoratore(nome: str = "", u=Depends(utente_corrente), db=Depends(get_db)):
    nome = nome.strip()[:200]
    d = _scheda(db, nome, u.is_admin)
    corpo = calcolo.esporta_xlsx_lavoratore(nome, d["anni"], d["complessivo"], u.is_admin,
                                            etichette.traduttore(db))
    sicuro = re.sub(r"[^A-Za-z0-9]+", "_", calcolo.norm_comune(nome)).strip("_") or "lavoratore"
    return allegato(corpo, f"Riepilogo_{sicuro}.xlsx", TIPO_XLSX)
