"""Zone tariffarie dei comuni."""
import pandas as pd
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy import or_, select

from .. import calcolo, excel, zone as zone_mod
from ..comuni import fuori_sardegna
from ..models import Comune, Mese, Riga
from ..servizi import non_formazione_ricevuta
from ..web import allegato, controlla_csrf, flash, get_db, render, solo_admin, vai

router = APIRouter()


# ----------------------------------------------------------------- zone
def _non_riconosciute(db, zone: dict) -> list[dict]:
    """Città fuori sede nei mesi caricati senza zona (i comuni non sardi sono già in SS-NU)."""
    conta: dict[str, dict] = {}
    for citta, coll, giorno, sede in db.execute(
            select(Riga.citta, Riga.collaboratore, Riga.data, Mese.sede)
            .join(Mese, Mese.id == Riga.mese_id)
            .where(or_(Mese.includi_formazione, non_formazione_ricevuta())).distinct()):
        chiave = calcolo.norm_comune(citta)
        if (citta.strip().casefold() == sede.strip().casefold()
                or not chiave or chiave in zone or fuori_sardegna(chiave)):
            continue
        voce = conta.setdefault(chiave, dict(nome=citta, trasferte=0))
        voce["trasferte"] += 1
    return sorted(conta.values(), key=lambda v: (-v["trasferte"], v["nome"]))

def _comune_o_404(db, cid: int) -> Comune:
    c = db.get(Comune, cid)
    if c is None:
        raise HTTPException(404, "Comune non trovato.")
    return c

def _tariffa_valida(t: str) -> str:
    t = zone_mod.normalizza_tariffa(t)
    if t not in calcolo.TARIFFE_TRASF:
        raise HTTPException(400, "Zona non valida.")
    return t

@router.get("/zone")
def zone_pagina(request: Request, q: str = "", zona: str = "",
                u=Depends(solo_admin), db=Depends(get_db)):
    tutti = db.scalars(select(Comune).order_by(Comune.nome)).all()
    conteggio = {t: sum(1 for c in tutti if c.tariffa == t) for t in calcolo.TARIFFE_TRASF}
    zona = zona if zona in calcolo.TARIFFE_TRASF else ""
    qn = calcolo.norm_comune(q)
    visibili = [c for c in tutti
                if (not qn or qn in c.nome_norm or qn in calcolo.norm_comune(c.provincia))
                and (not zona or c.tariffa == zona)]
    return render(request, "zone.html", u, comuni=visibili[:100], n_visibili=len(visibili),
                  conteggio=conteggio, totale=len(tutti), q=q[:100], zona=zona,
                  non_riconosciute=_non_riconosciute(db, {c.nome_norm: 1 for c in tutti}),
                  tariffe=calcolo.TARIFFE_TRASF)

@router.post("/zone/importa")
def zone_importa(request: Request, file: UploadFile = File(...), csrf: str = Form(""),
                 sostituisci: str | None = Form(None), u=Depends(solo_admin),
                 db=Depends(get_db)):
    controlla_csrf(request, csrf)
    contenuto = file.file.read(1_000_001)
    if len(contenuto) > 1_000_000:
        flash(request, "File troppo grande (massimo 1 MB).", "errore")
        return vai("/zone")
    try:
        voci = zone_mod.interpreta_elenco(contenuto)
    except zone_mod.ErroreElenco as ex:
        flash(request, str(ex), "errore")
        return vai("/zone")
    nuovi, aggiornati = zone_mod.importa_elenco(db, voci, bool(sostituisci))
    flash(request, f"Elenco importato: {len(voci)} comuni ({nuovi} nuovi, {aggiornati} aggiornati)."
          + (" L'elenco precedente è stato sostituito." if sostituisci else "")
          + " Le zone valgono anche per i mesi già caricati; le scelte manuali sulle singole "
            "trasferte restano.")
    return vai("/zone")

@router.post("/zone/nuovo")
def zone_nuovo(request: Request, csrf: str = Form(""), nome: str = Form(""),
               provincia: str = Form(""), tariffa: str = Form(""),
               u=Depends(solo_admin), db=Depends(get_db)):
    controlla_csrf(request, csrf)
    tariffa = _tariffa_valida(tariffa)
    nome = " ".join(nome.split())
    if not nome or len(nome) > 200 or not calcolo.norm_comune(nome):
        flash(request, "Indica il nome del comune (max 200 caratteri).", "errore")
        return vai("/zone")
    chiave = calcolo.norm_comune(nome)
    esistente = db.scalar(select(Comune).where(Comune.nome_norm == chiave))
    if esistente:
        esistente.tariffa = tariffa
        msg = f"Zona di «{esistente.nome}» aggiornata a {tariffa}."
    else:
        db.add(Comune(nome=nome, nome_norm=chiave, tariffa=tariffa,
                      provincia=" ".join(provincia.split())[:100]))
        msg = f"«{nome}» aggiunto alla zona {tariffa}."
    db.commit()
    flash(request, msg + " Vale anche per i mesi già caricati.")
    return vai("/zone")

@router.post("/zone/{cid}/tariffa")
def zone_tariffa(cid: int, request: Request, csrf: str = Form(""), tariffa: str = Form(""),
                 q: str = Form(""), zona: str = Form(""), u=Depends(solo_admin),
                 db=Depends(get_db)):
    controlla_csrf(request, csrf)
    c = _comune_o_404(db, cid)
    c.tariffa = _tariffa_valida(tariffa)
    db.commit()
    flash(request, f"Zona di «{c.nome}» aggiornata a {c.tariffa}. Vale anche per i mesi già "
                   "caricati (le scelte manuali sulle singole trasferte restano).")
    from urllib.parse import urlencode
    filtri = urlencode({k: v for k, v in (("q", q), ("zona", zona)) if v})
    return vai("/zone" + (f"?{filtri}" if filtri else ""))

@router.post("/zone/{cid}/elimina")
def zone_elimina(cid: int, request: Request, csrf: str = Form(""),
                 u=Depends(solo_admin), db=Depends(get_db)):
    controlla_csrf(request, csrf)
    c = _comune_o_404(db, cid)
    nome = c.nome
    db.delete(c)
    db.commit()
    flash(request, f"«{nome}» rimosso dall'elenco: le sue trasferte useranno la tariffa "
                   + (f"{calcolo.TARIFFA_FUORI_SARDEGNA}, perché è fuori dalla Sardegna."
                      if fuori_sardegna(calcolo.norm_comune(nome)) else "predefinita del mese."))
    return vai("/zone")

@router.get("/zone/esporta.csv")
def zone_esporta(u=Depends(solo_admin), db=Depends(get_db)):
    righe = db.scalars(select(Comune).order_by(Comune.nome)).all()
    df = pd.DataFrame([(c.nome, c.provincia, c.tariffa) for c in righe],
                      columns=["comune", "provincia", "riferimento"])
    return allegato(excel.crea_csv(df), "comuni_zone.csv", excel.TIPO_CSV)
