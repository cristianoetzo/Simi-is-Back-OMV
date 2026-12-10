"""API endpoints per autenticazione JWT."""
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select

from . import calcolo
from .auth.jwt_utils import (
    ALGORITHM, create_access_token, create_refresh_token, decode_token, verify_password
)
from .db import SessionLocal, engine, Base
from .models import Utente
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select

from .auth.jwt_utils import (
    ALGORITHM, create_access_token, create_refresh_token, decode_token, verify_password,
    get_token_type
)
from .db import SessionLocal, engine, Base
from .models import Utente
from .settings import get_settings
from .security import LimiteTentativi, is_token_expired

router = APIRouter(prefix="/auth", tags=["Autenticazione"])


# =============================================================================
# Configurazione
# =============================================================================
settings = get_settings()
limite_tentativi = LimiteTentativi(settings.max_login_attempts, settings.login_block_window)


# =============================================================================
# Dipendenze per protezione rate limiting
# =============================================================================
def check_rate_limit(ip: str):
    """Verifica se l'IP è rate limited."""
    if limite_tentativi.is_blocked(ip):
        raise HTTPException(
            status_code=429,
            detail=f"Troppi tentativi di accesso. Riprova tra {limite_tentativi.block_until} secondi."
        )


def get_client_ip(request) -> str:
    """Estrae l'IP del client."""
    # Per FastAPI con Starlette
    from starlette.requests import Request
    if isinstance(request, Request):
        return request.client.host
    
    # Fallback per altri framework
    return "127.0.0.1"


# =============================================================================
# Endpoint di Login
# =============================================================================
@router.post("/login", summary="Effettua il login e ottiene i token JWT")
async def login(
    request,
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
):
    """
    Effettua il login con username e password.
    
    Restituisce access_token (JWT) e refresh_token (JWT).
    L'access_token è valido per 24 ore, il refresh_token per 7 giorni.
    """
    # Estrai IP client per rate limiting
    client_ip = get_client_ip(request)
    
    # Controlla rate limit
    check_rate_limit(client_ip)
    
    # Cerca l'utente nel database
    db = SessionLocal()
    try:
        stmt = select(Utente).where(Utente.username == form_data.username)
        utente = db.scalar(stmt)
        
        if not utente or not utente.attivo:
            limite_tentativi.record_failed_attempt(client_ip, form_data.username)
            raise HTTPException(
                status_code=401,
                detail="Username o password errati."
            )
        
        # Verifica password
        if not verify_password(form_data.password, utente.password):
            limite_tentativi.record_failed_attempt(client_ip, form_data.username)
            db.close()
            raise HTTPException(
                status_code=401,
                detail="Username o password errati."
            )
        
        # Login riuscito - resetta tentativi falliti
        limite_tentativi.reset_attempts(client_ip, form_data.username)
        
        # Genera token JWT
        access_token_expires = timedelta(minutes=settings.jwt_access_token_expire_seconds / 60)
        refresh_token_expires = timedelta(minutes=settings.jwt_refresh_token_expire_seconds / 60)
        
        access_token = create_access_token(
            subject=str(utente.id),
            expires_delta=access_token_expires,
            additional_claims={"sub": str(utente.id), "username": utente.username}
        )
        
        refresh_token = create_refresh_token(
            subject=str(utente.id),
            expires_delta=refresh_token_expires
        )
        
        return {
            "access_token": access_token,
            "token_type": "bearer",
            "refresh_token": refresh_token,
            "username": utente.username,
            "user_id": str(utente.id),
            "expires_in": int(access_token_expires.total_seconds())
        }
        
    finally:
        db.close()


# =============================================================================
# Endpoint di Logout
# =============================================================================
@router.post("/logout", summary="Disconnette l'utente (opzionale)")
async def logout(request):
    """
    Disconnette l'utente.
    
    Nota: Con JWT stateless, il logout non invalida i token sul server.
    Per invalidare i token, è necessario un blacklist mechanism o short-lived tokens.
    """
    # In una implementazione avanzata, potresti aggiungere i token revocati a Redis
    return {"detail": "Logout effettuato con successo"}


# =============================================================================
# Endpoint di Refresh Token
# =============================================================================
@router.post("/refresh", summary="Rigenera l'access_token usando il refresh_token")
async def refresh_token_endpoint(request, refresh_token: str):
    """
    Rigenera un nuovo access_token utilizzando il refresh_token.
    
    Il refresh_token è valido per 7 giorni e può essere usato più volte.
    """
    # Verifica che il token sia di tipo refresh
    payload = decode_token(refresh_token)
    if not payload:
        raise HTTPException(
            status_code=401,
            detail="Refresh token non valido o scaduto."
        )
    
    if payload.get("type") != "refresh":
        raise HTTPException(
            status_code=400,
            detail="Token non è un refresh token."
        )
    
    # Estrai user_id dal refresh_token
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Refresh token mancante l'user_id."
        )
    
    # Verifica che l'utente esista e sia attivo
    db = SessionLocal()
    try:
        stmt = select(Utente).where(Utente.id == user_id)
        utente = db.scalar(stmt)
        
        if not utente or not utente.attivo:
            raise HTTPException(
                status_code=401,
                detail="Utente non trovato o disabilitato."
            )
        
        # Genera nuovo access_token
        access_token_expires = timedelta(minutes=settings.jwt_access_token_expire_seconds / 60)
        new_access_token = create_access_token(
            subject=user_id,
            expires_delta=access_token_expires,
            additional_claims={"sub": user_id, "username": utente.username}
        )
        
        return {
            "access_token": new_access_token,
            "token_type": "bearer",
            "expires_in": int(access_token_expires.total_seconds())
        }
        
    finally:
        db.close()


# =============================================================================
# Endpoint di Verifica Token (Health Check per utente)
# =============================================================================
@router.get("/verify", summary="Verifica se un token JWT è valido")
async def verify_token(request, token: str):
    """
    Verifica se un token JWT è valido e restituisce le informazioni dell'utente.
    
    Utile per client che devono verificare la validità del token prima di fare richieste.
    """
    payload = decode_token(token)
    
    if not payload:
        raise HTTPException(
            status_code=401,
            detail="Token non valido o scaduto."
        )
    
    # Verifica che sia un access_token (non refresh)
    token_type = get_token_type_from_payload(payload)
    if token_type != "access":
        raise HTTPException(
            status_code=400,
            detail="Token non è un access token."
        )
    
    return {
        "valid": True,
        "user_id": payload.get("sub"),
        "username": payload.get("username", ""),
        "expires_in": int((payload.get("exp", 0) - int(time.time()))),
        "token_type": token_type
    }


# Funzione helper per ottenere il tipo di token (già esportata da jwt_utils)
def get_token_type_from_payload(payload: dict):
    """Determina il tipo di token dal payload."""
    if payload.get("type") == "refresh":
        return "refresh"
    elif "exp" in payload:
        return "access"
    else:
        return None
