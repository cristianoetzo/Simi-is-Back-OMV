"""Utility functions per JWT tokens."""
import time
from datetime import datetime, timedelta
from typing import Any

from jose import jwt, JWTError
from passlib.context import CryptContext

from ..settings import get_settings


# =============================================================================
# Password Hashing (per mantenere compatibilità con hash esistenti)
# =============================================================================
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verifica se una password in chiaro corrisponde all'hash memorizzato."""
    return pwd_context.verify(plain_password, hashed_password)


def hash_password(password: str) -> str:
    """Hasha una password usando bcrypt."""
    return pwd_context.hash(password)


# =============================================================================
# JWT Token Generation and Validation
# =============================================================================
settings = get_settings()

ALGORITHM = "HS256"


def create_access_token(
    subject: str | None = None,
    expires_delta: timedelta | None = None,
    additional_claims: dict[str, Any] | None = None,
) -> str:
    """Genera un token di accesso JWT.

    Args:
        subject: Identificatore principale (es. user_id).
        expires_delta: Durata personalizzata del token.
        additional_claims: Claim aggiuntivi da includere nel token.

    Returns:
        Token JWT stringa.
    """
    to_encode = {"exp": None, "iat": int(time.time())}
    
    if subject:
        to_encode["sub"] = str(subject)
    
    # Aggiungi claim di scadenza personalizzato se specificato
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
        to_encode["exp"] = expire.timestamp()
    
    # Aggiungi claim aggiuntivi
    if additional_claims:
        to_encode.update(additional_claims)
    
    encoded_jwt = jwt.encode(
        to_encode, settings.secret_key, algorithm=ALGORITHM
    )
    return encoded_jwt


def create_refresh_token(
    subject: str | None = None,
    expires_delta: timedelta | None = None,
) -> str:
    """Genera un token di refresh JWT."""
    additional_claims = {"type": "refresh"}
    
    if subject:
        additional_claims["sub"] = str(subject)
    
    return create_access_token(
        additional_claims=additional_claims,
        expires_delta=expires_delta or settings.get_jwt_refresh_expire(),
    )


def decode_token(token: str) -> dict[str, Any] | None:
    """Decodifica e valida un token JWT.

    Args:
        token: Token JWT stringa.

    Returns:
        Dizionario con i claim del token o None se invalido.
    """
    try:
        payload = jwt.decode(
            token, settings.secret_key, algorithms=[ALGORITHM]
        )
        return payload
    except JWTError as e:
        print(f"Errore nella decodifica del token: {e}")
        return None


def get_token_type(token: str) -> str | None:
    """Determina il tipo di token (access o refresh).

    Args:
        token: Token JWT stringa.

    Returns:
        Tipo del token ("access" o "refresh") o None se non valido.
    """
    payload = decode_token(token)
    if not payload:
        return None
    
    # Controlla il claim 'type' per distinguere access da refresh
    token_type = payload.get("type", "access")
    
    # Se non c'è un claim 'type', assumi che sia un access token
    if token_type == "refresh":
        return "refresh"
    elif "exp" in payload:
        return "access"
    else:
        return None


def get_token_subject(token: str) -> str | None:
    """Estrae il subject (user_id) da un token JWT.

    Args:
        token: Token JWT stringa.

    Returns:
        User ID o None se non valido.
    """
    payload = decode_token(token)
    if not payload:
        return None
    
    return str(payload.get("sub", ""))


def is_token_expired(token: str) -> bool:
    """Verifica se un token JWT è scaduto."""
    payload = decode_token(token)
    if not payload:
        return True  # Token invalido considerato scaduto
    
    exp_time = payload.get("exp")
    if exp_time is None:
        return False  # Nessun claim di scadenza, non scaduto
    
    return time.time() > exp_time


def get_token_expiration(token: str) -> datetime | None:
    """Restituisce la data di scadenza di un token JWT."""
    payload = decode_token(token)
    if not payload or "exp" not in payload:
        return None
    
    try:
        exp_timestamp = payload["exp"]
        return datetime.fromtimestamp(exp_timestamp)
    except (ValueError, TypeError):
        return None
