from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import sessionmaker

from .models import Base, Impostazioni


def _migra(engine) -> None:
    """Aggiunge le colonne introdotte dopo la prima versione (database già esistenti)."""
    insp = inspect(engine)
    if "righe" in insp.get_table_names():
        colonne = {c["name"] for c in insp.get_columns("righe")}
        if "tipologia_attivita" not in colonne:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE righe ADD COLUMN tipologia_attivita "
                                  "VARCHAR(100) NOT NULL DEFAULT ''"))
    if "impostazioni" in insp.get_table_names():
        colonne = {c["name"] for c in insp.get_columns("impostazioni")}
        nuove = {
            "smtp_host": "VARCHAR(255)",
            "smtp_port": "INTEGER",
            "smtp_security": "VARCHAR(20) NOT NULL DEFAULT 'ssl'",
            "smtp_username": "VARCHAR(254)",
            "smtp_from": "VARCHAR(254)",
            "smtp_password_encrypted": "VARCHAR(1000)",
        }
        with engine.begin() as conn:
            for nome, tipo in nuove.items():
                if nome not in colonne:
                    conn.execute(text(f"ALTER TABLE impostazioni ADD COLUMN {nome} {tipo}"))
    if "utenti" in insp.get_table_names():
        colonne = {c["name"] for c in insp.get_columns("utenti")}
        if "email" not in colonne:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE utenti ADD COLUMN email VARCHAR(254)"))
        with engine.begin() as conn:
            conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_utenti_email ON utenti (email)"))


def crea_session_factory(url: str, seed_zone: bool = True):
    kwargs = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _fk(dbapi_conn, _):
            dbapi_conn.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine)
    _migra(engine)
    Session = sessionmaker(engine, expire_on_commit=False)
    with Session() as s:
        if s.get(Impostazioni, 1) is None:
            s.add(Impostazioni(id=1))
            s.commit()
        if seed_zone:
            from .zone import carica_predefinito
            carica_predefinito(s)
    return Session
