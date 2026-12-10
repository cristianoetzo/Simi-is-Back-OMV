"""Configurazione centralizzata usando Pydantic Settings."""
import logging
from datetime import timedelta
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Classi di configurazione dell'applicazione.

    Carica le variabili d'ambiente da .env o direttamente dal sistema operativo.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",  # Ignora variabili non definite
    )

    # =============================================================================
    # Database Configuration
    # =============================================================================
    db_url: str = "sqlite:///data/riepiloghi.db"
    
    # =============================================================================
    # Data Directory
    # =============================================================================
    data_dir: Path = Path("./data")
    
    def get_data_path(self) -> Path:
        """Assicura che la directory dati esista."""
        path = self.data_dir
        path.mkdir(parents=True, exist_ok=True)
        return path

    # =============================================================================
    # Security Configuration
    # =============================================================================
    secret_key: str
    max_login_attempts: int = 5
    login_block_window: int = 900  # 15 minuti in secondi
    
    def get_jwt_access_expire(self) -> timedelta:
        """Durata del token di accesso."""
        return timedelta(seconds=self._get_int("jwt_access_token_expire_seconds", 86400))

    def get_jwt_refresh_expire(self) -> timedelta:
        """Durata del token di refresh."""
        return timedelta(seconds=self._get_int("jwt_refresh_token_expire_seconds", 604800))

    # =============================================================================
    # Redis Configuration (for rate limiting and caching)
    # =============================================================================
    redis_url: str | None = None
    
    def is_redis_enabled(self) -> bool:
        """Verifica se Redis è abilitato."""
        return self.redis_url is not None and len(self.redis_url.strip()) > 0

    cache_ttl: int = 300  # 5 minuti in secondi

    # =============================================================================
    # JWT Configuration
    # =============================================================================
    jwt_access_token_expire_seconds: int = 86400  # 24 ore
    jwt_refresh_token_expire_seconds: int = 604800  # 7 giorni

    # =============================================================================
    # Application Settings
    # =============================================================================
    debug: bool = True
    max_rows: int = 5000
    max_pdf_pages: int = 500

    # =============================================================================
    # CORS Configuration
    # =============================================================================
    cors_origins: str = ""

    def get_cors_allow_origins(self) -> list[str]:
        """Restituisce la lista di origini consentite per CORS."""
        if not self.cors_origins.strip():
            return ["*"]  # Disabilitato se vuoto
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    # =============================================================================
    # Logging Configuration
    # =============================================================================
    log_level: str = "INFO"
    log_file: Path | None = None
    
    def get_log_path(self) -> Path:
        """Assicura che la directory log esista."""
        path = self.log_file or Path("./logs/riepiloghi.log")
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    # =============================================================================
    # Helper Methods
    # =============================================================================
    def _get_int(self, key: str, default: int) -> int:
        """Helper per ottenere valori interi da variabili d'ambiente."""
        try:
            value = getattr(self, key.replace("_", "_").lower(), None)
            if isinstance(value, (int, float)):
                return int(value)
            # Fallback a default se non trovato o non numerico
            return default
        except (ValueError, TypeError):
            return default

    def get_secret_key(self) -> str:
        """Restituisce la chiave segreta."""
        if not self.secret_key or len(self.secret_key.strip()) < 32:
            # Genera una nuova se non impostata o troppo corta
            import secrets
            key = secrets.token_urlsafe(32)
            Path(self.get_data_path() / "secret.key").write_text(key)
            return key
        return self.secret_key


# =============================================================================
# Logging Setup
# =============================================================================
def setup_logging(settings: Settings) -> None:
    """Configura il logging dell'applicazione."""
    log_level = getattr(logging, settings.log_level.upper(), logging.INFO)

    # Formatter
    formatter = logging.Formatter(
        "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )

    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setLevel(log_level)
    console_handler.setFormatter(formatter)

    # File handler (se configurato)
    file_handler = None
    if settings.log_file:
        try:
            file_handler = logging.FileHandler(settings.get_log_path())
            file_handler.setLevel(log_level)
            file_handler.setFormatter(formatter)
        except Exception as e:
            print(f"Errore nella configurazione del log file: {e}")

    # Root logger
    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)
    root_logger.addHandler(console_handler)
    
    if file_handler:
        root_logger.addHandler(file_handler)


# =============================================================================
# Singleton Settings Instance
# =============================================================================
_settings_instance: Settings | None = None


def get_settings() -> Settings:
    """Restituisce l'istanza singleton di Settings.

    Carica le variabili d'ambiente al primo chiamata.
    """
    global _settings_instance
    if _settings_instance is None:
        _settings_instance = Settings()
    
    # Setup logging dopo aver caricato i settings
    setup_logging(_settings_instance)
    
    return _settings_instance


# =============================================================================
# Convenience Functions
# =============================================================================
def get_data_path() -> Path:
    """Restituisce il path della directory dati."""
    return get_settings().get_data_path()


def get_secret_key() -> str:
    """Restituisce la chiave segreta."""
    return get_settings().get_secret_key()
