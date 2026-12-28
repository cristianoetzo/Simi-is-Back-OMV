"""Elementi comuni alle rotte: template, filtri Jinja, dipendenze e risposte."""
from pathlib import Path

from fastapi import Depends, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from . import config, etichette
from .models import Utente
from .security import csrf_valido, impronta_sessione, nuovo_token_csrf
from .version import VERSION


BASE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE / "templates"))

MESI_IT = ["", "Gennaio", "Febbraio", "Marzo", "Aprile", "Maggio", "Giugno", "Luglio",
           "Agosto", "Settembre", "Ottobre", "Novembre", "Dicembre"]


# ------------------------------------------------------------------ filtri Jinja
def euro(x) -> str:
    return f"{float(x):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def hhmm(ore) -> str:
    m = round(float(ore) * 60)
    return f"{m // 60}:{m % 60:02d}"


templates.env.add_extension(etichette.EstensioneEtichette)
templates.env.filters["euro"] = euro
templates.env.filters["hhmm"] = hhmm
templates.env.filters["data_it"] = lambda d: d.strftime("%d/%m/%Y")
templates.env.filters["data_ora"] = lambda d: d.strftime("%d/%m/%Y %H:%M")
templates.env.filters["nome_mese"] = lambda m: MESI_IT[int(m)]


class NonAutenticato(Exception):
    pass


# ------------------------------------------------------------------- dipendenze
def get_db(request: Request):
    db = request.app.state.Session()
    try:
        yield db
    finally:
        db.close()


def utente_corrente(request: Request, db=Depends(get_db)) -> Utente:
    uid = request.session.get("uid")
    u = db.get(Utente, uid) if uid else None
    # L'impronta cambia con la password: un cambio o una reimpostazione chiude
    # le sessioni aperte su altri dispositivi.
    if (u is None or not u.attivo
            or not csrf_valido(request.session.get("pwd"), impronta_sessione(u.password_hash))):
        request.session.clear()
        raise NonAutenticato()
    return u


def avvia_sessione(request: Request, u: Utente) -> None:
    request.session.clear()
    request.session["uid"] = u.id
    request.session["pwd"] = impronta_sessione(u.password_hash)
    request.session["csrf"] = nuovo_token_csrf()


def solo_admin(u: Utente = Depends(utente_corrente)) -> Utente:
    if not u.is_admin:
        raise HTTPException(403, "Operazione riservata agli amministratori.")
    return u


def controlla_csrf(request: Request, token: str | None) -> None:
    if not csrf_valido(request.session.get("csrf"), token):
        raise HTTPException(403, "Token di sicurezza non valido: ricarica la pagina e riprova.")


def flash(request: Request, messaggio: str, tipo: str = "ok") -> None:
    request.session["flash"] = request.session.get("flash", []) + [[tipo, messaggio]]


def render(request: Request, template: str, utente: Utente | None = None, status: int = 200,
           **ctx):
    if request.session.get("uid") and not request.session.get("csrf"):
        request.session["csrf"] = nuovo_token_csrf()
    ctx.update(versione_app=VERSION, utente=utente, csrf=request.session.get("csrf", ""),
               logo_aziendale=config.logo_aziendale() is not None,
               et_corrente=etichette.traduttore_sicuro(request.app.state.Session),
               messaggi=request.session.pop("flash", []))
    return templates.TemplateResponse(request, template, ctx, status_code=status)


def allegato(corpo: bytes, nome: str, tipo: str) -> Response:
    """File da scaricare."""
    return Response(corpo, media_type=tipo,
                    headers={"Content-Disposition": f'attachment; filename="{nome}"'})


def leggi_caricamento(file: UploadFile, limite: int, se_vuoto: str) -> bytes:
    """Contenuto del file caricato; ValueError con il messaggio per l'utente se non va bene."""
    contenuto = file.file.read(limite + 1)
    if not contenuto:
        raise ValueError(se_vuoto)
    if len(contenuto) > limite:
        raise ValueError(f"File troppo grande (massimo {limite // 1024 // 1024} MB).")
    return contenuto


def vai(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)
