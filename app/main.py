"""Applicazione web: riepilogo ore, trasferte e importi con utenti e storico."""
import asyncio
import io
import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
import hashlib
import secrets
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import delete, func, select, text
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import backup_service, calcolo, config, smtp, costi as costi_mod, zone as zone_mod
from .version import VERSION
from .db import crea_session_factory
from .models import (Base, Comune, CostoDipendente, CostoMese, Gruppo, GruppoMembro, Impostazioni,
                     Mese, Riga, SceltaTrasferta, TokenRecupero, Utente, AuditEvento)
from .email_reset import invia_recupero_password
from .security import (LimiteTentativi, controlla_password_nuova, csrf_valido,
                       hash_da_aggiornare, hash_password, impronta_sessione,
                       nuovo_token_csrf, verifica_finta, verifica_password)

BASE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE / "templates"))

MESI_IT = ["", "Gennaio", "Febbraio", "Marzo", "Aprile", "Maggio", "Giugno", "Luglio",
           "Agosto", "Settembre", "Ottobre", "Novembre", "Dicembre"]


# ------------------------------------------------------------------ filtri Jinja
def _euro(x) -> str:
    return f"{float(x):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _hhmm(ore) -> str:
    m = round(float(ore) * 60)
    return f"{m // 60}:{m % 60:02d}"


templates.env.filters["euro"] = _euro
templates.env.filters["hhmm"] = _hhmm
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
    logo_files = [config.data_dir() / f"logo_aziendale{ext}" for ext in (".png", ".jpg", ".jpeg", ".webp")]
    ctx.update(versione_app=VERSION, utente=utente, csrf=request.session.get("csrf", ""),
               logo_aziendale=any(p.is_file() for p in logo_files),
               messaggi=request.session.pop("flash", []))
    return templates.TemplateResponse(request, template, ctx, status_code=status)


def vai(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _mese_o_404(db, mese_id: int) -> Mese:
    m = db.get(Mese, mese_id)
    if m is None:
        raise HTTPException(404, "Mese non trovato.")
    return m


def _carica_mese(db, m: Mese):
    righe = db.scalars(select(Riga).where(Riga.mese_id == m.id)).all()
    scelte = db.scalars(select(SceltaTrasferta).where(SceltaTrasferta.mese_id == m.id)).all()
    riep, det = calcolo.calcola_mese(m, righe, scelte, zone_mod.mappa_zone(db))
    return riep, det, scelte

def _nomi_simi(db, m: Mese) -> list[str]:
    """Nomi presenti nell'export SIMI, anche se le righe non generano ore calcolate."""
    return db.scalars(select(Riga.collaboratore).where(
        Riga.mese_id == m.id).distinct()).all()


def _gruppi_dict(db) -> dict:
    return {g.nome: {x.collaboratore for x in g.membri}
            for g in db.scalars(select(Gruppo).order_by(Gruppo.nome))}


def _aggregati(db, m: Mese, con_importi: bool):
    righe = db.scalars(select(Riga).where(Riga.mese_id == m.id)).all()
    scelte = db.scalars(select(SceltaTrasferta).where(SceltaTrasferta.mese_id == m.id)).all()
    per_gruppo = calcolo.aggregati_mese(m, righe, _gruppi_dict(db), scelte,
                                        zone_mod.mappa_zone(db))
    if not con_importi:     # gli importi non lasciano il server per chi non è amministratore
        per_gruppo = per_gruppo.drop(columns=calcolo.COL_IMPORTI_AGG, errors="ignore")
    return per_gruppo


def _collaboratori_noti(db) -> list[str]:
    return list(db.scalars(select(Riga.collaboratore).distinct().order_by(Riga.collaboratore)))


def _nome_gruppo_valido(db, nome: str, escludi_id: int | None = None) -> str:
    """Restituisce il nome pulito o solleva ValueError con un messaggio leggibile."""
    nome = " ".join(nome.split())
    if not nome or len(nome) > 100:
        raise ValueError("Il nome del gruppo deve avere da 1 a 100 caratteri.")
    if nome.casefold() == calcolo.SENZA_GRUPPO.casefold():
        raise ValueError(f"«{calcolo.SENZA_GRUPPO}» è un nome riservato.")
    for g in db.scalars(select(Gruppo)):
        if g.id != escludi_id and g.nome.casefold() == nome.casefold():
            raise ValueError("Esiste già un gruppo con questo nome.")
    return nome


def _non_formazione_ricevuta():
    """Condizione SQL: la riga NON è di «Formazione ricevuta»."""
    return func.lower(func.trim(Riga.tipologia_attivita)) != calcolo.FORMAZIONE_RICEVUTA


def _formazione_esclusa(db, mese_id: int) -> tuple[int, float]:
    """(righe, ore) di «Formazione ricevuta» di un mese, escluse dal calcolo."""
    n, ore = db.execute(
        select(func.count(), func.coalesce(func.sum(Riga.ore), 0.0))
        .where(Riga.mese_id == mese_id, ~_non_formazione_ricevuta())).one()
    return int(n), float(ore)



def _tariffe_da_form(sede, g, ca, ss, pred):
    """Valida i parametri; solleva ValueError con un messaggio leggibile."""
    sede = sede.strip()
    if not sede or len(sede) > 100:
        raise ValueError("Indica la città della sede (max 100 caratteri).")
    valori = []
    for nome, v in (("giornaliera", g), ("CA-OR", ca), ("SS-NU", ss)):
        try:
            x = calcolo.numero(v)
        except ValueError:
            raise ValueError(f"Tariffa {nome} non valida.") from None
        if not 0 <= x <= 1_000_000:
            raise ValueError(f"Tariffa {nome} fuori dai limiti consentiti.")
        valori.append(round(x, 2))
    if pred not in calcolo.TARIFFE_TRASF:
        raise ValueError("Tariffa di trasferta predefinita non valida.")
    return sede, *valori, pred


# --------------------------------------------------------------------- importazione
def _salva_mese(db, utente: Utente, nome: str, anno: int, mese_n: int, righe_df,
                esistente: Mese | None) -> Mese:
    """Crea (o sostituisce) un mese con le righe date. Non esegue il commit."""
    nome_file = os.path.basename(nome)[:255]
    if esistente:                       # conserva parametri e scelte, sostituisce le righe
        m = esistente
        db.execute(delete(Riga).where(Riga.mese_id == m.id))
        m.nome_file, m.caricato_da, m.caricato_il = nome_file, utente.username, datetime.now()
    else:
        imp = db.get(Impostazioni, 1)
        m = Mese(anno=anno, mese=mese_n, nome_file=nome_file, caricato_da=utente.username,
                 sede=imp.sede, includi_viaggio=imp.includi_viaggio,
                 tariffa_giornaliera=imp.tariffa_giornaliera,
                 tariffa_ca_or=imp.tariffa_ca_or, tariffa_ss_nu=imp.tariffa_ss_nu,
                 tariffa_predefinita=imp.tariffa_predefinita)
        db.add(m)
        db.flush()

    def _hm(v):
        return str(v)[:5] if v is not None else ""

    record = [dict(mese_id=m.id, collaboratore=r["Collaboratore"][:200],
                   data=r["Data"].date(), citta=r["Città"][:200],
                   dalle=_hm(r["Dalle"]), alle=_hm(r["Alle"]),
                   viaggio=bool(r["Viaggio"]), ore=float(r["Ore"]),
                   tipologia_attivita=str(r["TipoAttivita"])[:100])
              for r in righe_df.to_dict("records")]
    db.execute(Riga.__table__.insert(), record)
    db.flush()
    if esistente:  # elimina le scelte riferite a trasferte che non esistono più
        chiavi = {(r["collaboratore"], r["data"], r["citta"]) for r in record}
        for s in db.scalars(select(SceltaTrasferta).where(SceltaTrasferta.mese_id == m.id)):
            if (s.collaboratore, s.data, s.citta) not in chiavi:
                db.delete(s)
    return m


def importa_file(db, utente: Utente, contenuto: bytes, nome: str,
                 sostituisci: bool, periodo: str) -> dict:
    """Salva un export. Un file con più mesi (anche un anno intero) viene diviso: un mese
    per ciascuno. I mesi già presenti si saltano, salvo `sostituisci`. Tutto o niente.

    Restituisce dict(mesi=[Mese], saltati=[(anno, mese)], righe=int, escluse=int).
    """
    valide, scartate = calcolo.prepara(calcolo.leggi_file(contenuto, nome))
    totale = len(valide)
    periodo = (periodo or "").strip()
    if periodo:
        mt = re.fullmatch(r"(\d{4})-(\d{2})", periodo)
        if not mt or not 1 <= int(mt[2]) <= 12:
            raise calcolo.ErroreFile("Mese di riferimento non valido (usa il formato AAAA-MM).")
        valide = valide[(valide["Data"].dt.year == int(mt[1]))
                        & (valide["Data"].dt.month == int(mt[2]))]
        if valide.empty:
            raise calcolo.ErroreFile("Nel file non ci sono righe del mese indicato.")

    mesi, saltati, n_righe = [], [], 0
    for (anno, mese_n) in sorted(calcolo.periodi(valide)):
        sub = valide[(valide["Data"].dt.year == anno) & (valide["Data"].dt.month == mese_n)]
        esistente = db.scalar(select(Mese).where(Mese.anno == anno, Mese.mese == mese_n))
        if esistente and not sostituisci:
            saltati.append((anno, mese_n))
            continue
        mesi.append(_salva_mese(db, utente, nome, anno, mese_n, sub, esistente))
        n_righe += len(sub)
    db.commit()
    return dict(mesi=mesi, saltati=saltati, righe=n_righe,
                escluse=len(scartate) + (totale - len(valide)))


def _elenco_mesi(coppie: list[tuple[int, int]]) -> str:
    nomi = [f"{MESI_IT[m]} {a}" for a, m in sorted(coppie)]
    if len(nomi) <= 3:
        return ", ".join(nomi)
    return f"{nomi[0]} … {nomi[-1]} ({len(nomi)} mesi)"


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

    # ---------------------------------------------------- storico attività
    @app.get("/storico-attivita")
    def storico_attivita(request: Request, u=Depends(solo_admin), db=Depends(get_db)):
        eventi = db.scalars(
            select(AuditEvento).order_by(AuditEvento.creato_il.desc(), AuditEvento.id.desc())
            .limit(300)
        ).all()
        return render(request, "storico_attivita.html", u, eventi=eventi)

    # ------------------------------------------------------ recupero password
    @app.get("/recupera-password")
    def recupera_password_form(request: Request):
        return render(request, "recupera_password.html")

    @app.post("/recupera-password")
    def richiedi_recupero_password(request: Request, email: str = Form(""), db=Depends(get_db)):
        chiave = request.client.host if request.client else "?"
        limite = request.app.state.limite_recupero
        if not limite.bloccato(chiave):
            indirizzo = email.strip().lower()[:254]
            if "@" in indirizzo and "." in indirizzo.split("@")[-1] and " " not in indirizzo:
                u = db.scalar(select(Utente).where(func.lower(Utente.email) == indirizzo, Utente.attivo.is_(True)))
                if u is not None:
                    db.execute(delete(TokenRecupero).where(TokenRecupero.utente_id == u.id))
                    token = secrets.token_urlsafe(32)
                    record = TokenRecupero(utente_id=u.id, token_hash=hashlib.sha256(token.encode()).hexdigest(), scade_il=datetime.now() + timedelta(minutes=30))
                    db.add(record)
                    db.commit()
                    base_url = os.environ.get("RIEPILOGHI_PUBLIC_URL", "").strip().rstrip("/")
                    try:
                        if not base_url.startswith("https://"):
                            raise RuntimeError("Configurare RIEPILOGHI_PUBLIC_URL con URL HTTPS pubblico.")
                        invia_recupero_password(smtp.configurazione(db), u.email, f"{base_url}/reimposta-password?token={quote(token)}")
                    except Exception:
                        db.delete(record)
                        db.commit()
                        logging.getLogger(__name__).exception("Invio email recupero password non riuscito")
            limite.registra_fallimento(chiave)
        return render(request, "password_inviata.html")

    @app.get("/reimposta-password")
    def reimposta_password_form(request: Request, token: str = "", db=Depends(get_db)):
        digest = hashlib.sha256(token.encode()).hexdigest()
        record = db.scalar(select(TokenRecupero).where(TokenRecupero.token_hash == digest))
        if not token or record is None or record.usato_il is not None or record.scade_il < datetime.now():
            return render(request, "reimposta_password.html", status=400, token="", errore="Link non valido o scaduto. Richiedi un nuovo link.")
        return render(request, "reimposta_password.html", token=token)

    @app.post("/reimposta-password")
    def salva_nuova_password(request: Request, token: str = Form(""), password: str = Form(""), conferma: str = Form(""), db=Depends(get_db)):
        digest = hashlib.sha256(token.encode()).hexdigest()
        record = db.scalar(select(TokenRecupero).where(TokenRecupero.token_hash == digest))
        if not token or record is None or record.usato_il is not None or record.scade_il < datetime.now():
            return render(request, "reimposta_password.html", status=400, token="", errore="Link non valido o scaduto. Richiedi un nuovo link.")
        if password != conferma:
            return render(request, "reimposta_password.html", status=400, token=token, errore="Le password non coincidono.")
        if (err := controlla_password_nuova(password)):
            return render(request, "reimposta_password.html", status=400, token=token, errore=err)
        u = db.get(Utente, record.utente_id)
        if u is None or not u.attivo:
            return render(request, "reimposta_password.html", status=400, token="", errore="Account non disponibile.")
        u.password_hash = hash_password(password)
        record.usato_il = datetime.now()
        db.execute(delete(TokenRecupero).where(TokenRecupero.utente_id == u.id, TokenRecupero.id != record.id))
        db.commit()
        flash(request, "Password aggiornata. Ora puoi accedere.")
        return vai("/login")

    # ------------------------------------------------------------- accesso
    @app.get("/")
    def home():
        return vai("/mesi")

    @app.get("/login")
    def login_form(request: Request):
        if request.session.get("uid"):
            return vai("/mesi")
        return render(request, "login.html")

    @app.post("/login")
    def login(request: Request, username: str = Form(""), password: str = Form(""),
              db=Depends(get_db)):
        username = username.strip()[:64]
        chiave = f"{request.client.host if request.client else '?'}|{username.lower()}"
        lim = request.app.state.limite
        if lim.bloccato(chiave):
            return render(request, "login.html", status=429,
                          errore="Troppi tentativi falliti. Riprova tra qualche minuto.")
        u = db.scalar(select(Utente).where(Utente.username == username))
        if u is not None and u.attivo and verifica_password(password, u.password_hash):
            # Migrazione automatica degli hash legacy SHA-256 a PBKDF2.
            if hash_da_aggiornare(u.password_hash):
                u.password_hash = hash_password(password)
                db.commit()

            lim.azzera(chiave)
            avvia_sessione(request, u)
            return vai("/dashboard")
        if u is None:
            verifica_finta(password)
        lim.registra_fallimento(chiave)
        return render(request, "login.html", status=401,
                      errore="Nome utente o password non corretti.", username=username)

    @app.post("/logout")
    def logout(request: Request, csrf: str = Form("")):
        controlla_csrf(request, csrf)
        request.session.clear()
        return vai("/login")

    # ------------------------------------------------------------- dashboard
    @app.get("/dashboard")
    def dashboard(request: Request, anno: int | None = None,
                  u=Depends(utente_corrente), db=Depends(get_db)):
        """Dashboard: caricamento export per tutti e riepiloghi economici per gli amministratori."""
        if not u.is_admin:
            archivio_operatore = db.scalars(
                select(Mese).order_by(Mese.anno, Mese.mese)).all()
            dati_attivita = {(m.anno, m.mese): m for m in archivio_operatore}
            confronti_attivita = []
            for m in archivio_operatore:
                riep, _, _ = _carica_mese(db, m)
                tot = calcolo.totali(riep)
                periodo_precedente = (m.anno - 1, 12) if m.mese == 1 else (m.anno, m.mese - 1)
                precedente = dati_attivita.get(periodo_precedente)
                if precedente is not None:
                    riep_prec, _, _ = _carica_mese(db, precedente)
                    tot_prec = calcolo.totali(riep_prec)
                    var_ore = float(tot.get("ore", 0) or 0) - float(tot_prec.get("ore", 0) or 0)
                    var_collaboratori = int(tot.get("collaboratori", 0) or 0) - int(tot_prec.get("collaboratori", 0) or 0)
                else:
                    var_ore = var_collaboratori = None
                confronti_attivita.append(dict(
                    nome=f"{MESI_IT[m.mese]} {m.anno}",
                    collaboratori=int(tot.get("collaboratori", 0) or 0),
                    ore=float(tot.get("ore", 0) or 0),
                    var_collaboratori=var_collaboratori, var_ore=var_ore,
                    ha_precedente=precedente is not None))
            return render(request, "dashboard.html", u,
                          confronti_attivita=confronti_attivita)
        mesi_archivio = db.scalars(select(Mese).order_by(Mese.anno, Mese.mese)).all()
        costi_archivio = db.scalars(select(CostoMese).order_by(
            CostoMese.anno, CostoMese.mese)).all()
        anni = sorted({m.anno for m in mesi_archivio} |
                      {c.anno for c in costi_archivio})
        if not anni:
            anni = [date.today().year]
        if anno not in anni:
            anno = anni[-1]

        mesi_anno = [m for m in mesi_archivio if m.anno == anno]
        costi_anno = [c for c in costi_archivio if c.anno == anno]
        dati = {n: dict(importi=0.0, costi=0.0, ha_importi=False, ha_costi=False)
                for n in range(1, 13)}
        dipendenti = {}
        anomalie = []
        costi_per_mese = {c.mese: c for c in costi_anno}
        mesi_per_numero = {m.mese: m for m in mesi_anno}

        for m in mesi_anno:
            riep, _, _ = _carica_mese(db, m)
            tot = calcolo.totali(riep)
            dati[m.mese]["importi"] = float(tot.get("totale", 0.0))
            dati[m.mese]["ha_importi"] = True
            for r in riep.to_dict("records"):
                nome = str(r.get("Collaboratore", "")).strip()
                if not nome:
                    continue
                voce = dipendenti.setdefault(nome, dict(sede=0.0, trasferte=0.0, totale=0.0))
                voce["sede"] += float(r.get("Importo sede", 0.0) or 0.0)
                voce["trasferte"] += float(r.get("Importo trasferta", 0.0) or 0.0)
                voce["totale"] += float(r.get("Importo totale", 0.0) or 0.0)

            cm = costi_per_mese.get(m.mese)
            if cm is None:
                anomalie.append(dict(tipo="PDF costi mancante",
                    periodo=f"{MESI_IT[m.mese]} {m.anno}", dipendente="",
                    dettaglio="È presente il riepilogo, ma non il PDF dei costi.",
                    url=f"/mesi/{m.id}"))
            else:
                confronto_mese = _confronto_costi(riep.to_dict("records"), cm.voci, _nomi_simi(db, m))
                for voce in confronto_mese["righe"]:
                    if voce["stato"] != "OK":
                        anomalie.append(dict(tipo=voce["stato"],
                            periodo=f"{MESI_IT[m.mese]} {m.anno}", dipendente=voce["nome"],
                            dettaglio="Dipendente presente solo in uno dei due archivi.",
                            url=f"/mesi/{m.id}"))
                    elif abs(voce["differenza"]) > 0.01:
                        anomalie.append(dict(tipo="Differenza importi",
                            periodo=f"{MESI_IT[m.mese]} {m.anno}", dipendente=voce["nome"],
                            dettaglio=f"Scostamento: € {_euro(voce['differenza'])}.",
                            url=f"/mesi/{m.id}"))

        dipendenti_non_simi = []
        for cm in costi_anno:
            mese_simi = mesi_per_numero.get(cm.mese)
            if mese_simi is not None:
                riep_simi, _, _ = _carica_mese(db, mese_simi)
                confronto_simi = _confronto_costi(riep_simi.to_dict("records"), cm.voci, _nomi_simi(db, mese_simi))
            else:
                confronto_simi = _confronto_costi([], cm.voci)
            dati[cm.mese]["costi"] = confronto_simi["tot_costo"]
            dati[cm.mese]["ha_costi"] = True
            for voce in confronto_simi["non_simi"]:
                dipendenti_non_simi.append(dict(
                    periodo=f"{MESI_IT[cm.mese]} {cm.anno}",
                    nome=voce["nome"], costo=voce["costo"]))
            if mese_simi is None:
                anomalie.append(dict(tipo="Riepilogo ore mancante",
                    periodo=f"{MESI_IT[cm.mese]} {cm.anno}", dipendente="",
                    dettaglio="È presente il PDF dei costi, ma non il riepilogo mensile.",
                    url=f"/costi/{cm.id}"))

        mesi = []
        grafico = []
        tot_importi = sum(v["importi"] for v in dati.values())
        tot_costi = sum(v["costi"] for v in dati.values())
        max_valore = max([v["importi"] for v in dati.values()] +
                         [v["costi"] for v in dati.values()] + [1.0])
        for n in range(1, 13):
            v = dati[n]
            differenza_mese = v["importi"] - v["costi"]
            if n == 1:
                mese_precedente = next((x for x in mesi_archivio
                    if x.anno == anno - 1 and x.mese == 12), None)
                costo_precedente = next((x for x in costi_archivio
                    if x.anno == anno - 1 and x.mese == 12), None)
                if mese_precedente is not None:
                    riep_precedente, _, _ = _carica_mese(db, mese_precedente)
                    importi_precedenti = float(calcolo.totali(riep_precedente).get("totale", 0.0))
                else:
                    importi_precedenti = None
                if costo_precedente is not None:
                    if mese_precedente is not None:
                        riep_prec, _, _ = _carica_mese(db, mese_precedente)
                        costi_precedenti = _confronto_costi(
                            riep_prec.to_dict("records"), costo_precedente.voci,
                            _nomi_simi(db, mese_precedente))["tot_costo"]
                    else:
                        costi_precedenti = 0.0
                else:
                    costi_precedenti = None
                ha_importi_precedenti = mese_precedente is not None
                ha_costi_precedenti = costo_precedente is not None
            else:
                vp = dati[n - 1]
                importi_precedenti = vp["importi"] if vp["ha_importi"] else None
                costi_precedenti = vp["costi"] if vp["ha_costi"] else None
                ha_importi_precedenti = vp["ha_importi"]
                ha_costi_precedenti = vp["ha_costi"]
            var_importi = (v["importi"] - importi_precedenti
                            if v["ha_importi"] and ha_importi_precedenti else None)
            var_costi = (v["costi"] - costi_precedenti
                         if v["ha_costi"] and ha_costi_precedenti else None)
            perc_importi = (var_importi / importi_precedenti * 100
                            if var_importi is not None and importi_precedenti != 0 else None)
            perc_costi = (var_costi / costi_precedenti * 100
                          if var_costi is not None and costi_precedenti != 0 else None)
            mesi.append(dict(
                nome=MESI_IT[n], importi=v["importi"], costi=v["costi"],
                differenza=differenza_mese, ha_importi=v["ha_importi"],
                ha_costi=v["ha_costi"], var_importi=var_importi,
                perc_importi=perc_importi, var_costi=var_costi,
                perc_costi=perc_costi))
            h_importi = round(v["importi"] / max_valore * 150)
            h_costi = round(v["costi"] / max_valore * 150)
            grafico.append(dict(
                x=34 + (n - 1) * 55, y_importi=180 - h_importi,
                h_importi=h_importi, y_costi=180 - h_costi,
                h_costi=h_costi, sigla=MESI_IT[n][:3]))

        classifica = [
            dict(nome=nome, nome_url=quote(nome, safe=""),
                 sede=round(v["sede"], 2), trasferte=round(v["trasferte"], 2),
                 totale=round(v["totale"], 2))
            for nome, v in sorted(dipendenti.items(),
                                  key=lambda item: item[1]["totale"], reverse=True)[:10]
        ]
        return render(
            request, "dashboard.html", u, anno=anno, anni=anni, mesi=mesi,
            grafico=grafico, classifica=classifica, n_dipendenti=len(dipendenti),
            tot_importi=tot_importi, tot_costi=tot_costi,
            differenza=tot_importi - tot_costi,
            mesi_importi=sum(1 for v in dati.values() if v["ha_importi"]),
            mesi_costi=sum(1 for v in dati.values() if v["ha_costi"]),
            anomalie=anomalie[:100], n_anomalie=len(anomalie),
            dipendenti_non_simi=sorted(dipendenti_non_simi,
                key=lambda x: (x["periodo"], x["nome"].casefold())))

    # ---------------------------------------------------------------- mesi
    @app.get("/mesi")
    def elenco_mesi(request: Request, u=Depends(utente_corrente), db=Depends(get_db)):
        mesi = db.scalars(select(Mese).order_by(Mese.anno.desc(), Mese.mese.desc())).all()
        righe = []
        for m in mesi:
            riep, _, _ = _carica_mese(db, m)
            t = calcolo.totali(riep)
            if not u.is_admin:      # niente importi per gli utenti non amministratori
                t = {k: t[k] for k in ("collaboratori", "ore", "giorni_lavorati", "giorni")}
            righe.append((m, t))
        anni = sorted({m.anno for m, _ in righe}, reverse=True)
        return render(request, "mesi.html", u, mesi=righe, anni=anni)

    @app.get("/import")
    def pagina_import(request: Request, u=Depends(utente_corrente)):
        return render(request, "importa.html", u)

    @app.post("/mesi/carica")
    def carica_mese(request: Request, file: UploadFile = File(...), csrf: str = Form(""),
                    sostituisci: str | None = Form(None), periodo: str = Form(""),
                    u=Depends(utente_corrente), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        if sostituisci and not u.is_admin:
            # La sostituzione cancella righe e scelte trasferta: solo per gli amministratori.
            raise HTTPException(403, "Solo un amministratore può sostituire i mesi già presenti.")
        limite = config.max_upload_bytes()
        contenuto = file.file.read(limite + 1)
        if not contenuto:
            flash(request, "Seleziona un file da caricare.", "errore")
            return vai("/dashboard")
        if len(contenuto) > limite:
            flash(request, f"File troppo grande (massimo {limite // 1024 // 1024} MB).", "errore")
            return vai("/dashboard")
        try:
            ris = importa_file(db, u, contenuto, file.filename or "file",
                               bool(sostituisci), periodo)
        except calcolo.ErroreFile as ex:
            flash(request, str(ex), "errore")
            return vai("/dashboard")
        mesi, saltati = ris["mesi"], ris["saltati"]
        if not mesi:
            flash(request, f"Nessun mese caricato: {_elenco_mesi(saltati)} "
                  f"{'è già presente' if len(saltati) == 1 else 'sono già presenti'}. "
                  + ("Spunta «Sostituisci» per ricaricarli." if u.is_admin else
                     "Per ricaricarli serve un amministratore."), "errore")
            return vai("/dashboard")
        msg = (f"Caricato {_elenco_mesi([(m.anno, m.mese) for m in mesi])}: "
               f"{ris['righe']} righe.")
        if ris["escluse"]:
            msg += f" {ris['escluse']} righe escluse (orario non valido o di altri mesi)."
        if saltati:
            msg += (f" Già presenti e lasciati invariati: {_elenco_mesi(saltati)}"
                    + (" (spunta «Sostituisci» per ricaricarli)." if u.is_admin else
                       " (per ricaricarli serve un amministratore)."))
        flash(request, msg)
        if len(mesi) == 1:
            return vai(f"/mesi/{mesi[0].id}")
        anni = {m.anno for m in mesi}
        return vai(f"/anni/{anni.pop()}" if len(anni) == 1 else "/mesi")

    @app.get("/mesi/{mese_id}")
    def dettaglio_mese(mese_id: int, request: Request, u=Depends(utente_corrente),
                       db=Depends(get_db)):
        m = _mese_o_404(db, mese_id)
        riep, det, scelte = _carica_mese(db, m)
        confronto = None
        if u.is_admin:
            costo_mese = db.scalar(select(CostoMese).where(
                CostoMese.anno == m.anno, CostoMese.mese == m.mese))
            confronto = (_confronto_costi(riep.to_dict("records"), costo_mese.voci, _nomi_simi(db, m))
                         if costo_mese else None)
        tot = calcolo.totali(riep)
        manuali = {(s.collaboratore, s.data, s.citta) for s in scelte}
        senza_zona = int((det["Origine"] == "predefinita").sum())    # solo per l'amministratore
        if not u.is_admin:          # solo ore e giorni: importi e tariffe non lasciano il server
            riep, det = calcolo.senza_importi(riep, det)
            tot = {k: tot[k] for k in ("collaboratori", "ore", "giorni_lavorati", "giorni")}
            manuali = set()
        per_gruppo = _aggregati(db, m, u.is_admin)
        return render(request, "mese.html", u, m=m, riep=riep.to_dict("records"),
                      gruppi=per_gruppo.to_dict("records"),
                      det=det.to_dict("records"), tot=tot,
                      manuali=manuali, tariffe=calcolo.TARIFFE_TRASF if u.is_admin else [],
                      senza_zona=senza_zona if u.is_admin else 0,
                      formazione=_formazione_esclusa(db, m.id), confronto=confronto)

    @app.post("/mesi/{mese_id}/parametri")
    def salva_parametri(mese_id: int, request: Request, csrf: str = Form(""),
                        sede: str = Form(""), tariffa_giornaliera: str = Form(""),
                        tariffa_ca_or: str = Form(""), tariffa_ss_nu: str = Form(""),
                        tariffa_predefinita: str = Form("CA-OR"),
                        includi_viaggio: str | None = Form(None),
                        u=Depends(solo_admin), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        m = _mese_o_404(db, mese_id)
        try:
            (m.sede, m.tariffa_giornaliera, m.tariffa_ca_or, m.tariffa_ss_nu,
             m.tariffa_predefinita) = _tariffe_da_form(
                sede, tariffa_giornaliera, tariffa_ca_or, tariffa_ss_nu, tariffa_predefinita)
        except ValueError as ex:
            flash(request, str(ex), "errore")
            return vai(f"/mesi/{m.id}")
        m.includi_viaggio = bool(includi_viaggio)
        db.commit()
        flash(request, "Parametri aggiornati.")
        return vai(f"/mesi/{m.id}")

    @app.post("/mesi/{mese_id}/trasferta")
    def scegli_tariffa(mese_id: int, request: Request, csrf: str = Form(""),
                       collaboratore: str = Form(""), data: str = Form(""),
                       citta: str = Form(""), tariffa: str = Form(""),
                       u=Depends(solo_admin), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        m = _mese_o_404(db, mese_id)
        try:
            giorno = date.fromisoformat(data)
        except ValueError:
            raise HTTPException(400, "Data non valida.") from None
        if tariffa not in (*calcolo.TARIFFE_TRASF, ""):
            raise HTTPException(400, "Tariffa non valida.")
        esiste = db.scalar(select(Riga.id).where(
            Riga.mese_id == m.id, Riga.collaboratore == collaboratore,
            Riga.data == giorno, Riga.citta == citta).limit(1))
        if esiste is None:
            raise HTTPException(400, "Trasferta non trovata in questo mese.")
        attuale = db.scalar(select(SceltaTrasferta).where(
            SceltaTrasferta.mese_id == m.id, SceltaTrasferta.collaboratore == collaboratore,
            SceltaTrasferta.data == giorno, SceltaTrasferta.citta == citta))
        automatica = (zone_mod.mappa_zone(db).get(calcolo.norm_comune(citta))
                      or m.tariffa_predefinita)
        if tariffa == "" or tariffa == automatica:
            if attuale:
                db.delete(attuale)      # torna alla tariffa automatica (zona o predefinita)
        elif attuale:
            attuale.tariffa = tariffa
        else:
            db.add(SceltaTrasferta(mese_id=m.id, collaboratore=collaboratore, data=giorno,
                                   citta=citta, tariffa=tariffa))
        db.commit()
        return vai(f"/mesi/{m.id}#trasferte")

    @app.post("/mesi/{mese_id}/azzera-scelte")
    def azzera_scelte(mese_id: int, request: Request, csrf: str = Form(""),
                      u=Depends(solo_admin), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        m = _mese_o_404(db, mese_id)
        db.execute(delete(SceltaTrasferta).where(SceltaTrasferta.mese_id == m.id))
        db.commit()
        flash(request, "Scelte manuali azzerate.")
        return vai(f"/mesi/{m.id}#trasferte")

    @app.post("/mesi/{mese_id}/elimina")
    def elimina_mese(mese_id: int, request: Request, csrf: str = Form(""),
                     u=Depends(solo_admin), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        m = _mese_o_404(db, mese_id)
        etichetta = f"{MESI_IT[m.mese]} {m.anno}"
        db.delete(m)
        db.commit()
        flash(request, f"{etichetta} eliminato.")
        return vai("/mesi")

    @app.get("/mesi/{mese_id}/esporta.{formato}")
    def esporta(mese_id: int, formato: str, u=Depends(utente_corrente), db=Depends(get_db)):
        if formato not in ("xlsx", "csv"):
            raise HTTPException(404, "Formato non disponibile.")
        m = _mese_o_404(db, mese_id)
        riep, det, _ = _carica_mese(db, m)
        nome = f"Riepilogo_{m.anno}-{m.mese:02d}.{formato}"
        if formato == "xlsx":
            corpo = calcolo.esporta_xlsx(m, riep, det, con_importi=u.is_admin,
                                         per_gruppo=_aggregati(db, m, u.is_admin))
            tipo = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        else:
            if not u.is_admin:
                riep, _ = calcolo.senza_importi(riep, det)
            corpo, tipo = calcolo.esporta_csv(riep), "text/csv; charset=utf-8"
        return Response(corpo, media_type=tipo,
                        headers={"Content-Disposition": f'attachment; filename="{nome}"'})

    # ------------------------------------------------------------ riepilogo annuale
    def _anno(db, anno: int, con_importi: bool) -> dict:
        mesi = db.scalars(select(Mese).where(Mese.anno == anno).order_by(Mese.mese)).all()
        if not mesi:
            raise HTTPException(404, "Nessun mese caricato per questo anno.")
        gruppi, zone = _gruppi_dict(db), zone_mod.mappa_zone(db)
        riep_m, grp_m, righe_mesi, per_mese = [], [], [], {}
        for m in mesi:
            righe = db.scalars(select(Riga).where(Riga.mese_id == m.id)).all()
            scelte = db.scalars(
                select(SceltaTrasferta).where(SceltaTrasferta.mese_id == m.id)).all()
            riep, _ = calcolo.calcola_mese(m, righe, scelte, zone)
            riep_m.append(riep)
            grp_m.append(calcolo.aggregati_mese(m, righe, gruppi, scelte, zone))
            per_mese[m.mese] = riep
            righe_mesi.append(dict(id=m.id, nome=MESI_IT[m.mese], **calcolo.totali(riep)))
        riep_anno = calcolo.somma_riepiloghi(riep_m)
        grp_anno = calcolo.somma_gruppi(grp_m, gruppi, set(riep_anno["Collaboratore"]))
        matrice = calcolo.matrice_ore(per_mese)
        tot = calcolo.totali(riep_anno)
        if not con_importi:     # gli importi non lasciano il server per chi non è amministratore
            chiavi = ("collaboratori", "ore", "giorni_lavorati", "giorni")
            tot = {k: tot[k] for k in chiavi}
            righe_mesi = [{k: v for k, v in r.items() if k in ("id", "nome") + chiavi}
                          for r in righe_mesi]
            riep_anno = riep_anno.drop(columns=calcolo.COL_IMPORTI_RIEPILOGO, errors="ignore")
            grp_anno = grp_anno.drop(columns=calcolo.COL_IMPORTI_AGG, errors="ignore")
        return dict(righe_mesi=righe_mesi, tot=tot, riep=riep_anno, gruppi=grp_anno,
                    matrice=matrice)

    @app.get("/anni/{anno}")
    def riepilogo_anno(anno: int, request: Request, u=Depends(utente_corrente),
                       db=Depends(get_db)):
        d = _anno(db, anno, u.is_admin)
        confronto = None
        costi_anno = []
        if u.is_admin:
            costi_anno = db.scalars(select(CostoMese).where(
                CostoMese.anno == anno).order_by(CostoMese.mese)).all()
            nomi_simi_anno = []
            for mese_archivio in db.scalars(select(Mese).where(Mese.anno == anno)).all():
                nomi_simi_anno.extend(_nomi_simi(db, mese_archivio))
            confronto = _confronto_costi(
                d["riep"].to_dict("records"), [], nomi_simi_anno)
            costi_ammessi = {}
            dipendenti_non_simi_anno = []
            for cm in costi_anno:
                mese_simi = db.scalar(select(Mese).where(
                    Mese.anno == anno, Mese.mese == cm.mese))
                if mese_simi is not None:
                    riep_mese, _, _ = _carica_mese(db, mese_simi)
                    confronto_mese = _confronto_costi(riep_mese.to_dict("records"), cm.voci, _nomi_simi(db, mese_simi))
                else:
                    confronto_mese = _confronto_costi([], cm.voci)
                for voce in confronto_mese["righe"]:
                    if voce["stato"] == "OK":
                        chiave = calcolo.norm_comune(voce["nome"])
                        costi_ammessi[chiave] = costi_ammessi.get(chiave, 0.0) + voce["costo"]
                for voce in confronto_mese["non_simi"]:
                    dipendenti_non_simi_anno.append(dict(
                        periodo=f"{MESI_IT[cm.mese]} {anno}",
                        nome=voce["nome"], costo=voce["costo"]))
            for voce in confronto["righe"]:
                chiave = calcolo.norm_comune(voce["nome"])
                voce["costo"] = round(costi_ammessi.get(chiave, 0.0), 2)
                voce["differenza"] = round(voce["importo"] - voce["costo"], 2)
                voce["stato"] = "OK" if chiave in costi_ammessi else "Solo importo"
            confronto["tot_costo"] = round(sum(x["costo"] for x in confronto["righe"]), 2)
            confronto["tot_importo"] = round(sum(x["importo"] for x in confronto["righe"]), 2)
            confronto["differenza"] = round(
                confronto["tot_importo"] - confronto["tot_costo"], 2)
            confronto["non_simi"] = sorted(dipendenti_non_simi_anno,
                key=lambda x: (x["periodo"], x["nome"].casefold()))
        return render(request, "anno.html", u, anno=anno, righe_mesi=d["righe_mesi"],
                      tot=d["tot"], riep=d["riep"].to_dict("records"),
                      gruppi=d["gruppi"].to_dict("records"),
                      matrice=d["matrice"].to_dict("records"), mesi_abb=calcolo.MESI_ABB,
                      confronto=confronto, mesi_costi=len(costi_anno),
                      mesi_importi=len(d["righe_mesi"]))

    @app.get("/anni/{anno}/esporta.xlsx")
    def esporta_anno(anno: int, u=Depends(utente_corrente), db=Depends(get_db)):
        d = _anno(db, anno, u.is_admin)
        corpo = calcolo.esporta_xlsx_anno(
            anno, calcolo.tabella_mesi(d["righe_mesi"], u.is_admin), d["matrice"],
            d["riep"], d["gruppi"], u.is_admin)
        return Response(
            corpo, headers={"Content-Disposition": f'attachment; filename="Riepilogo_{anno}.xlsx"'},
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    # ------------------------------------------------------------- lavoratori
    def _riepiloghi_mesi(db) -> list:
        """[(Mese, riepilogo)] di tutti i mesi, dal più vecchio."""
        zone = zone_mod.mappa_zone(db)
        out = []
        for m in db.scalars(select(Mese).order_by(Mese.anno, Mese.mese)):
            righe = db.scalars(select(Riga).where(Riga.mese_id == m.id)).all()
            scelte = db.scalars(
                select(SceltaTrasferta).where(SceltaTrasferta.mese_id == m.id)).all()
            out.append((m, calcolo.calcola_mese(m, righe, scelte, zone)[0]))
        return out

    def _senza_importi_dict(d: dict) -> dict:
        return {k: v for k, v in d.items() if not k.startswith("Importo")}

    @app.get("/lavoratori")
    def elenco_lavoratori(request: Request, q: str = "", anno: str = "",
                          u=Depends(utente_corrente), db=Depends(get_db)):
        lista = _riepiloghi_mesi(db)
        anni = sorted({m.anno for m, _ in lista}, reverse=True)
        sel = int(anno) if anno.isdigit() and int(anno) in anni else None
        parti = [r for m, r in lista if sel is None or m.anno == sel]
        tot = calcolo.somma_riepiloghi(parti)
        mesi_n = {}
        for r in parti:
            for n in r["Collaboratore"]:
                mesi_n[n] = mesi_n.get(n, 0) + 1
        gruppi = _gruppi_dict(db)
        qn = calcolo.norm_comune(q)
        righe = []
        for r in tot.to_dict("records"):
            nome = r["Collaboratore"]
            if qn and qn not in calcolo.norm_comune(nome):
                continue
            r["Mesi"] = mesi_n.get(nome, 0)
            r["Gruppi"] = ", ".join(sorted(g for g, membri in gruppi.items() if nome in membri))
            righe.append(r if u.is_admin else _senza_importi_dict(r))
        return render(request, "lavoratori.html", u, lavoratori=righe, anni=anni, anno=sel,
                      q=q[:100])

    def _scheda(db, nome: str, con_importi: bool) -> dict:
        """Storico individuale; per gli amministratori include anche il confronto con i PDF."""
        per_anno: dict[int, dict[int, dict]] = {}
        tutti_riepiloghi = []
        chiave_nome = calcolo.norm_comune(nome)
        for m, riep in _riepiloghi_mesi(db):
            r = riep[riep["Collaboratore"].map(calcolo.norm_comune) == chiave_nome]
            if not r.empty:
                per_anno.setdefault(m.anno, {})[m.mese] = {
                    "mese": m, "riep": r, "attivita": True, "simi_presente": True,
                    "costo": 0.0, "costo_non_simi": 0.0,
                    "pdf_presente": False, "dipendente_nel_pdf": False}
                tutti_riepiloghi.append(r)

        if con_importi:
            for c in db.scalars(select(CostoMese).order_by(CostoMese.anno, CostoMese.mese)):
                periodo = per_anno.setdefault(c.anno, {}).get(c.mese)
                if periodo is None:
                    mese_simi = db.scalar(select(Mese).where(
                        Mese.anno == c.anno, Mese.mese == c.mese))
                    simi_presente = bool(mese_simi and chiave_nome in {
                        calcolo.norm_comune(x) for x in _nomi_simi(db, mese_simi)})
                    periodo = {"mese": mese_simi, "riep": None, "attivita": False,
                               "simi_presente": simi_presente,
                               "costo": 0.0, "costo_non_simi": 0.0, "pdf_presente": False,
                               "dipendente_nel_pdf": False}
                    per_anno[c.anno][c.mese] = periodo
                periodo["pdf_presente"] = True
                voce = next((v for v in c.voci
                             if calcolo.norm_comune(v.nome) == chiave_nome), None)
                if voce is not None:
                    costo_voce = float(voce.totale_cent) / 100
                    if periodo.get("simi_presente", periodo["attivita"]):
                        periodo["costo"] = costo_voce
                        periodo["dipendente_nel_pdf"] = True
                    else:
                        periodo["costo_non_simi"] = costo_voce

        if not nome or not per_anno:
            raise HTTPException(404, "Lavoratore non trovato.")

        def riepilogo_vuoto():
            return {
                "Collaboratore": nome, "Ore lavorate": 0.0, "Ore in sede": 0.0,
                "Ore trasferta": 0.0, "di cui viaggio": 0.0, "Giorni lavorati": 0,
                "Giorni di trasferta": 0, "Importo sede": 0.0,
                "Importo trasferta": 0.0, "Importo totale": 0.0}

        def totale_attivita(lista):
            if not lista:
                return riepilogo_vuoto()
            risultato = calcolo.somma_riepiloghi(lista)
            return (risultato.to_dict("records")[0] if not risultato.empty
                    else riepilogo_vuoto())

        pulisci = (lambda d: d) if con_importi else _senza_importi_dict
        anni = []
        tutti_periodi = []
        for anno in sorted(per_anno, reverse=True):
            periodi = per_anno[anno]
            righe = []
            riepiloghi_anno = []
            costo_anno = 0.0
            mesi_costi = 0
            mesi_importi = 0
            mesi_confrontati = 0
            costo_non_simi_anno = 0.0
            for numero in sorted(periodi):
                p = periodi[numero]
                m, riep = p["mese"], p["riep"]
                attivita = p["attivita"]
                if attivita:
                    riepiloghi_anno.append(riep)
                    mesi_importi += 1
                    record = riep.to_dict("records")[0]
                else:
                    record = riepilogo_vuoto()
                record = dict(record)
                record["id"] = m.id if m else None
                record["nome"] = MESI_IT[numero]
                if con_importi:
                    costo = round(p["costo"], 2)
                    costo_non_simi_anno += round(p.get("costo_non_simi", 0.0), 2)
                    costo_anno += costo
                    if p["pdf_presente"]:
                        mesi_costi += 1
                    simi_presente = p.get("simi_presente", attivita)
                    if simi_presente and p["dipendente_nel_pdf"]:
                        mesi_confrontati += 1
                    if not p["pdf_presente"]:
                        stato = "PDF non caricato"
                    elif simi_presente and p["dipendente_nel_pdf"]:
                        stato = "OK"
                    elif simi_presente:
                        stato = "Solo importo"
                    elif p.get("costo_non_simi", 0) > 0:
                        stato = "Non SIMI · escluso"
                    else:
                        stato = "Assente da SIMI"
                    record.update(costo_pdf=costo,
                                  costo_non_simi=round(p.get("costo_non_simi", 0.0), 2),
                                  differenza=round(float(record.get("Importo totale", 0) or 0) - costo, 2),
                                  stato_confronto=stato)
                righe.append(pulisci(record))
                tutti_periodi.append(p)

            tot = totale_attivita(riepiloghi_anno)
            if con_importi:
                importo_anno = float(tot.get("Importo totale", 0) or 0)
                tot.update(costo_pdf=round(costo_anno, 2),
                           costo_non_simi=round(costo_non_simi_anno, 2),
                           differenza=round(importo_anno - costo_anno, 2))
            anni.append(dict(anno=anno, righe=righe, tot=pulisci(tot),
                             mesi_costi=mesi_costi, mesi_importi=mesi_importi,
                             mesi_confrontati=mesi_confrontati))

        complessivo = totale_attivita(tutti_riepiloghi)
        if con_importi:
            costo_totale = round(sum(p["costo"] for p in tutti_periodi), 2)
            importo_totale = float(complessivo.get("Importo totale", 0) or 0)
            complessivo.update(costo_pdf=costo_totale,
                               costo_non_simi=round(sum(
                                   float(p.get("costo_non_simi", 0.0) or 0.0)
                                   for p in tutti_periodi), 2),
                               differenza=round(importo_totale - costo_totale, 2))
        complessivo = pulisci(complessivo)
        gruppi = sorted(g for g, membri in _gruppi_dict(db).items() if nome in membri)
        return dict(anni=anni, complessivo=complessivo, gruppi=gruppi,
                    n_mesi=sum(1 for p in tutti_periodi if p["attivita"]))

    @app.get("/lavoratore")
    def scheda_lavoratore(request: Request, nome: str = "", u=Depends(utente_corrente),
                          db=Depends(get_db)):
        nome = nome.strip()[:200]
        return render(request, "lavoratore.html", u, nome=nome, **_scheda(db, nome, u.is_admin))

    @app.get("/lavoratore/esporta.xlsx")
    def esporta_lavoratore(nome: str = "", u=Depends(utente_corrente), db=Depends(get_db)):
        nome = nome.strip()[:200]
        d = _scheda(db, nome, u.is_admin)
        corpo = calcolo.esporta_xlsx_lavoratore(nome, d["anni"], d["complessivo"], u.is_admin)
        sicuro = re.sub(r"[^A-Za-z0-9]+", "_", calcolo.norm_comune(nome)).strip("_") or "lavoratore"
        return Response(
            corpo, headers={"Content-Disposition": f'attachment; filename="Riepilogo_{sicuro}.xlsx"'},
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    def _confronto_costi(riep, voci, nomi_simi=None):
        """Confronta i costi PDF con la lista SIMI; gli assenti SIMI sono separati ed esclusi dai totali."""
        calcolati = {}
        for r in riep:
            nome = str(r.get("Collaboratore", "")).strip()
            chiave = calcolo.norm_comune(nome)
            if chiave:
                voce = calcolati.setdefault(chiave, {"nome": nome, "importo": 0.0})
                voce["importo"] += float(r.get("Importo totale", 0) or 0)
        for nome_simi in (nomi_simi or []):
            nome = str(nome_simi).strip()
            chiave = calcolo.norm_comune(nome)
            if chiave:
                calcolati.setdefault(chiave, {"nome": nome, "importo": 0.0})
        costi = {}
        for v in voci:
            nome = str(v.nome).strip()
            chiave = calcolo.norm_comune(nome)
            if chiave:
                voce = costi.setdefault(chiave, {"nome": nome, "costo": 0.0})
                voce["costo"] += float(v.totale_cent) / 100
        righe = []
        for chiave, a in calcolati.items():
            c = costi.get(chiave)
            importo = round(a["importo"], 2)
            costo = round(c["costo"], 2) if c else 0.0
            righe.append(dict(nome=a["nome"], importo=importo, costo=costo,
                              differenza=round(importo - costo, 2),
                              stato="OK" if c else "Solo importo"))
        non_simi = [
            dict(nome=c["nome"], costo=round(c["costo"], 2))
            for chiave, c in costi.items() if chiave not in calcolati
        ]
        righe.sort(key=lambda x: x["nome"].casefold())
        non_simi.sort(key=lambda x: x["nome"].casefold())
        tot_importo = round(sum(x["importo"] for x in righe), 2)
        tot_costo = round(sum(x["costo"] for x in righe), 2)
        return dict(righe=righe, non_simi=non_simi,
                    tot_importo=tot_importo, tot_costo=tot_costo,
                    differenza=round(tot_importo - tot_costo, 2),
                    n_solo_importo=sum(x["stato"] == "Solo importo" for x in righe),
                    n_solo_costo=len(non_simi))

    def _dati_report(db, anno: int, mese: int | None = None) -> dict:
        mesi_db = db.scalars(select(Mese).where(Mese.anno == anno).order_by(Mese.mese)).all()
        costi_db = db.scalars(select(CostoMese).where(CostoMese.anno == anno)
                              .order_by(CostoMese.mese)).all()
        if mese is not None:
            mesi_db = [m for m in mesi_db if m.mese == mese]
            costi_db = [c for c in costi_db if c.mese == mese]
        mm, cc = {m.mese: m for m in mesi_db}, {c.mese: c for c in costi_db}
        dip, mensili, anomalie = {}, [], []
        dipendenti_non_simi = []

        def anomalia(tipo, periodo, nome="", dettaglio="", url=""):
            anomalie.append(dict(tipo=tipo, periodo=periodo, dipendente=nome,
                                 dettaglio=dettaglio, url=url))

        for n in sorted(set(mm) | set(cc)):
            m, cm = mm.get(n), cc.get(n)
            periodo = f"{MESI_IT[n]} {anno}"
            records, imp, costo = [], 0.0, 0.0
            if m:
                df = _carica_mese(db, m)[0]
                records = df.to_dict("records")
                imp = float(calcolo.totali(df).get("totale", 0) or 0)
                for r in records:
                    nome = str(r.get("Collaboratore", "")).strip()
                    key = calcolo.norm_comune(nome)
                    if key:
                        v = dip.setdefault(key, dict(nome=nome, sede=0.0, trasferte=0.0,
                            importo=0.0, costo=0.0, ha_importo=False, ha_costo=False))
                        v["sede"] += float(r.get("Importo sede", 0) or 0)
                        v["trasferte"] += float(r.get("Importo trasferta", 0) or 0)
                        v["importo"] += float(r.get("Importo totale", 0) or 0)
                        v["ha_importo"] = True
            if cm:
                confronto_periodo = _confronto_costi(records if m else [], cm.voci, _nomi_simi(db, m) if m else [])
                costo = confronto_periodo["tot_costo"]
                for voce in confronto_periodo["non_simi"]:
                    dipendenti_non_simi.append(dict(
                        periodo=periodo, nome=voce["nome"], costo=voce["costo"]))
                for r_confronto in confronto_periodo["righe"]:
                    if r_confronto["stato"] != "OK":
                        continue
                    key = calcolo.norm_comune(r_confronto["nome"])
                    if key:
                        v = dip.setdefault(key, dict(nome=r_confronto["nome"], sede=0.0,
                            trasferte=0.0, importo=0.0, costo=0.0,
                            ha_importo=False, ha_costo=False))
                        v["costo"] += r_confronto["costo"]
                        v["ha_costo"] = True
            mensili.append(dict(nome=MESI_IT[n], importi=round(imp, 2),
                costi=round(costo, 2), differenza=round(imp-costo, 2),
                copertura="Completa" if m and cm else "Solo importi" if m else "Solo costi non SIMI"))
            if m and not cm:
                anomalia("PDF costi mancante", periodo, dettaglio="Manca il PDF dei costi.",
                         url=f"/mesi/{m.id}")
            elif cm and not m:
                anomalia("Riepilogo ore mancante", periodo, dettaglio="Manca il riepilogo ore.",
                         url=f"/costi/{cm.id}")
            elif m and cm:
                for r in _confronto_costi(records, cm.voci, _nomi_simi(db, m))["righe"]:
                    if r["stato"] != "OK":
                        anomalia(r["stato"], periodo, r["nome"],
                            "Dipendente presente solo in uno dei due archivi.", f"/mesi/{m.id}")
                    elif abs(r["differenza"]) > 0.01:
                        anomalia("Differenza importi", periodo, r["nome"],
                            f"Scostamento: € {_euro(r['differenza'])}.", f"/mesi/{m.id}")

        dipendenti = []
        for v in dip.values():
            imp, cos = round(v["importo"], 2), round(v["costo"], 2)
            dipendenti.append(dict(nome=v["nome"], sede=round(v["sede"], 2),
                trasferte=round(v["trasferte"], 2), importo=imp, costo=cos,
                differenza=round(imp-cos, 2),
                stato="OK" if v["ha_importo"] and v["ha_costo"] else
                      "Solo importo" if v["ha_importo"] else "SIMI senza importi" if v["ha_costo"] else "Solo costo"))
        dipendenti.sort(key=lambda x: x["nome"].casefold())
        dipendenti_non_simi.sort(key=lambda x: (x["periodo"], x["nome"].casefold()))
        ti, tc = round(sum(x["importi"] for x in mensili), 2), round(sum(x["costi"] for x in mensili), 2)
        return dict(anno=anno, mese=mese, mensili=mensili, dipendenti=dipendenti,
            dipendenti_non_simi=dipendenti_non_simi,
            anomalie=anomalie, tot_importi=ti, tot_costi=tc, differenza=round(ti-tc, 2),
            titolo=f"{MESI_IT[mese]} {anno}" if mese else f"Anno {anno}")

    def _excel_report(dati):
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
        wb = Workbook()
        ws = wb.active
        ws.title = "Sintesi"
        ws.append(["Report Simi-is-Back", dati["titolo"]])
        ws.append(["Importi calcolati (€)", dati["tot_importi"]])
        ws.append(["Costi SIMI conteggiati (€)", dati["tot_costi"]])
        ws.append(["Differenza (€)", dati["differenza"]])
        ws.append([])
        ws.append(["Mese", "Importi calcolati (€)", "Costi (€)", "Differenza (€)", "Copertura"])
        for r in dati["mensili"]:
            ws.append([r["nome"], r["importi"], r["costi"], r["differenza"], r["copertura"]])
        ws.freeze_panes = "A7"
        dip = wb.create_sheet("Dipendenti")
        dip.append(["Dipendente", "Sede (€)", "Trasferte (€)", "Importo calcolato (€)",
                    "Costo (€)", "Differenza (€)", "Stato"])
        for r in dati["dipendenti"]:
            dip.append([r["nome"], r["sede"], r["trasferte"], r["importo"],
                        r["costo"], r["differenza"], r["stato"]])
        non_simi = wb.create_sheet("Dipendenti non SIMI")
        non_simi.append(["Periodo", "Dipendente", "Costo escluso (€)"])
        for r in dati["dipendenti_non_simi"]:
            non_simi.append([r["periodo"], r["nome"], r["costo"]])
        an = wb.create_sheet("Anomalie")
        an.append(["Tipo", "Periodo", "Dipendente", "Dettaglio"])
        for r in dati["anomalie"]:
            an.append([r["tipo"], r["periodo"], r["dipendente"], r["dettaglio"]])
        for sh in wb.worksheets:
            # Nomi e testi vengono dai file importati: niente formule eseguibili in Excel.
            for row in sh.iter_rows():
                for c in row:
                    if isinstance(c.value, str):
                        c.value = calcolo._sicuro(c.value)
            sh.auto_filter.ref = sh.dimensions if sh.max_row > 1 else "A1"
            for c in sh[1]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor="16324F")
            for col in sh.columns:
                letter = get_column_letter(col[0].column)
                sh.column_dimensions[letter].width = min(42, max(12,
                    max(len(str(c.value or "")) for c in col) + 2))
            for row in sh.iter_rows(min_row=2):
                for c in row:
                    if isinstance(c.value, (int, float)) and c.column > 1:
                        c.number_format = '#,##0.00'
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()

    def _pdf_report(dati):
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image as RLImage
        out = io.BytesIO()
        doc = SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=10*mm,
            rightMargin=10*mm, topMargin=10*mm, bottomMargin=10*mm)
        styles, story = getSampleStyleSheet(), []
        logo = next((config.data_dir() / f"logo_aziendale{e}" for e in
            (".png", ".jpg", ".jpeg", ".webp")
            if (config.data_dir() / f"logo_aziendale{e}").is_file()), None)
        if logo:
            try:
                story.append(RLImage(str(logo), width=38*mm, height=15*mm, kind="proportional"))
            except Exception:
                pass
        story += [Paragraph(f"<b>Report Nt Sardegna · {dati['titolo']}</b>", styles["Title"]),
            Spacer(1, 4*mm),
            Paragraph(f"Importi calcolati: <b>€ {_euro(dati['tot_importi'])}</b> · "
                f"Costi: <b>€ {_euro(dati['tot_costi'])}</b> · "
                f"Differenza: <b>€ {_euro(dati['differenza'])}</b>", styles["BodyText"]),
            Spacer(1, 5*mm), Paragraph("<b>Riepilogo mensile</b>", styles["Heading2"])]

        def tabella(rows, widths):
            t = Table(rows, repeatRows=1, colWidths=widths)
            t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#16324f")),
                ("TEXTCOLOR",(0,0),(-1,0),colors.white),
                ("GRID",(0,0),(-1,-1),.3,colors.HexColor("#d9dfe6")),
                ("FONTSIZE",(0,0),(-1,-1),7),("PADDING",(0,0),(-1,-1),4)]))
            return t

        rows = [["Mese","Importi (€)","Costi (€)","Differenza (€)","Copertura"]]
        rows += [[r["nome"],_euro(r["importi"]),_euro(r["costi"]),_euro(r["differenza"]),r["copertura"]]
                 for r in dati["mensili"]]
        if len(rows) > 1:
            story += [tabella(rows,[48*mm,42*mm,42*mm,42*mm,55*mm]),Spacer(1,5*mm)]
        story.append(Paragraph("<b>Dettaglio dipendenti</b>",styles["Heading2"]))
        rows = [["Dipendente","Sede (€)","Trasferte (€)","Calcolato (€)","Costo (€)","Differenza (€)","Stato"]]
        rows += [[r["nome"],_euro(r["sede"]),_euro(r["trasferte"]),_euro(r["importo"]),
                  _euro(r["costo"]),_euro(r["differenza"]),r["stato"]] for r in dati["dipendenti"]]
        if len(rows) > 1:
            story += [tabella(rows,[54*mm,30*mm,30*mm,32*mm,30*mm,30*mm,35*mm]),Spacer(1,5*mm)]
        story.append(Paragraph("<b>Dipendenti non SIMI · costi esclusi dal totale</b>",styles["Heading2"]))
        rows = [["Periodo", "Dipendente", "Costo escluso (€)"]]
        rows += [[r["periodo"], r["nome"], _euro(r["costo"])]
                 for r in dati["dipendenti_non_simi"]]
        if len(rows) > 1:
            story += [tabella(rows,[45*mm,95*mm,45*mm]),Spacer(1,5*mm)]
        else:
            story.append(Paragraph("Nessun dipendente non SIMI.",styles["BodyText"]))
        story.append(Paragraph("<b>Anomalie rilevate</b>",styles["Heading2"]))
        rows = [["Tipo","Periodo","Dipendente","Dettaglio"]]
        rows += [[r["tipo"],r["periodo"],r["dipendente"],r["dettaglio"]] for r in dati["anomalie"]]
        if len(rows) > 1:
            story.append(tabella(rows,[42*mm,35*mm,48*mm,116*mm]))
        else:
            story.append(Paragraph("Nessuna anomalia rilevata.",styles["BodyText"]))
        doc.build(story)
        return out.getvalue()

    @app.get("/report")
    def pagina_report(request: Request, anno: int | None = None, mese: int | None = None,
                      u=Depends(solo_admin), db=Depends(get_db)):
        anni = sorted({m.anno for m in db.scalars(select(Mese)).all()} |
                      {c.anno for c in db.scalars(select(CostoMese)).all()})
        if not anni:
            anni = [date.today().year]
        if anno not in anni:
            anno = anni[-1]
        if mese == 0:
            mese = None
        if mese is not None and not 1 <= mese <= 12:
            raise HTTPException(400, "Mese non valido.")
        dati = _dati_report(db, anno, mese)
        return render(request, "report.html", u, dati=dati, anni=anni, mesi_it=MESI_IT)

    @app.get("/report/esporta.xlsx")
    def esporta_report_excel(anno: int, mese: int | None = None,
                             u=Depends(solo_admin), db=Depends(get_db)):
        if mese is not None and not 1 <= mese <= 12:
            raise HTTPException(400, "Mese non valido.")
        dati = _dati_report(db, anno, mese)
        nome = f"Report_Simi_{anno}" + (f"_{mese:02d}" if mese else "") + ".xlsx"
        return Response(_excel_report(dati),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{nome}"'})

    @app.get("/report/esporta.pdf")
    def esporta_report_pdf(anno: int, mese: int | None = None,
                           u=Depends(solo_admin), db=Depends(get_db)):
        if mese is not None and not 1 <= mese <= 12:
            raise HTTPException(400, "Mese non valido.")
        dati = _dati_report(db, anno, mese)
        nome = f"Report_Simi_{anno}" + (f"_{mese:02d}" if mese else "") + ".pdf"
        return Response(_pdf_report(dati), media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{nome}"'})

    # ------------------------------------------------- costo dipendenti (PDF)
    # Dati sensibili (costo del lavoro per dipendente): tutto riservato agli amministratori.
    def _costo_o_404(db, cid: int) -> CostoMese:
        c = db.get(CostoMese, cid)
        if c is None:
            raise HTTPException(404, "Mese dei costi non trovato.")
        return c

    @app.get("/costi")
    def elenco_costi(request: Request, u=Depends(solo_admin), db=Depends(get_db)):
        righe = []
        for c in db.scalars(select(CostoMese).order_by(CostoMese.anno.desc(), CostoMese.mese.desc())):
            totale_pdf = sum(v.totale_cent for v in c.voci) / 100
            mese_simi = db.scalar(select(Mese).where(
                Mese.anno == c.anno, Mese.mese == c.mese))
            if mese_simi is not None:
                riep_simi, _, _ = _carica_mese(db, mese_simi)
                confronto_simi = _confronto_costi(riep_simi.to_dict("records"), c.voci, _nomi_simi(db, mese_simi))
                totale_simi = confronto_simi["tot_costo"]
            else:
                totale_simi = 0.0
            totale_non_simi = round(totale_pdf - totale_simi, 2)
            righe.append(dict(c=c, n=len(c.voci), totale=totale_pdf,
                              totale_simi=totale_simi, totale_non_simi=totale_non_simi))
        return render(request, "costi.html", u, mesi=righe)

    @app.post("/costi/carica")
    def carica_costi(request: Request, file: UploadFile = File(...), csrf: str = Form(""),
                     sostituisci: str | None = Form(None), u=Depends(solo_admin),
                     db=Depends(get_db)):
        controlla_csrf(request, csrf)
        limite = config.max_pdf_bytes()
        contenuto = file.file.read(limite + 1)
        if not contenuto:
            flash(request, "Seleziona un PDF da caricare.", "errore")
            return vai("/costi")
        if len(contenuto) > limite:
            flash(request, f"File troppo grande (massimo {limite // 1024 // 1024} MB).", "errore")
            return vai("/costi")
        try:
            est = costi_mod.leggi_pdf(contenuto)
        except costi_mod.ErroreCosti as ex:
            flash(request, str(ex), "errore")
            return vai("/costi")
        etichetta = f"{MESI_IT[est['mese']]} {est['anno']}"
        esistente = db.scalar(select(CostoMese).where(CostoMese.anno == est["anno"],
                                                       CostoMese.mese == est["mese"]))
        if esistente and not sostituisci:
            flash(request, f"{etichetta} è già presente: spunta «Sostituisci» per ricaricarlo.",
                  "errore")
            return vai("/costi")
        if esistente:
            db.delete(esistente)
            db.flush()
        nuovo = CostoMese(anno=est["anno"], mese=est["mese"], ditta=est["ditta_nome"][:200],
                          nome_file=os.path.basename(file.filename or "file.pdf")[:255],
                          caricato_da=u.username)
        nuovo.voci = [CostoDipendente(codice=v["codice"], nome=v["nome"][:200],
                                      totale_cent=v["totale_cent"]) for v in est["voci"]]
        db.add(nuovo)
        db.commit()
        flash(request, f"Caricato {etichetta} ({est['ditta_nome']}): {len(est['voci'])} dipendenti, "
                       f"totale € {_euro(sum(v['totale_cent'] for v in est['voci']) / 100)}.")
        return vai(f"/costi/{nuovo.id}")

    @app.get("/costi/{cid}")
    def dettaglio_costi(cid: int, request: Request, u=Depends(solo_admin), db=Depends(get_db)):
        c = _costo_o_404(db, cid)
        m = db.scalar(select(Mese).where(Mese.anno == c.anno, Mese.mese == c.mese))
        riep = _carica_mese(db, m)[0] if m else []
        confronto = _confronto_costi(riep.to_dict("records") if hasattr(riep, "to_dict") else [],
                                     c.voci, _nomi_simi(db, m) if m else [])
        chiavi_non_simi = {calcolo.norm_comune(x["nome"]) for x in confronto["non_simi"]}
        voci_non_simi = [v for v in c.voci if calcolo.norm_comune(v.nome) in chiavi_non_simi]
        voci_simi = [v for v in c.voci if calcolo.norm_comune(v.nome) not in chiavi_non_simi]
        totale_simi = sum(v.totale_cent for v in voci_simi) / 100
        totale_non_simi = sum(v.totale_cent for v in voci_non_simi) / 100
        return render(request, "costo.html", u, c=c, voci=voci_simi,
                      voci_non_simi=voci_non_simi, totale=totale_simi,
                      totale_non_simi=totale_non_simi, confronto=confronto)

    @app.get("/costi/{cid}/esporta.{formato}")
    def esporta_costi(cid: int, formato: str, u=Depends(solo_admin), db=Depends(get_db)):
        if formato not in ("xlsx", "csv"):
            raise HTTPException(404, "Formato non disponibile.")
        c = _costo_o_404(db, cid)
        import pandas as pd
        df = pd.DataFrame([(v.codice, v.nome, v.totale_cent / 100) for v in c.voci],
                          columns=["Matricola", "Dipendente", "G TOTALI GENERALI"])
        df = calcolo._pulisci_testi(df)
        nome = f"Costo_dipendenti_{c.anno}-{c.mese:02d}.{formato}"
        if formato == "csv":
            corpo = df.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")
            tipo = "text/csv; charset=utf-8"
        else:
            df.loc[len(df)] = ["", "Totale", round(df["G TOTALI GENERALI"].sum(), 2)]
            buf = io.BytesIO()
            with pd.ExcelWriter(buf, engine="openpyxl") as w:
                df.to_excel(w, sheet_name="Costo dipendenti", index=False)
                ws = w.book["Costo dipendenti"]
                for col in ws.columns:
                    ws.column_dimensions[col[0].column_letter].width = (
                        max(len(str(x.value or "")) for x in col) + 3)
                for cella in list(ws["C"])[1:]:
                    cella.number_format = "#,##0.00"
            corpo = buf.getvalue()
            tipo = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return Response(corpo, media_type=tipo,
                        headers={"Content-Disposition": f'attachment; filename="{nome}"'})

    @app.post("/costi/{cid}/elimina")
    def elimina_costi(cid: int, request: Request, csrf: str = Form(""),
                      u=Depends(solo_admin), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        c = _costo_o_404(db, cid)
        etichetta = f"{MESI_IT[c.mese]} {c.anno}"
        db.delete(c)
        db.commit()
        flash(request, f"Costi di {etichetta} eliminati.")
        return vai("/costi")

    # ----------------------------------------------------------------- zone
    def _non_riconosciute(db, zone: dict) -> list[dict]:
        """Città fuori sede nei mesi caricati che non hanno una zona."""
        conta: dict[str, dict] = {}
        for citta, coll, giorno, sede in db.execute(
                select(Riga.citta, Riga.collaboratore, Riga.data, Mese.sede)
                .join(Mese, Mese.id == Riga.mese_id)
                .where(_non_formazione_ricevuta()).distinct()):
            chiave = calcolo.norm_comune(citta)
            if (citta.strip().casefold() == sede.strip().casefold()
                    or not chiave or chiave in zone):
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

    @app.get("/zone")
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

    @app.post("/zone/importa")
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

    @app.post("/zone/nuovo")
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

    @app.post("/zone/{cid}/tariffa")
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

    @app.post("/zone/{cid}/elimina")
    def zone_elimina(cid: int, request: Request, csrf: str = Form(""),
                     u=Depends(solo_admin), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        c = _comune_o_404(db, cid)
        nome = c.nome
        db.delete(c)
        db.commit()
        flash(request, f"«{nome}» rimosso dall'elenco: le sue trasferte useranno la tariffa "
                       "predefinita del mese.")
        return vai("/zone")

    @app.get("/zone/esporta.csv")
    def zone_esporta(u=Depends(solo_admin), db=Depends(get_db)):
        import pandas as pd
        righe = db.scalars(select(Comune).order_by(Comune.nome)).all()
        df = pd.DataFrame([(c.nome, c.provincia, c.tariffa) for c in righe],
                          columns=["comune", "provincia", "riferimento"])
        corpo = calcolo._pulisci_testi(df).to_csv(index=False, sep=";").encode("utf-8-sig")
        return Response(corpo, media_type="text/csv; charset=utf-8", headers={
            "Content-Disposition": 'attachment; filename="comuni_zone.csv"'})

    # --------------------------------------------------------------- gruppi
    @app.get("/gruppi")
    def elenco_gruppi(request: Request, u=Depends(utente_corrente), db=Depends(get_db)):
        gruppi = db.scalars(select(Gruppo).order_by(Gruppo.nome)).all()
        return render(request, "gruppi.html", u, gruppi=gruppi)

    @app.post("/gruppi/nuovo")
    def nuovo_gruppo(request: Request, csrf: str = Form(""), nome: str = Form(""),
                     u=Depends(solo_admin), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        try:
            g = Gruppo(nome=_nome_gruppo_valido(db, nome))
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

    @app.get("/gruppi/{gid}")
    def modifica_gruppo(gid: int, request: Request, u=Depends(solo_admin), db=Depends(get_db)):
        g = _gruppo_o_404(db, gid)
        attuali = {x.collaboratore for x in g.membri}
        noti = sorted(set(_collaboratori_noti(db)) | attuali, key=str.casefold)
        return render(request, "gruppo.html", u, g=g, noti=noti, attuali=attuali)

    @app.post("/gruppi/{gid}")
    def salva_gruppo(gid: int, request: Request, csrf: str = Form(""), nome: str = Form(""),
                     membri: list[str] = Form(default=[]), u=Depends(solo_admin),
                     db=Depends(get_db)):
        controlla_csrf(request, csrf)
        g = _gruppo_o_404(db, gid)
        try:
            g.nome = _nome_gruppo_valido(db, nome, escludi_id=g.id)
        except ValueError as ex:
            flash(request, str(ex), "errore")
            return vai(f"/gruppi/{g.id}")
        ammessi = set(_collaboratori_noti(db)) | {x.collaboratore for x in g.membri}
        scelti = sorted({x for x in membri if x in ammessi})
        g.membri.clear()
        db.flush()
        g.membri.extend(GruppoMembro(collaboratore=x) for x in scelti)
        db.commit()
        flash(request, f"Gruppo «{g.nome}» salvato ({len(scelti)} lavoratori).")
        return vai("/gruppi")

    @app.post("/gruppi/{gid}/elimina")
    def elimina_gruppo(gid: int, request: Request, csrf: str = Form(""),
                       u=Depends(solo_admin), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        g = _gruppo_o_404(db, gid)
        nome = g.nome
        db.delete(g)
        db.commit()
        flash(request, f"Gruppo «{nome}» eliminato.")
        return vai("/gruppi")

    # --------------------------------------------------------- logo aziendale
    @app.get("/logo-aziendale")
    def logo_aziendale():
        for ext, media in ((".png", "image/png"), (".jpg", "image/jpeg"),
                           (".jpeg", "image/jpeg"), (".webp", "image/webp")):
            percorso = config.data_dir() / f"logo_aziendale{ext}"
            if percorso.is_file():
                return FileResponse(percorso, media_type=media,
                                    headers={"Cache-Control": "no-store"})
        raise HTTPException(404, "Logo aziendale non caricato.")

    @app.post("/impostazioni/logo")
    def carica_logo(request: Request, csrf: str = Form(""), file: UploadFile = File(...),
                    u=Depends(solo_admin)):
        controlla_csrf(request, csrf)
        estensione = Path(file.filename or "").suffix.lower()
        firme = {
            ".png": lambda b: b.startswith(bytes.fromhex("89504e470d0a1a0a")),
            ".jpg": lambda b: b.startswith(bytes.fromhex("ffd8ff")),
            ".jpeg": lambda b: b.startswith(bytes.fromhex("ffd8ff")),
            ".webp": lambda b: len(b) >= 12 and b[:4] == b"RIFF" and b[8:12] == b"WEBP",
        }
        if estensione not in firme:
            flash(request, "Formato non valido. Usa PNG, JPG o WEBP.", "errore")
            return vai("/impostazioni")
        contenuto = file.file.read(2 * 1024 * 1024 + 1)
        if len(contenuto) > 2 * 1024 * 1024:
            flash(request, "Il logo supera il limite di 2 MB.", "errore")
            return vai("/impostazioni")
        if not contenuto or not firme[estensione](contenuto):
            flash(request, "Il file immagine non è valido per il formato selezionato.", "errore")
            return vai("/impostazioni")
        cartella = config.data_dir()
        destinazione = cartella / f"logo_aziendale{estensione}"
        temporaneo = cartella / f".logo_aziendale{estensione}.tmp"
        temporaneo.write_bytes(contenuto)
        temporaneo.replace(destinazione)
        for ext in firme:
            precedente = cartella / f"logo_aziendale{ext}"
            if precedente != destinazione:
                precedente.unlink(missing_ok=True)
        flash(request, "Logo aziendale caricato correttamente.")
        return vai("/impostazioni")

    @app.post("/impostazioni/logo/elimina")
    def elimina_logo(request: Request, csrf: str = Form(""), u=Depends(solo_admin)):
        controlla_csrf(request, csrf)
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            (config.data_dir() / f"logo_aziendale{ext}").unlink(missing_ok=True)
        flash(request, "Logo aziendale rimosso.")
        return vai("/impostazioni")

    # --------------------------------------------------------- impostazioni
    @app.get("/impostazioni")
    def impostazioni(request: Request, u=Depends(solo_admin), db=Depends(get_db)):
        imp = db.get(Impostazioni, 1)
        return render(request, "impostazioni.html", u, imp=imp,
                      tariffe=calcolo.TARIFFE_TRASF,
                      email_configurata=bool(imp.smtp_password_encrypted),
                      email_origine=getattr(smtp.configurazione(db), "origine", None))

    @app.post("/impostazioni")
    def salva_impostazioni(request: Request, csrf: str = Form(""), sede: str = Form(""),
                           tariffa_giornaliera: str = Form(""), tariffa_ca_or: str = Form(""),
                           tariffa_ss_nu: str = Form(""),
                           tariffa_predefinita: str = Form("CA-OR"),
                           includi_viaggio: str | None = Form(None),
                           u=Depends(solo_admin), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        imp = db.get(Impostazioni, 1)
        try:
            (imp.sede, imp.tariffa_giornaliera, imp.tariffa_ca_or, imp.tariffa_ss_nu,
             imp.tariffa_predefinita) = _tariffe_da_form(
                sede, tariffa_giornaliera, tariffa_ca_or, tariffa_ss_nu, tariffa_predefinita)
        except ValueError as ex:
            flash(request, str(ex), "errore")
            return vai("/impostazioni")
        imp.includi_viaggio = bool(includi_viaggio)
        db.commit()
        flash(request, "Impostazioni salvate. Valgono per i mesi che caricherai da ora in poi.")
        return vai("/impostazioni")

    @app.post("/impostazioni/email")
    def salva_impostazioni_email(
        request: Request, csrf: str = Form(""),
        smtp_host: str = Form("smtps.aruba.it"),
        smtp_port: str = Form("465"),
        smtp_security: str = Form("ssl"),
        smtp_username: str = Form(""),
        smtp_from: str = Form(""),
        smtp_password: str = Form(""),
        u=Depends(solo_admin), db=Depends(get_db)
    ):
        controlla_csrf(request, csrf)
        imp = db.get(Impostazioni, 1)
        host, username, mittente = smtp_host.strip(), smtp_username.strip(), smtp_from.strip()
        try:
            porta = int(smtp_port)
        except (TypeError, ValueError):
            porta = 0
        if not host or len(host) > 255 or not 1 <= porta <= 65535:
            flash(request, "Server SMTP o porta non validi.", "errore")
        elif smtp_security not in ("ssl", "starttls"):
            flash(request, "Seleziona una modalità di sicurezza valida.", "errore")
        elif not username or len(username) > 254 or "@" not in mittente or len(mittente) > 254:
            flash(request, "Inserisci username SMTP e indirizzo mittente validi.", "errore")
        elif not (smtp_password or imp.smtp_password_encrypted):
            flash(request, "Inserisci la password SMTP.", "errore")
        else:
            imp.smtp_host, imp.smtp_port = host, porta
            imp.smtp_security = smtp_security
            imp.smtp_username, imp.smtp_from = username, mittente
            if smtp_password:
                imp.smtp_password_encrypted = smtp.cifra(smtp_password)
            db.commit()
            flash(request, "Configurazione email salvata in modo protetto.")
        return vai("/impostazioni")

    @app.post("/impostazioni/email/test")
    def testa_impostazioni_email(
        request: Request, csrf: str = Form(""),
        destinatario: str = Form(""),
        u=Depends(solo_admin), db=Depends(get_db)
    ):
        controlla_csrf(request, csrf)
        destinatario = destinatario.strip()
        cfg = smtp.configurazione(db)
        if cfg is None:
            flash(request, "Completa prima la configurazione SMTP e salvala.", "errore")
        elif not destinatario or "@" not in destinatario or " " in destinatario:
            flash(request, "Inserisci un indirizzo email destinatario valido.", "errore")
        else:
            try:
                smtp.invia(cfg, [destinatario], "Test invio email - NT Sardegna",
                           "Configurazione SMTP corretta. L'applicazione Riepiloghi SIMI "
                           "riesce a inviare email.")
                flash(request, f"Email di prova inviata a {destinatario}.")
            except Exception:
                logging.exception("Test configurazione SMTP non riuscito")
                flash(request, "Invio di prova non riuscito. Controlla server, porta, sicurezza e credenziali.", "errore")
        return vai("/impostazioni")

    # ------------------------------------------------------ backup database
    def _percorso_database(request: Request) -> Path:
        engine = request.app.state.Session.kw["bind"]
        if engine.dialect.name != "sqlite":
            raise HTTPException(400, "Backup e ripristino sono disponibili solo con SQLite.")
        percorso = engine.url.database
        if not percorso or percorso == ":memory:":
            raise HTTPException(400, "Il database non è un file SQLite ripristinabile.")
        return Path(percorso).resolve()

    @app.get("/backup-database")
    def backup_database_pagina(request: Request, u=Depends(solo_admin)):
        return render(
            request, "backup_database.html", u,
            backups=backup_service.list_backups(config.data_dir()),
            backup_interval_hours=backup_service.backup_interval_hours(),
            backup_retention=backup_service.backup_retention(),
            cartella_backup=backup_service.backup_directory(config.data_dir()),
            backup_esterni=bool(os.environ.get("RIEPILOGHI_BACKUP_DIR", "").strip()),
        )

    @app.post("/backup-database/crea")
    def crea_backup_manuale(request: Request, csrf: str = Form(""),
                            u=Depends(solo_admin)):
        controlla_csrf(request, csrf)
        try:
            percorso = _percorso_database(request)
            creato = backup_service.create_sqlite_backup(
                percorso, config.data_dir(), "manuale")
            flash(request, f"Backup creato e verificato: {creato.name}")
        except (OSError, sqlite3.DatabaseError, ValueError) as ex:
            flash(request, f"Creazione backup non riuscita: {ex}", "errore")
        return vai("/backup-database")

    @app.get("/backup-database/scarica/{nome}")
    def scarica_backup(nome: str, u=Depends(solo_admin)):
        try:
            percorso = backup_service.get_backup_path(
                backup_service.backup_directory(config.data_dir()), nome)
        except (OSError, ValueError):
            raise HTTPException(404, "Backup non trovato.")
        return FileResponse(percorso, filename=percorso.name,
                            media_type="application/vnd.sqlite3")

    @app.get("/backup-database/esporta")
    def backup_database(request: Request, u=Depends(solo_admin)):
        percorso = _percorso_database(request)
        if not percorso.is_file():
            raise HTTPException(404, "File database non trovato.")
        sorgente = sqlite3.connect(f"file:{percorso}?mode=ro", uri=True, timeout=30)
        destinazione = sqlite3.connect(":memory:")
        try:
            sorgente.backup(destinazione)
            contenuto = destinazione.serialize()
        finally:
            destinazione.close()
            sorgente.close()
        nome = f"Simi-is-Back_{datetime.now():%Y%m%d_%H%M%S}.db"
        return Response(contenuto, media_type="application/vnd.sqlite3",
                        headers={"Content-Disposition": f'attachment; filename="{nome}"'})

    @app.post("/backup-database/ripristina")
    def ripristina_database(request: Request, file: UploadFile = File(...),
                            conferma: str = Form(""), csrf: str = Form(""),
                            u=Depends(solo_admin), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        if conferma != "RIPRISTINA":
            flash(request, "Per confermare, scrivi RIPRISTINA nell'apposito campo.", "errore")
            return vai("/backup-database")
        nome = (file.filename or "").lower()
        if not nome.endswith((".db", ".sqlite", ".sqlite3")):
            flash(request, "Seleziona un file database .db, .sqlite o .sqlite3.", "errore")
            return vai("/backup-database")
        contenuto = file.file.read(100 * 1024 * 1024 + 1)
        if not contenuto or len(contenuto) > 100 * 1024 * 1024:
            flash(request, "File vuoto o troppo grande (massimo 100 MB).", "errore")
            return vai("/backup-database")

        percorso = _percorso_database(request)
        percorso.parent.mkdir(parents=True, exist_ok=True)
        bloccato = False
        fd, temporaneo = tempfile.mkstemp(prefix=".ripristino-", suffix=".db",
                                           dir=str(percorso.parent))
        os.close(fd)
        try:
            with open(temporaneo, "wb") as f:
                f.write(contenuto)
            controllo = sqlite3.connect(temporaneo)
            try:
                esito = controllo.execute("PRAGMA integrity_check").fetchone()
                if not esito or esito[0] != "ok":
                    raise ValueError("Il controllo di integrità SQLite non è riuscito.")
                tabelle = {r[0] for r in controllo.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                if set(Base.metadata.tables) - tabelle:
                    raise ValueError("Database non compatibile: mancano tabelle obbligatorie.")
                for tabella, modello in Base.metadata.tables.items():
                    colonne = {r[1] for r in controllo.execute(f'PRAGMA table_info("{tabella}")')}
                    richieste = {c.name for c in modello.columns}
                    if not richieste.issubset(colonne):
                        raise ValueError(f"Database non compatibile: tabella {tabella} incompleta.")
                if controllo.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("Il database contiene riferimenti interni non validi.")
                admin = controllo.execute(
                    "SELECT COUNT(*) FROM utenti WHERE is_admin = 1 AND attivo = 1").fetchone()[0]
                if not admin:
                    raise ValueError("Il database non contiene un amministratore attivo.")
            finally:
                controllo.close()

            # Blocca le nuove richieste e attende (max 30 s) che finiscano quelle in corso.
            stato = request.app.state.attivita
            with stato["lock"]:
                if stato["ripristino"]:
                    raise ValueError("C'è già un ripristino in corso.")
                stato["ripristino"] = True
            bloccato = True
            scadenza = time.monotonic() + 30
            while time.monotonic() < scadenza:
                with stato["lock"]:
                    if stato["in_corso"] <= 1:      # solo questa richiesta
                        break
                time.sleep(0.1)
            else:
                raise ValueError("Ci sono ancora operazioni in corso: riprova tra poco.")
            # Prima di sostituire il database, salva automaticamente lo stato corrente.
            backup_service.create_sqlite_backup(
                percorso, config.data_dir(), "pre-ripristino")
            db.rollback()
            db.close()
            engine = request.app.state.Session.kw["bind"]
            engine.dispose()
            for suffisso in ("-wal", "-shm"):
                sidecar = Path(str(percorso) + suffisso)
                if sidecar.exists():
                    sidecar.unlink()
            os.replace(temporaneo, percorso)
            temporaneo = ""
            request.session.clear()
            request.session["flash"] = [["ok", "Database ripristinato. Accedi con le credenziali presenti nel database importato."]]
            return vai("/login")
        except (sqlite3.DatabaseError, OSError, ValueError) as ex:
            flash(request, f"Ripristino non eseguito: {ex}", "errore")
            return vai("/backup-database")
        finally:
            if bloccato:
                with request.app.state.attivita["lock"]:
                    request.app.state.attivita["ripristino"] = False
            if temporaneo and os.path.exists(temporaneo):
                os.unlink(temporaneo)

    # ------------------------------------------------------------- utenti
    @app.get("/utenti")
    def elenco_utenti(request: Request, u=Depends(solo_admin), db=Depends(get_db)):
        utenti = db.scalars(select(Utente).order_by(Utente.username)).all()
        return render(request, "utenti.html", u, utenti=utenti)

    @app.post("/utenti/nuovo")
    def nuovo_utente(request: Request, csrf: str = Form(""), username: str = Form(""),
                     password: str = Form(""), is_admin: str | None = Form(None),
                     u=Depends(solo_admin), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        username = username.strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]{3,64}", username):
            flash(request, "Nome utente non valido: 3-64 caratteri tra lettere, numeri . _ -",
                  "errore")
        elif (err := controlla_password_nuova(password)):
            flash(request, err, "errore")
        elif db.scalar(select(Utente.id).where(Utente.username == username)):
            flash(request, "Esiste già un utente con questo nome.", "errore")
        else:
            db.add(Utente(username=username, password_hash=hash_password(password),
                          is_admin=bool(is_admin)))
            db.commit()
            flash(request, f"Utente «{username}» creato.")
        return vai("/utenti")

    @app.post("/utenti/{uid}/email")
    def aggiorna_email_utente(uid: int, request: Request, csrf: str = Form(""), email: str = Form(""),
                              u=Depends(solo_admin), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        bersaglio = db.get(Utente, uid)
        indirizzo = email.strip().lower()
        if bersaglio is None:
            raise HTTPException(404, "Utente non trovato.")
        if not indirizzo or "@" not in indirizzo or "." not in indirizzo.split("@")[-1] or " " in indirizzo:
            flash(request, "Inserisci un indirizzo email valido.", "errore")
        elif db.scalar(select(Utente.id).where(func.lower(Utente.email) == indirizzo, Utente.id != uid)):
            flash(request, "Questo indirizzo email è già associato a un altro utente.", "errore")
        else:
            bersaglio.email = indirizzo
            db.commit()
            flash(request, f"Email di «{bersaglio.username}» aggiornata.")
        return vai("/utenti")
    @app.post("/utenti/{uid}/ruolo")
    def aggiorna_ruolo_utente(uid: int, request: Request, csrf: str = Form(""),
                              ruolo: str = Form("operatore"),
                              u=Depends(solo_admin), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        bersaglio = db.get(Utente, uid)
        if bersaglio is None:
            raise HTTPException(404, "Utente non trovato.")
        if bersaglio.id == u.id:
            flash(request, "Per sicurezza non puoi modificare il tuo stesso ruolo.", "errore")
        elif ruolo not in ("amministratore", "operatore"):
            flash(request, "Ruolo non valido.", "errore")
        else:
            nuovo_ruolo_admin = ruolo == "amministratore"
            if bersaglio.is_admin and not nuovo_ruolo_admin:
                amministratori_attivi = db.scalar(
                    select(func.count(Utente.id)).where(
                        Utente.is_admin.is_(True), Utente.attivo.is_(True)))
                if amministratori_attivi <= 1:
                    flash(request, "Non puoi rimuovere l'ultimo amministratore attivo.", "errore")
                    return vai("/utenti")
            bersaglio.is_admin = nuovo_ruolo_admin
            db.commit()
            flash(request, f"Ruolo di «{bersaglio.username}» aggiornato.")
        return vai("/utenti")

    @app.post("/utenti/{uid}/attivo")
    def attiva_utente(uid: int, request: Request, csrf: str = Form(""),
                      u=Depends(solo_admin), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        bersaglio = db.get(Utente, uid)
        if bersaglio is None:
            raise HTTPException(404, "Utente non trovato.")
        if bersaglio.id == u.id:
            flash(request, "Non puoi disattivare il tuo stesso utente.", "errore")
        else:
            bersaglio.attivo = not bersaglio.attivo
            db.commit()
            flash(request, f"Utente «{bersaglio.username}» "
                           f"{'riattivato' if bersaglio.attivo else 'disattivato'}.")
        return vai("/utenti")

    @app.post("/utenti/{uid}/password")
    def reimposta_password(uid: int, request: Request, csrf: str = Form(""),
                           password: str = Form(""), u=Depends(solo_admin),
                           db=Depends(get_db)):
        controlla_csrf(request, csrf)
        bersaglio = db.get(Utente, uid)
        if bersaglio is None:
            raise HTTPException(404, "Utente non trovato.")
        if (err := controlla_password_nuova(password)):
            flash(request, err, "errore")
        else:
            bersaglio.password_hash = hash_password(password)
            db.commit()
            if bersaglio.id == u.id:    # la propria sessione resta aperta
                request.session["pwd"] = impronta_sessione(bersaglio.password_hash)
            flash(request, f"Password di «{bersaglio.username}» reimpostata.")
        return vai("/utenti")

    @app.get("/account")
    def account(request: Request, u=Depends(utente_corrente)):
        return render(request, "account.html", u)

    @app.post("/account")
    def cambia_password(request: Request, csrf: str = Form(""),
                        attuale: str = Form(""), nuova: str = Form(""),
                        u=Depends(utente_corrente), db=Depends(get_db)):
        controlla_csrf(request, csrf)
        if not verifica_password(attuale, u.password_hash):
            flash(request, "La password attuale non è corretta.", "errore")
        elif (err := controlla_password_nuova(nuova)):
            flash(request, err, "errore")
        else:
            u.password_hash = hash_password(nuova)
            db.commit()
            request.session["pwd"] = impronta_sessione(u.password_hash)
            flash(request, "Password aggiornata.")
        return vai("/account")

    return app


def app_predefinita() -> FastAPI:
    return create_app()
