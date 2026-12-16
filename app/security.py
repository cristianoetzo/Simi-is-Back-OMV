"""Sicurezza: hash delle password, CSRF, limiti ai tentativi e impronta di sessione."""
import hashlib
import hmac
import secrets
import time
from typing import Optional

# Salt fisso dei vecchi hash SHA-256. Serve solo a verificarli: al primo accesso
# riuscito l'hash viene convertito in PBKDF2 (vedi login in main.py).
LEGACY_PASSWORD_SECRET = "cambia_questa_secret_key_con_un_valore_unico_e_sicuro_dopo_il_primo_avvio"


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


def impronta_sessione(password_hash: str) -> str:
    """Impronta salvata nel cookie di sessione al login.

    Deriva dall'hash della password: quando la password cambia, l'impronta non
    corrisponde più e tutte le sessioni aperte con la vecchia password scadono.
    """
    return hashlib.sha256(("sessione|" + password_hash).encode("utf-8")).hexdigest()[:32]


def hash_da_aggiornare(password_hash: str) -> bool:
    return not password_hash.startswith("pbkdf2_sha256$")
