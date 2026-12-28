"""Pagina Etichette: gli amministratori cambiano i testi dell'interfaccia."""
from functools import lru_cache
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import delete, select

from .. import etichette as etichette_mod
from ..calcolo import norm_comune
from ..models import Etichetta
from ..web import controlla_csrf, flash, get_db, render, solo_admin, templates, vai

router = APIRouter()

MODIFICATE = "modificate"


@lru_cache(maxsize=1)
def catalogo() -> dict[str, etichette_mod.Voce]:
    return etichette_mod.crea_catalogo(templates.env)


async def _modulo(request: Request):
    return await request.form()


@router.get("/etichette")
def pagina_etichette(request: Request, sezione: str = "", q: str = "", u=Depends(solo_admin),
                     db=Depends(get_db)):
    q = q.strip()[:100]
    modificate = etichette_mod.traduttore(db).modificate
    if sezione == "tutte":
        sezione = ""
    elif sezione != MODIFICATE and sezione not in etichette_mod.SEZIONI:
        sezione = "" if q else next(iter(etichette_mod.SEZIONI))
    cercato = norm_comune(q)
    voci = []
    # In una sezione le voci seguono l'ordine della pagina.
    for v in sorted(catalogo().values(), key=lambda v: v.sezioni.get(sezione, 0)):
        testo = modificate.get(v.originale, v.originale)
        if sezione == MODIFICATE:
            if v.originale not in modificate:
                continue
        elif sezione and sezione not in v.sezioni:
            continue
        if cercato and not any(cercato in norm_comune(t) for t in (v.originale, testo, v.esempio)):
            continue
        voci.append(dict(codice=v.codice, originale=v.originale, testo=testo, esempio=v.esempio,
                         modificata=v.originale in modificate,
                         sezioni=[etichette_mod.SEZIONI[s] for s in v.sezioni]))
    return render(request, "etichette.html", u, voci=voci, sezione=sezione, q=q,
                  sezioni=etichette_mod.SEZIONI, n_modificate=len(modificate),
                  massimo=etichette_mod.MAX_TESTO)


@router.post("/etichette")
def salva_etichette(request: Request, modulo=Depends(_modulo), u=Depends(solo_admin),
                    db=Depends(get_db)):
    """Salva i campi presenti nel modulo; un campo vuoto o uguale all'originale lo ripristina."""
    controlla_csrf(request, modulo.get("csrf"))
    filtri = {k: str(modulo[k])[:100] for k in ("sezione", "q") if modulo.get(k)}
    ritorno = vai("/etichette" + (f"?{urlencode(filtri)}" if filtri else ""))
    salvate = {e.originale: e for e in db.scalars(select(Etichetta))}
    cambiate = 0
    for voce in catalogo().values():
        valore = modulo.get(voce.codice)
        if not isinstance(valore, str):
            continue
        testo = etichette_mod.pulisci(valore)
        if len(testo) > etichette_mod.MAX_TESTO:
            db.rollback()
            flash(request, f"Testo troppo lungo per «{voce.originale[:80]}» "
                           f"(massimo {etichette_mod.MAX_TESTO} caratteri).", "errore")
            return ritorno
        attuale = salvate.get(voce.originale)
        if not testo or testo == voce.originale:
            if attuale:
                db.delete(attuale)
                cambiate += 1
        elif attuale is None:
            db.add(Etichetta(originale=voce.originale, testo=testo))
            cambiate += 1
        elif attuale.testo != testo:
            attuale.testo = testo
            cambiate += 1
    db.commit()
    flash(request, "Nessuna etichetta cambiata." if not cambiate else
          "1 etichetta aggiornata." if cambiate == 1 else f"{cambiate} etichette aggiornate.")
    return ritorno


@router.post("/etichette/ripristina")
def ripristina_etichette(request: Request, csrf: str = Form(""), u=Depends(solo_admin),
                         db=Depends(get_db)):
    controlla_csrf(request, csrf)
    db.execute(delete(Etichetta))
    db.commit()
    flash(request, "Tutte le etichette sono tornate ai testi originali.")
    return vai("/etichette")
