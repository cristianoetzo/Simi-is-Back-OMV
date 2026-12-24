"""Configurazione tramite variabili d'ambiente."""
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    d = Path(os.environ.get("RIEPILOGHI_DATA", BASE_DIR / "data"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_url() -> str:
    return os.environ.get("RIEPILOGHI_DB") or f"sqlite:///{data_dir() / 'riepiloghi.db'}"


def secret_key() -> str:
    """Chiave per firmare i cookie di sessione.

    Si può impostare con RIEPILOGHI_SECRET; altrimenti ne viene generata una
    casuale e salvata (permessi 600) in data/secret.key.
    """
    env = os.environ.get("RIEPILOGHI_SECRET")
    if env:
        return env
    f = data_dir() / "secret.key"
    if not f.exists():
        f.write_text(secrets.token_urlsafe(48))
        try:
            f.chmod(0o600)
        except OSError:
            pass
    return f.read_text().strip()


def https_only() -> bool:
    """Metti RIEPILOGHI_HTTPS_ONLY=1 quando il sito è servito via HTTPS."""
    return os.environ.get("RIEPILOGHI_HTTPS_ONLY", "0").lower() in ("1", "true", "si", "yes")


def max_pdf_bytes() -> int:
    return int(os.environ.get("RIEPILOGHI_MAX_PDF_MB", "10")) * 1024 * 1024


def max_upload_bytes() -> int:
    return int(os.environ.get("RIEPILOGHI_MAX_UPLOAD_MB", "25")) * 1024 * 1024


TIPI_LOGO = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
             ".webp": "image/webp"}


def percorso_logo(estensione: str) -> Path:
    return data_dir() / f"logo_aziendale{estensione}"


def logo_aziendale() -> Path | None:
    """Il logo caricato in Impostazioni, se c'è."""
    return next((p for p in map(percorso_logo, TIPI_LOGO) if p.is_file()), None)
