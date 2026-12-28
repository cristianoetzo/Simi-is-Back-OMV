"""Migrazioni dello schema, numerate e registrate nel database.

La tabella `schema_versione` contiene il numero dell'ultima migrazione applicata.
- Database nuovo: le tabelle si creano dai modelli e la versione parte dall'ultima.
- Database esistente senza versione (installazioni fino alla 1.1): si parte da 0 e
  si applicano tutte le migrazioni, che controllano lo stato prima di agire.
- Ogni migrazione gira in una transazione: se fallisce, il database resta com'era.

Per aggiungere una migrazione: scrivi una funzione `(conn) -> None` e aggiungila in
fondo a MIGRAZIONI. Non modificare mai quelle già rilasciate.
"""
import logging

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

log = logging.getLogger(__name__)


def _colonne(conn: Connection, tabella: str) -> set[str]:
    return {c["name"] for c in inspect(conn).get_columns(tabella)}


def _tabelle(conn: Connection) -> set[str]:
    return set(inspect(conn).get_table_names())


# ------------------------------------------------------------------ migrazioni
def m001_colonne_storiche(conn: Connection) -> None:
    """Colonne aggiunte prima del versionamento (ex db._migra)."""
    if "tipologia_attivita" not in _colonne(conn, "righe"):
        conn.execute(text("ALTER TABLE righe ADD COLUMN tipologia_attivita "
                          "VARCHAR(100) NOT NULL DEFAULT ''"))
    colonne = _colonne(conn, "impostazioni")
    for nome, tipo in {
        "smtp_host": "VARCHAR(255)", "smtp_port": "INTEGER",
        "smtp_security": "VARCHAR(20) NOT NULL DEFAULT 'ssl'",
        "smtp_username": "VARCHAR(254)", "smtp_from": "VARCHAR(254)",
        "smtp_password_encrypted": "VARCHAR(1000)",
    }.items():
        if nome not in colonne:
            conn.execute(text(f"ALTER TABLE impostazioni ADD COLUMN {nome} {tipo}"))
    if "email" not in _colonne(conn, "utenti"):
        conn.execute(text("ALTER TABLE utenti ADD COLUMN email VARCHAR(254)"))


def m002_tariffe_in_centesimi(conn: Connection) -> None:
    """Tariffe da euro (float) a centesimi interi, in mesi e impostazioni."""
    for tabella in ("mesi", "impostazioni"):
        colonne = _colonne(conn, tabella)
        for nome in ("tariffa_giornaliera", "tariffa_ca_or", "tariffa_ss_nu"):
            if f"{nome}_cent" in colonne:
                continue
            conn.execute(text(f"ALTER TABLE {tabella} ADD COLUMN {nome}_cent INTEGER"))
            conn.execute(text(f"UPDATE {tabella} SET {nome}_cent = "
                              f"CAST(round({nome} * 100) AS INTEGER)"))
            conn.execute(text(f"ALTER TABLE {tabella} DROP COLUMN {nome}"))


def m003_gruppi_per_nome_normalizzato(conn: Connection) -> None:
    """Membri dei gruppi collegati per nome normalizzato, con cancellazione a cascata."""
    from .calcolo import norm_comune
    if "collaboratore_norm" in _colonne(conn, "gruppi_membri"):
        return
    righe = conn.execute(text(
        "SELECT gruppo_id, collaboratore FROM gruppi_membri ORDER BY id")).all()
    conn.execute(text("ALTER TABLE gruppi_membri RENAME TO gruppi_membri_vecchia"))
    conn.execute(text("DROP INDEX IF EXISTS ix_gruppi_membri_gruppo_id"))
    conn.execute(text("""
        CREATE TABLE gruppi_membri (
            id INTEGER NOT NULL PRIMARY KEY,
            gruppo_id INTEGER NOT NULL REFERENCES gruppi (id) ON DELETE CASCADE,
            collaboratore VARCHAR(200) NOT NULL,
            collaboratore_norm VARCHAR(200) NOT NULL,
            CONSTRAINT uq_gruppi_membri_norm UNIQUE (gruppo_id, collaboratore_norm)
        )"""))
    conn.execute(text("CREATE INDEX ix_gruppi_membri_gruppo_id ON gruppi_membri (gruppo_id)"))
    conn.execute(text("CREATE INDEX ix_gruppi_membri_collaboratore_norm "
                      "ON gruppi_membri (collaboratore_norm)"))
    visti = set()
    for gruppo_id, nome in righe:
        chiave = (gruppo_id, norm_comune(nome))
        if chiave in visti:         # due grafie dello stesso lavoratore: ne resta una
            continue
        visti.add(chiave)
        conn.execute(text("INSERT INTO gruppi_membri (gruppo_id, collaboratore, collaboratore_norm) "
                          "VALUES (:g, :c, :n)"), {"g": gruppo_id, "c": nome, "n": chiave[1]})
    conn.execute(text("DROP TABLE gruppi_membri_vecchia"))


def m004_note_spese(conn: Connection) -> None:
    """Tabelle delle note spese mensili."""
    if "spese_mesi" in _tabelle(conn):
        return
    conn.execute(text("""
        CREATE TABLE spese_mesi (
            id INTEGER NOT NULL PRIMARY KEY,
            anno INTEGER NOT NULL,
            mese INTEGER NOT NULL,
            ditta VARCHAR(200) NOT NULL,
            nome_file VARCHAR(255) NOT NULL,
            caricato_da VARCHAR(64) NOT NULL,
            caricato_il DATETIME NOT NULL,
            UNIQUE (anno, mese)
        )"""))
    conn.execute(text("""
        CREATE TABLE spese_voci (
            id INTEGER NOT NULL PRIMARY KEY,
            spese_mese_id INTEGER NOT NULL REFERENCES spese_mesi (id) ON DELETE CASCADE,
            dipendente VARCHAR(200) NOT NULL,
            dipendente_norm VARCHAR(200) NOT NULL,
            matricola VARCHAR(30) NOT NULL,
            tipo VARCHAR(20) NOT NULL,
            categoria VARCHAR(100) NOT NULL,
            descrizione VARCHAR(300) NOT NULL,
            viaggio VARCHAR(300) NOT NULL,
            data DATE NOT NULL,
            km FLOAT,
            costo_cent INTEGER NOT NULL,
            rimborsabile_cent INTEGER NOT NULL
        )"""))
    conn.execute(text("CREATE INDEX ix_spese_voci_spese_mese_id ON spese_voci (spese_mese_id)"))
    conn.execute(text("CREATE INDEX ix_spese_voci_dipendente_norm ON spese_voci (dipendente_norm)"))


def m005_formazione_retribuita(conn: Connection) -> None:
    """Spunta «Formazione ricevuta retribuita», attiva anche per i mesi già caricati."""
    for tabella in ("mesi", "impostazioni"):
        if "includi_formazione" not in _colonne(conn, tabella):
            conn.execute(text(f"ALTER TABLE {tabella} ADD COLUMN includi_formazione "
                              "BOOLEAN NOT NULL DEFAULT 1"))


def m006_etichette(conn: Connection) -> None:
    """Testi dell'interfaccia modificati dagli amministratori."""
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS etichette (
            id INTEGER NOT NULL PRIMARY KEY,
            originale VARCHAR(1000) NOT NULL UNIQUE,
            testo VARCHAR(1000) NOT NULL
        )"""))


MIGRAZIONI = [
    (1, m001_colonne_storiche),
    (2, m002_tariffe_in_centesimi),
    (3, m003_gruppi_per_nome_normalizzato),
    (4, m004_note_spese),
    (5, m005_formazione_retribuita),
    (6, m006_etichette),
]
VERSIONE_ATTUALE = MIGRAZIONI[-1][0]


# ------------------------------------------------------------------- esecuzione
def _copia_di_sicurezza(engine: Engine) -> None:
    """Backup verificato prima di migrare: con SQLite le modifiche di schema non sono
    sempre annullabili, quindi in caso di problemi si riparte da questa copia."""
    database = engine.url.database
    if engine.dialect.name != "sqlite" or not database or database == ":memory:":
        return
    from pathlib import Path

    from . import backup_service, config
    copia = backup_service.create_sqlite_backup(Path(database), config.data_dir(), "pre-migrazione")
    log.info("Copia di sicurezza prima delle migrazioni: %s", copia)


def versione(conn: Connection) -> int | None:
    if "schema_versione" not in _tabelle(conn):
        return None
    return conn.execute(text("SELECT versione FROM schema_versione")).scalar()


def _imposta_versione(conn: Connection, numero: int) -> None:
    conn.execute(text("CREATE TABLE IF NOT EXISTS schema_versione "
                      "(versione INTEGER NOT NULL)"))
    conn.execute(text("DELETE FROM schema_versione"))
    conn.execute(text("INSERT INTO schema_versione (versione) VALUES (:v)"), {"v": numero})


def aggiorna(engine: Engine, metadata, copia: bool = True) -> int:
    """Porta il database all'ultima versione. Restituisce il numero di migrazioni applicate."""
    with engine.connect() as conn:
        attuale = versione(conn)
        nuovo = attuale is None and "utenti" not in _tabelle(conn)
    if nuovo:
        metadata.create_all(engine)
        with engine.begin() as conn:
            _imposta_versione(conn, VERSIONE_ATTUALE)
        return 0
    attuale = attuale or 0
    if attuale > VERSIONE_ATTUALE:
        raise RuntimeError(f"Il database è alla versione {attuale}, più recente di questa app "
                           f"({VERSIONE_ATTUALE}): aggiorna l'applicazione.")
    da_applicare = [(n, f) for n, f in MIGRAZIONI if n > attuale]
    if da_applicare and copia:
        _copia_di_sicurezza(engine)
    for numero, funzione in da_applicare:
        log.info("Migrazione %03d: %s", numero, (funzione.__doc__ or funzione.__name__).strip())
        with engine.connect() as conn:
            if engine.dialect.name == "sqlite":
                # Le ricostruzioni di tabella richiedono le chiavi esterne sospese.
                conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
                conn.commit()
            with conn.begin():
                funzione(conn)
                _imposta_versione(conn, numero)
            if engine.dialect.name == "sqlite":
                problemi = conn.exec_driver_sql("PRAGMA foreign_key_check").all()
                conn.exec_driver_sql("PRAGMA foreign_keys=ON")
                conn.commit()
                if problemi:
                    raise RuntimeError(f"Migrazione {numero}: riferimenti non validi {problemi[:5]}")
    applicate = len(da_applicare)
    metadata.create_all(engine)         # eventuali tabelle nuove
    return applicate
