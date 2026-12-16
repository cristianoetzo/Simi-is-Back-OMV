import logging

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from . import migrazioni
from .models import Base, Impostazioni


def _indice_email(engine) -> None:
    """Email uniche senza distinzione tra maiuscole e minuscole.

    Normalizza gli indirizzi (spazi, maiuscole, stringhe vuote) e crea l'indice unico su
    lower(email). Se nel database ci sono duplicati, li segnala nel log e avvia l'app
    senza indice invece di bloccarne l'avvio: vanno corretti dalla pagina Utenti.
    """
    log = logging.getLogger(__name__)
    with engine.begin() as conn:
        conn.execute(text("UPDATE utenti SET email = NULL WHERE trim(coalesce(email, '')) = ''"))
        duplicati = conn.execute(text(
            "SELECT lower(trim(email)) AS e, group_concat(username, ', ') FROM utenti "
            "WHERE email IS NOT NULL GROUP BY e HAVING count(*) > 1")).all()
        if duplicati:
            for indirizzo, utenti in duplicati:
                log.error("Email %s usata da più utenti (%s): indice unico non creato. "
                          "Correggi gli indirizzi dalla pagina Utenti.", indirizzo, utenti)
            return
        conn.execute(text("UPDATE utenti SET email = lower(trim(email)) "
                          "WHERE email IS NOT NULL AND email != lower(trim(email))"))
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_utenti_email_lower "
                          "ON utenti (lower(email))"))


def crea_session_factory(url: str, seed_zone: bool = True):
    kwargs = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _fk(dbapi_conn, _):
            dbapi_conn.execute("PRAGMA foreign_keys=ON")
    migrazioni.aggiorna(engine, Base.metadata)
    _indice_email(engine)
    Session = sessionmaker(engine, expire_on_commit=False)
    with Session() as s:
        if s.get(Impostazioni, 1) is None:
            s.add(Impostazioni(id=1))
            s.commit()
        if seed_zone:
            from .zone import carica_predefinito
            carica_predefinito(s)
    return Session
