"""Accesso, uscita e recupero password."""
import logging
import os
import hashlib
import secrets
from datetime import datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import delete, func, select

from .. import smtp
from ..models import TokenRecupero, Utente
from ..email_reset import invia_recupero_password
from ..security import (controlla_password_nuova, hash_da_aggiornare, hash_password,
                        verifica_finta, verifica_password)
from ..web import avvia_sessione, controlla_csrf, flash, get_db, render, vai

router = APIRouter()


# ------------------------------------------------------ recupero password
@router.get("/recupera-password")
def recupera_password_form(request: Request):
    return render(request, "recupera_password.html")

@router.post("/recupera-password")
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

def _token_valido(db, token: str) -> TokenRecupero | None:
    """Il recupero password di questo link, se non è già usato o scaduto."""
    digest = hashlib.sha256(token.encode()).hexdigest()
    record = db.scalar(select(TokenRecupero).where(TokenRecupero.token_hash == digest))
    if not token or record is None or record.usato_il is not None or record.scade_il < datetime.now():
        return None
    return record

@router.get("/reimposta-password")
def reimposta_password_form(request: Request, token: str = "", db=Depends(get_db)):
    if _token_valido(db, token) is None:
        return render(request, "reimposta_password.html", status=400, token="", errore="Link non valido o scaduto. Richiedi un nuovo link.")
    return render(request, "reimposta_password.html", token=token)

@router.post("/reimposta-password")
def salva_nuova_password(request: Request, token: str = Form(""), password: str = Form(""), conferma: str = Form(""), db=Depends(get_db)):
    record = _token_valido(db, token)
    if record is None:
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
@router.get("/")
def home():
    return vai("/mesi")

@router.get("/login")
def login_form(request: Request):
    if request.session.get("uid"):
        return vai("/mesi")
    return render(request, "login.html")

@router.post("/login")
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

@router.post("/logout")
def logout(request: Request, csrf: str = Form("")):
    controlla_csrf(request, csrf)
    request.session.clear()
    return vai("/login")
