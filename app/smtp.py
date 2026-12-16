"""Configurazione SMTP unica e cifratura della password SMTP.

Ordine di priorità della configurazione:
1. quella salvata in Impostazioni (pagina web), se completa;
2. le variabili d'ambiente RIEPILOGHI_SMTP_* (compatibilità con le installazioni esistenti).

La password salvata nel database è cifrata con una chiave dedicata:
RIEPILOGHI_SMTP_KEY (chiave Fernet) oppure data/smtp.key, generata al primo uso.
Le password cifrate con la vecchia chiave (derivata da secret.key) restano leggibili
e vengono ricifrate con la chiave nuova all'avvio.
"""
import base64
import hashlib
import logging
import os
from dataclasses import dataclass

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from . import config
from .email_reports import invia_email_smtp

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ConfigSMTP:
    host: str
    port: int
    sicurezza: str
    username: str
    password: str
    mittente: str
    origine: str  # "impostazioni" oppure "ambiente"


# ------------------------------------------------------------------ cifratura
def _chiave_dedicata() -> bytes:
    env = os.environ.get("RIEPILOGHI_SMTP_KEY", "").strip()
    if env:
        return env.encode("ascii")
    f = config.data_dir() / "smtp.key"
    if not f.exists():
        f.write_text(Fernet.generate_key().decode("ascii"))
        try:
            f.chmod(0o600)
        except OSError:
            pass
    return f.read_text().strip().encode("ascii")


def _chiave_legacy() -> bytes:
    return base64.urlsafe_b64encode(hashlib.sha256(config.secret_key().encode("utf-8")).digest())


def _fernet() -> MultiFernet:
    # La prima chiave cifra; tutte decifrano.
    return MultiFernet([Fernet(_chiave_dedicata()), Fernet(_chiave_legacy())])


def cifra(password: str) -> str:
    return _fernet().encrypt(password.encode("utf-8")).decode("ascii")


def decifra(valore: str) -> str:
    return _fernet().decrypt(valore.encode("ascii")).decode("utf-8")


def ricifra(valore: str) -> str:
    """Ricifra con la chiave dedicata un valore cifrato con una chiave precedente."""
    return _fernet().rotate(valore.encode("ascii")).decode("ascii")


def migra_password_salvata(Session) -> None:
    """All'avvio porta la password SMTP salvata sulla chiave dedicata."""
    from .models import Impostazioni
    with Session() as db:
        imp = db.get(Impostazioni, 1)
        if imp is None or not imp.smtp_password_encrypted:
            return
        try:
            Fernet(_chiave_dedicata()).decrypt(imp.smtp_password_encrypted.encode("ascii"))
            return                                    # già sulla chiave nuova
        except InvalidToken:
            pass
        try:
            imp.smtp_password_encrypted = ricifra(imp.smtp_password_encrypted)
            db.commit()
            log.info("Password SMTP ricifrata con la chiave dedicata.")
        except InvalidToken:
            log.warning("Password SMTP salvata non leggibile: reinseriscila in Impostazioni.")


# ------------------------------------------------------------- configurazione
def configurazione(db) -> ConfigSMTP | None:
    """Configurazione SMTP da usare, o None se non è configurato nulla di completo."""
    from .models import Impostazioni
    imp = db.get(Impostazioni, 1)
    if imp is not None and all((imp.smtp_host, imp.smtp_port, imp.smtp_username,
                                imp.smtp_from, imp.smtp_password_encrypted)):
        try:
            return ConfigSMTP(imp.smtp_host, int(imp.smtp_port), imp.smtp_security or "ssl",
                              imp.smtp_username, decifra(imp.smtp_password_encrypted),
                              imp.smtp_from, "impostazioni")
        except InvalidToken:
            log.warning("Password SMTP in Impostazioni non leggibile: uso le variabili d'ambiente.")

    host = os.environ.get("RIEPILOGHI_SMTP_HOST", "").strip()
    username = os.environ.get("RIEPILOGHI_SMTP_USER", "").strip()
    password = os.environ.get("RIEPILOGHI_SMTP_PASSWORD", "")
    mittente = os.environ.get("RIEPILOGHI_SMTP_FROM", username).strip()
    sicurezza = os.environ.get("RIEPILOGHI_SMTP_SECURITY", "ssl").strip().lower()
    try:
        porta = int(os.environ.get("RIEPILOGHI_SMTP_PORT", "465"))
    except ValueError:
        return None
    if all((host, username, password, mittente)):
        return ConfigSMTP(host, porta, sicurezza, username, password, mittente, "ambiente")
    return None


def invia(cfg: ConfigSMTP, destinatari: list[str], oggetto: str, testo: str) -> None:
    invia_email_smtp(host=cfg.host, port=cfg.port, sicurezza=cfg.sicurezza,
                     username=cfg.username, password=cfg.password, mittente=cfg.mittente,
                     destinatari=destinatari, oggetto=oggetto, testo=testo)
