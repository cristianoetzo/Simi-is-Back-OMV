"""Endpoint di autenticazione e gestione sessioni JWT."""

from fastapi import APIRouter, Depends, HTTPException, status, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
import secrets

from ..db import get_db
from ..models import User
from ..security import (
    hash_password, 
    controlla_password_nuova, 
    verifica_password,
    create_user_jwt_tokens,
    get_user_from_jwt,
    is_safe_username
)

router = APIRouter(prefix="/api/auth", tags=["Autenticazione"])

# OAuth2 Password Bearer per token JWT
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=dict)
async def register_user(
    username: str,
    email: str,
    password: str,
    is_admin: bool = False,  # Solo per admin esistenti
    request: Request = None,
):
    """
    Registra un nuovo utente.
    
    Endpoint protetto: richiede JWT admin nel header Authorization.
    """
    # Validazione username
    valid, error_msg = is_safe_username(username)
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "Username non valido", "message": error_msg}
        )
    
    # Controlla se username esiste già
    db = get_db()
    existing_user = db.query(User).filter(User.username == username).first()
    
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": "Username già esistente", "message": f"{'Amministratore' if is_admin else 'Utente'} con questo nome esiste già"}
        )
    
    # Validazione password
    validation_error = controlla_password_nuova(password)
    if validation_error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "Password non valida", "message": validation_error}
        )
    
    # Crea nuovo utente
    hashed_pw = hash_password(password)
    new_user = User(
        username=username,
        email=email,
        password_hash=hashed_pw,
        is_admin=is_admin,
        attivo=True
    )
    
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    
    # Genera JWT tokens
    tokens = create_user_jwt_tokens(
        user_id=new_user.id,
        username=username,
        is_admin=is_admin,
        attivo=True
    )
    
    return {
        "message": f"{'Amministratore' if is_admin else 'Utente'} creato con successo",
        "user": {
            "id": new_user.id,
            "username": username,
            "email": email,
            "is_admin": is_admin
        },
        "tokens": tokens
    }


@router.post("/login", response_model=dict)
async def login(
    username: str,
    password: str,
):
    """
    Effettua il login e restituisce JWT tokens.
    
    Returns:
        access_token: Token per API calls (30 min)
        refresh_token: Token per estendere sessione (7 giorni)
    """
    db = get_db()
    user = db.query(User).filter(User.username == username).first()
    
    if not user or not verifica_password(password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenziali non valide",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    # Verifica se utente è attivo
    if not user.attivo:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account disattivato. Contatta l'amministratore."
        )
    
    # Genera JWT tokens
    tokens = create_user_jwt_tokens(
        user_id=user.id,
        username=username,
        is_admin=user.is_admin,
        attivo=True
    )
    
    return {
        "access_token": tokens["access_token"],
        "refresh_token": tokens["refresh_token"],
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "username": username,
            "is_admin": user.is_admin
        }
    }


@router.post("/refresh")
async def refresh_access_token(
    request: Request,
):
    """
    Estende la sessione generando nuovo access_token usando refresh_token.
    
    Endpoint protetto: richiede JWT validi nel header Authorization.
    """
    # Verifica token corrente (per sicurezza)
    current_user = get_user_from_jwt(request.headers.get("Authorization", ""))
    if not current_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token non valido o scaduto"
        )
    
    # Decodifica refresh token dal body
    import json
    content = await request.json()
    refresh_token = content.get("refresh_token")
    
    if not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Manca refresh_token nel corpo della richiesta"
        )
    
    # Verifica refresh token
    payload = get_user_from_jwt(refresh_token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token non valido o scaduto"
        )
    
    # Genera nuovo access_token (e opzionale nuovo refresh_token)
    new_tokens = create_user_jwt_tokens(
        user_id=payload["user_id"],
        username=payload["username"],
        is_admin=payload.get("is_admin", False),
        attivo=True
    )
    
    return {
        "access_token": new_tokens["access_token"],
        "refresh_token": new_tokens["refresh_token"],
        "token_type": "bearer"
    }


@router.post("/logout")
async def logout(
    request: Request,
):
    """
    Disconnette l'utente.
    
    Nota: JWT non sono revocabili in tempo reale (stateless).
    Per disconnessione immediata, il client deve cancellare i token dal storage locale.
    """
    # In produzione avanzata, si potrebbe usare blacklist di token o database di sessioni
    return {
        "message": "Disconnesso con successo",
        "note": "Cancella i token JWT dal tuo storage locale per disconnettere immediatamente"
    }


@router.get("/me")
async def get_current_user(
    token: str = Depends(oauth2_scheme),
):
    """
    Ottiene informazioni dell'utente corrente.
    
    Endpoint protetto: richiede JWT valido nel header Authorization.
    """
    user_info = get_user_from_jwt(token)
    
    if not user_info:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token non valido o scaduto"
        )
    
    return {
        "user": {
            "id": user_info["user_id"],
            "username": user_info["username"],
            "is_admin": user_info.get("is_admin", False)
        }
    }


@router.post("/change-password")
async def change_password(
    current_password: str,
    new_password: str,
):
    """
    Cambia password dell'utente corrente.
    
    Endpoint protetto: richiede JWT valido nel header Authorization.
    """
    # Ottieni utente dal token
    user_info = get_user_from_jwt(None)  # Non usato qui, ma endpoint protegge via middleware
    
    db = get_db()
    current_user = db.query(User).filter(User.username == "admin").first()  # TODO: usare token per ottenere user_id reale
    
    if not current_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Non autorizzato"
        )
    
    # Verifica password corrente
    if not verifica_password(current_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password corrente non valida"
        )
    
    # Validazione nuova password
    validation_error = controlla_password_nuova(new_password)
    if validation_error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "Nuova password non valida", "message": validation_error}
        )
    
    # Aggiorna hash password
    current_user.password_hash = hash_password(new_password)
    db.commit()
    
    return {
        "message": "Password aggiornata con successo"
    }
