"""Utenti, storico attività e account personale."""
import re

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy import func, select

from ..models import Utente, AuditEvento
from ..security import (controlla_password_nuova, hash_password,
                        impronta_sessione, verifica_password)
from ..web import controlla_csrf, flash, get_db, render, solo_admin, utente_corrente, vai

router = APIRouter()


# ---------------------------------------------------- storico attività
@router.get("/storico-attivita")
def storico_attivita(request: Request, u=Depends(solo_admin), db=Depends(get_db)):
    eventi = db.scalars(
        select(AuditEvento).order_by(AuditEvento.creato_il.desc(), AuditEvento.id.desc())
        .limit(300)
    ).all()
    return render(request, "storico_attivita.html", u, eventi=eventi)

# ------------------------------------------------------------- utenti
@router.get("/utenti")
def elenco_utenti(request: Request, u=Depends(solo_admin), db=Depends(get_db)):
    utenti = db.scalars(select(Utente).order_by(Utente.username)).all()
    return render(request, "utenti.html", u, utenti=utenti)

@router.post("/utenti/nuovo")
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

@router.post("/utenti/{uid}/email")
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
@router.post("/utenti/{uid}/ruolo")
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

@router.post("/utenti/{uid}/attivo")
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

@router.post("/utenti/{uid}/password")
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

@router.get("/account")
def account(request: Request, u=Depends(utente_corrente)):
    return render(request, "account.html", u)

@router.post("/account")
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
