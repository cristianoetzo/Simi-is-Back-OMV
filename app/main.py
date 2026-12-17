"""Applicazione web: riepilogo ore, trasferte e importi con utenti e storico.

Qui si costruisce l'app (middleware, gestori di errore, attività di backup); le rotte
sono in app/routes, un modulo per area.
"""
import asyncio
import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import backup_service, config, smtp
from .db import crea_session_factory
from .models import AuditEvento, Utente
from .routes import (accesso, anni, backup, costi, dashboard, gruppi, impostazioni, lavoratori,
                     mesi, report, spese, utenti, zone)
from .security import LimiteTentativi
from .web import BASE, NonAutenticato, get_db, render, vai

# Riesportati per compatibilità (test e script che importano da app.main).
from .servizi import importa_file  # noqa: F401,E402
from .web import templates  # noqa: F401,E402


async def _backup_periodico(app: FastAPI) -> None:
    """Backup automatico del database SQLite, controllato ogni ora."""
    while True:
        try:
            bind = app.state.Session.kw["bind"]
            percorso_db = bind.url.database
            if bind.dialect.name == "sqlite" and percorso_db and percorso_db != ":memory:":
                await asyncio.to_thread(backup_service.backup_if_due,
                                        Path(percorso_db).resolve(), config.data_dir())
        except Exception:
            logging.getLogger(__name__).exception("Backup automatico non riuscito")
        await asyncio.sleep(3600)


# ------------------------------------------------------------------------ app
def create_app(db_url: str | None = None, secret: str | None = None,
               https: bool | None = None, seed_zone: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.backup_task = asyncio.create_task(_backup_periodico(app))
        try:
            yield
        finally:
            app.state.backup_task.cancel()
            try:
                await app.state.backup_task
            except asyncio.CancelledError:
                pass

    app = FastAPI(title="Riepilogo ore e trasferte", docs_url=None, redoc_url=None,
                  openapi_url=None, lifespan=lifespan)
    app.state.Session = crea_session_factory(db_url or config.db_url(), seed_zone)
    smtp.migra_password_salvata(app.state.Session)
    app.state.limite = LimiteTentativi()
    app.state.limite_recupero = LimiteTentativi()
    app.add_middleware(
        SessionMiddleware, secret_key=secret or config.secret_key(),
        session_cookie="riepiloghi_sessione", max_age=12 * 3600, same_site="lax",
        https_only=config.https_only() if https is None else https)
    app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")

    # Ripristino del database: le richieste in corso finiscono, le nuove ricevono 503.
    app.state.attivita = {"in_corso": 0, "ripristino": False, "lock": threading.Lock()}

    @app.middleware("http")
    async def blocco_ripristino(request: Request, call_next):
        stato = request.app.state.attivita
        if request.url.path.startswith("/static/"):
            return await call_next(request)
        with stato["lock"]:
            if stato["ripristino"]:
                return Response("Ripristino del database in corso: riprova tra qualche secondo.",
                                status_code=503, headers={"Retry-After": "10"},
                                media_type="text/plain; charset=utf-8")
            stato["in_corso"] += 1
        try:
            return await call_next(request)
        finally:
            with stato["lock"]:
                stato["in_corso"] -= 1

    @app.get("/healthz", include_in_schema=False)
    def healthz(db=Depends(get_db)):
        """Controllo di salute per Docker: risponde 200 se il database è raggiungibile."""
        db.execute(text("SELECT 1"))
        return {"stato": "ok"}

    @app.middleware("http")
    async def intestazioni_sicurezza(request: Request, call_next):
        risposta = await call_next(request)
        # Registra le operazioni concluse degli utenti autenticati, senza salvare
        # password, token, contenuti dei moduli o indirizzi IP.
        uid = request.scope.get("session", {}).get("uid")
        if (request.method == "POST" and risposta.status_code < 400 and uid
                and request.url.path not in ("/login", "/logout", "/recupera-password")):
            try:
                with request.app.state.Session() as session_audit:
                    attore = session_audit.get(Utente, uid)
                    if attore is not None:
                        session_audit.add(AuditEvento(
                            utente=attore.username,
                            azione="POST",
                            dettagli=request.url.path[:300],
                        ))
                        session_audit.commit()
            except Exception:
                logging.getLogger(__name__).exception("Registrazione storico attività non riuscita")
        risposta.headers["X-Content-Type-Options"] = "nosniff"
        risposta.headers["X-Frame-Options"] = "DENY"
        risposta.headers["Referrer-Policy"] = "same-origin"
        risposta.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'self'; "
            "form-action 'self'; frame-ancestors 'none'")
        risposta.headers["Cache-Control"] = "no-store"
        return risposta

    @app.exception_handler(NonAutenticato)
    async def _non_auth(request: Request, exc: NonAutenticato):
        return vai("/login")

    @app.exception_handler(StarletteHTTPException)
    async def _http_exc(request: Request, exc: StarletteHTTPException):
        utente = None
        uid = request.session.get("uid")
        if uid:
            with request.app.state.Session() as db:
                utente = db.get(Utente, uid)
        return render(request, "errore.html", utente, exc.status_code,
                      codice=exc.status_code, dettaglio=exc.detail)

    for modulo in (accesso, dashboard, mesi, anni, lavoratori, report, costi, spese, zone,
                   gruppi, impostazioni, backup, utenti):
        app.include_router(modulo.router)
    return app


def app_predefinita() -> FastAPI:
    return create_app()
