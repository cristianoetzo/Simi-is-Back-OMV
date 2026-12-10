"""Modulo di sicurezza per autenticazione e JWT."""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

# JWT è sempre disponibile (python-jose installato in requirements.txt)
from jose import jwt

from fastapi import HTTPException, status
from .config import data_dir


# =============================================================================
# Costanti e Configurazione
# =============================================================================

LEGACY_PASSWORD_SECRET = "cambia_questa_secret_key_con_un_valore_unico_e_sicuro_dopo_il_primo_avvio"
def _carica_chiave_jwt() -> str:
    file_chiave = data_dir() / "jwt.secret"
    if not file_chiave.exists():
        file_chiave.write_text(secrets.token_urlsafe(64))
        try:
            file_chiave.chmod(0o600)
        except OSError:
            pass
    return file_chiave.read_text().strip()


JWT_SECRET_KEY = _carica_chiave_jwt()
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30  # Token valido per 30 minuti
REFRESH_TOKEN_EXPIRE_DAYS = 7     # Refresh token valido per 7 giorni


# =============================================================================
# Funzioni di Hash Password (bcrypt)
# =============================================================================

def hash_password(password: str) -> str:
    """Genera un hash PBKDF2 con salt casuale."""
    salt = secrets.token_bytes(16)
    iterations = 310000
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    )
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def verifica_password(password_plaintext: str, password_hash: str) -> bool:
    """Verifica hash PBKDF2 nuovi e hash SHA-256 legacy."""
    if password_hash.startswith("pbkdf2_sha256$"):
        try:
            algoritmo, iterazioni, salt, digest = password_hash.split("$")
            calcolato = hashlib.pbkdf2_hmac(
                "sha256", password_plaintext.encode("utf-8"),
                bytes.fromhex(salt), int(iterazioni)
            ).hex()
            return hmac.compare_digest(calcolato, digest)
        except (ValueError, TypeError):
            return False

    legacy = hashlib.sha256(
        (password_plaintext + LEGACY_PASSWORD_SECRET).encode("utf-8")
    ).hexdigest()
    return hmac.compare_digest(legacy, password_hash)


def controlla_password_nuova(password: str) -> Optional[str]:
    """Valida che la password soddisfi i requisiti di sicurezza."""
    if len(password) < 10:
        return "La password deve avere almeno 10 caratteri"
    
    has_upper = any(c.isupper() for c in password)
    has_lower = any(c.islower() for c in password)
    has_digit = any(c.isdigit() for c in password)
    
    if not has_upper:
        return "La password deve contenere almeno una lettera maiuscola"
    if not has_lower:
        return "La password deve contenere almeno una lettera minuscola"
    if not has_digit:
        return "La password deve contenere almeno un numero"
    
    # Verifica che non sia troppo semplice
    common_passwords = {
        'password', 'admin', '123456', 'qwerty', 'abc123', 
        'password123', 'admin123', 'letmein'
    }
    
    if password.lower() in common_passwords:
        return "La password non può essere troppo semplice"
    
    return None


# =============================================================================
# JWT Authentication (JSON Web Tokens)
# =============================================================================

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """
    Crea un token di accesso JWT.
    
    Args:
        data: Payload del token (contiene informazioni utente)
        expires_delta: Durata personalizzata del token
    
    Returns:
        Token JWT stringificato
    """
    to_encode = data.copy()
    
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    
    to_encode.update({
        "exp": expire,
        "iat": datetime.now(timezone.utc),
        "type": "access"
    })
    
    return jwt.encode(to_encode, JWT_SECRET_KEY, algorithm=ALGORITHM)


def create_refresh_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """
    Crea un token di refresh JWT (per estendere la sessione).
    
    Args:
        data: Payload del token
        expires_delta: Durata personalizzata
    
    Returns:
        Token JWT stringificato
    """
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    
    to_encode = data.copy()
    to_encode.update({
        "exp": expire,
        "iat": datetime.now(timezone.utc),
        "type": "refresh"
    })
    
    return jwt.encode(to_encode, JWT_SECRET_KEY, algorithm=ALGORITHM)


def verify_access_token(token: str) -> Optional[dict]:
    """
    Verifica e decodifica un token di accesso JWT.
    
    Args:
        token: Token JWT da verificare
    
    Returns:
        Payload decodificato se valido, None altrimenti
    """
    try:
        payload = jwt.decode(token, JWT_SECRET_KEY)
        
        # Verifica che il tipo sia "access"
        if payload.get("type") != "access":
            return None
        
        # Verifica che non sia scaduto (jwt.decode dovrebbe già farlo, ma controllo extra)
        current_time = datetime.now(timezone.utc).timestamp()
        exp_time = payload.get("exp", 0)
        
        if current_time > exp_time:
            raise ValueError("Token scaduto")
        
        return payload
        
    except jwt.ExpiredSignatureError:
        return None
    except jwt.InvalidTokenError:
        return None


def verify_refresh_token(token: str) -> Optional[dict]:
    """
    Verifica e decodifica un token di refresh JWT.
    
    Args:
        token: Token JWT da verificare
    
    Returns:
        Payload decodificato se valido, None altrimenti
    """
    try:
        payload = jwt.decode(token, JWT_SECRET_KEY)
        
        # Verifica che il tipo sia "refresh"
        if payload.get("type") != "refresh":
            return None
        
        current_time = datetime.now(timezone.utc).timestamp()
        exp_time = payload.get("exp", 0)
        
        if current_time > exp_time:
            raise ValueError("Token scaduto")
        
        return payload
        
    except jwt.ExpiredSignatureError:
        return None
    except jwt.InvalidTokenError:
        return None


def create_user_jwt_tokens(user_id: int, username: str, is_admin: bool, attivo: bool) -> dict:
    """
    Crea coppia di token JWT per un utente.
    
    Args:
        user_id: ID dell'utente
        username: Nome utente
        is_admin: Se è amministratore
        attivo: Se l'utente è attivo
    
    Returns:
        Dict con access_token e refresh_token
    """
    access_payload = {
        "sub": str(user_id),  # subject (user ID)
        "username": username,
        "is_admin": is_admin,
        "attivo": attivo,
        "type": "access"
    }
    
    refresh_payload = {
        "sub": str(user_id),
        "username": username,
        "type": "refresh"
    }
    
    return {
        "access_token": create_access_token(access_payload),
        "refresh_token": create_refresh_token(refresh_payload)
    }


def get_user_from_jwt(token: str) -> Optional[dict]:
    """
    Ottiene informazioni utente da un token JWT.
    
    Args:
        token: Token JWT
    
    Returns:
        Dict con info utente o None se invalido
    """
    payload = verify_access_token(token)
    
    if not payload:
        return None
    
    # Verifica che l'utente sia attivo (non disabilitato)
    if not payload.get("attivo", False):
        raise HTTPException(
            status_code=401, 
            detail="Account disattivato. Contatta l'amministratore."
        )
    
    return {
        "user_id": int(payload["sub"]),
        "username": payload["username"],
        "is_admin": payload.get("is_admin", False)
    }


# =============================================================================
# Funzioni Utilità Sicurezza
# =============================================================================

def generate_csrf_token() -> str:
    """Genera token CSRF casuale."""
    return secrets.token_urlsafe(32)


def validate_csrf_token(expected: str, provided: str) -> bool:
    """Verifica se il token CSRF corrisponde."""
    return expected == provided


def is_safe_username(username: str) -> tuple[bool, Optional[str]]:
    """
    Verifica che un username sia sicuro.
    
    Returns:
        (valido, errore_opzionale)
    """
    if not username or len(username) < 3:
        return False, "Username troppo breve (minimo 3 caratteri)"
    
    if len(username) > 64:
        return False, "Username troppo lungo (massimo 64 caratteri)"
    
    # Permetti solo lettere, numeri e alcuni caratteri speciali
    import re
    pattern = r'^[A-Za-z0-9._-]+$'
    
    if not re.match(pattern, username):
        return False, "Username contiene caratteri non validi"
    
    # Controlla nomi comuni riservati
    reserved_names = {'admin', 'root', 'system', 'test'}
    if username.lower() in reserved_names:
        return False, "Nome utente riservato"
    
    return True, None


# =============================================================================
# Note Importanti per ZimaOS
# =============================================================================
"""
SICUREZZA JWT - CONFIGURAZIONE

1. SECRET_KEY deve essere unica e sicura (minimo 64 caratteri)
   Genera con: python generate_secret_key.py
   
2. Token di accesso: 30 minuti (sufficiente per sessioni interattive)
   
3. Refresh token: 7 giorni (per estendere sessione senza re-login)

4. Implementazione:
   - /api/admin/* richiedono JWT validi
   - Header: Authorization: Bearer <access_token>
   - Refresh token via POST /api/auth/refresh
   
5. Rotazione token:
   - Ogni refresh genera nuovo access_token
   - Vecchi access_token diventano invalidi (revocation)

"""


# =============================================================================
# Compatibilità con autenticazione a sessione
# =============================================================================

import time


def nuovo_token_csrf() -> str:
    return secrets.token_urlsafe(32)


def csrf_valido(expected: str | None, provided: str | None) -> bool:
    if not expected or not provided:
        return False
    return hmac.compare_digest(str(expected), str(provided))


def verifica_finta(password: str) -> None:
    # Verifica fittizia con costo PBKDF2 per utenti inesistenti.
    salt = bytes.fromhex("00112233445566778899aabbccddeeff")
    hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, 310000
    )


class LimiteTentativi:
    def __init__(self, massimo: int = 5, finestra: int = 300, blocco: int = 300):
        self.massimo = massimo
        self.finestra = finestra
        self.durata_blocco = blocco
        self.tentativi = {}
        self.blocchi = {}

    def bloccato(self, chiave: str) -> bool:
        ora = time.monotonic()
        if self.blocchi.get(chiave, 0) > ora:
            return True
        self.blocchi.pop(chiave, None)
        return False

    def registra_fallimento(self, chiave: str) -> None:
        ora = time.monotonic()
        elenco = [t for t in self.tentativi.get(chiave, []) if ora - t < self.finestra]
        elenco.append(ora)
        self.tentativi[chiave] = elenco
        if len(elenco) >= self.massimo:
            self.blocchi[chiave] = ora + self.durata_blocco
            self.tentativi.pop(chiave, None)

    def azzera(self, chiave: str) -> None:
        self.tentativi.pop(chiave, None)
        self.blocchi.pop(chiave, None)
