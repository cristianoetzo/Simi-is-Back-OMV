"""Gruppi di lavoratori."""

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy import select

from .. import calcolo
from ..models import Gruppo, GruppoMembro
from ..servizi import lavoratori_noti, nome_gruppo_valido
from ..web import controlla_csrf, flash, get_db, render, solo_admin, utente_corrente, vai

router = APIRouter()


# --------------------------------------------------------------- gruppi
@router.get("/gruppi")
def elenco_gruppi(request: Request, u=Depends(utente_corrente), db=Depends(get_db)):
    gruppi = db.scalars(select(Gruppo).order_by(Gruppo.nome)).all()
    return render(request, "gruppi.html", u, gruppi=gruppi)

@router.post("/gruppi/nuovo")
def nuovo_gruppo(request: Request, csrf: str = Form(""), nome: str = Form(""),
                 u=Depends(solo_admin), db=Depends(get_db)):
    controlla_csrf(request, csrf)
    try:
        g = Gruppo(nome=nome_gruppo_valido(db, nome))
    except ValueError as ex:
        flash(request, str(ex), "errore")
        return vai("/gruppi")
    db.add(g)
    db.commit()
    flash(request, f"Gruppo «{g.nome}» creato: ora scegli i lavoratori.")
    return vai(f"/gruppi/{g.id}")

def _gruppo_o_404(db, gid: int) -> Gruppo:
    g = db.get(Gruppo, gid)
    if g is None:
        raise HTTPException(404, "Gruppo non trovato.")
    return g

@router.get("/gruppi/{gid}")
def modifica_gruppo(gid: int, request: Request, u=Depends(solo_admin), db=Depends(get_db)):
    g = _gruppo_o_404(db, gid)
    # Una voce per lavoratore, con la grafia degli export SIMI quando c'è.
    simi, altri = lavoratori_noti(db)
    attuali = {x.collaboratore_norm for x in g.membri}

    def voci(noti):
        return [dict(nome=n, scelto=k in attuali)
                for k, n in sorted(noti.items(), key=lambda x: x[1].casefold())]
    return render(request, "gruppo.html", u, g=g, simi=voci(simi), altri=voci(altri))

@router.post("/gruppi/{gid}")
def salva_gruppo(gid: int, request: Request, csrf: str = Form(""), nome: str = Form(""),
                 membri: list[str] = Form(default=[]), u=Depends(solo_admin),
                 db=Depends(get_db)):
    controlla_csrf(request, csrf)
    g = _gruppo_o_404(db, gid)
    try:
        g.nome = nome_gruppo_valido(db, nome, escludi_id=g.id)
    except ValueError as ex:
        flash(request, str(ex), "errore")
        return vai(f"/gruppi/{g.id}")
    simi, altri = lavoratori_noti(db)
    noti = altri | simi
    chiavi = {calcolo.chiave_nome(x) for x in membri}       # una sola grafia per lavoratore
    scelti = sorted((noti[k] for k in chiavi if k in noti), key=str.casefold)
    g.membri.clear()
    db.flush()
    g.membri.extend(GruppoMembro(collaboratore=x) for x in scelti)
    db.commit()
    flash(request, f"Gruppo «{g.nome}» salvato ({len(scelti)} lavoratori).")
    return vai("/gruppi")

@router.post("/gruppi/{gid}/elimina")
def elimina_gruppo(gid: int, request: Request, csrf: str = Form(""),
                   u=Depends(solo_admin), db=Depends(get_db)):
    controlla_csrf(request, csrf)
    g = _gruppo_o_404(db, gid)
    nome = g.nome
    db.delete(g)
    db.commit()
    flash(request, f"Gruppo «{nome}» eliminato.")
    return vai("/gruppi")
