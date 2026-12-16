"""Backup, esportazione e ripristino del database."""
import os
import sqlite3
import tempfile
import time
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import create_engine
from sqlalchemy.exc import DBAPIError

from .. import backup_service, config, migrazioni
from ..models import Base
from ..web import controlla_csrf, flash, get_db, render, solo_admin, vai

router = APIRouter()


def _versione_backup(conn) -> int | None:
    tabelle = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "schema_versione" not in tabelle:
        return None
    riga = conn.execute("SELECT versione FROM schema_versione").fetchone()
    return riga[0] if riga else None


# ------------------------------------------------------ backup database
def _percorso_database(request: Request) -> Path:
    engine = request.app.state.Session.kw["bind"]
    if engine.dialect.name != "sqlite":
        raise HTTPException(400, "Backup e ripristino sono disponibili solo con SQLite.")
    percorso = engine.url.database
    if not percorso or percorso == ":memory:":
        raise HTTPException(400, "Il database non è un file SQLite ripristinabile.")
    return Path(percorso).resolve()

@router.get("/backup-database")
def backup_database_pagina(request: Request, u=Depends(solo_admin)):
    return render(
        request, "backup_database.html", u,
        backups=backup_service.list_backups(config.data_dir()),
        backup_interval_hours=backup_service.backup_interval_hours(),
        backup_retention=backup_service.backup_retention(),
        cartella_backup=backup_service.backup_directory(config.data_dir()),
        backup_esterni=bool(os.environ.get("RIEPILOGHI_BACKUP_DIR", "").strip()),
    )

@router.post("/backup-database/crea")
def crea_backup_manuale(request: Request, csrf: str = Form(""),
                        u=Depends(solo_admin)):
    controlla_csrf(request, csrf)
    try:
        percorso = _percorso_database(request)
        creato = backup_service.create_sqlite_backup(
            percorso, config.data_dir(), "manuale")
        flash(request, f"Backup creato e verificato: {creato.name}")
    except (OSError, sqlite3.DatabaseError, ValueError) as ex:
        flash(request, f"Creazione backup non riuscita: {ex}", "errore")
    return vai("/backup-database")

@router.get("/backup-database/scarica/{nome}")
def scarica_backup(nome: str, u=Depends(solo_admin)):
    try:
        percorso = backup_service.get_backup_path(
            backup_service.backup_directory(config.data_dir()), nome)
    except (OSError, ValueError):
        raise HTTPException(404, "Backup non trovato.")
    return FileResponse(percorso, filename=percorso.name,
                        media_type="application/vnd.sqlite3")

@router.get("/backup-database/esporta")
def backup_database(request: Request, u=Depends(solo_admin)):
    percorso = _percorso_database(request)
    if not percorso.is_file():
        raise HTTPException(404, "File database non trovato.")
    sorgente = sqlite3.connect(f"file:{percorso}?mode=ro", uri=True, timeout=30)
    destinazione = sqlite3.connect(":memory:")
    try:
        sorgente.backup(destinazione)
        contenuto = destinazione.serialize()
    finally:
        destinazione.close()
        sorgente.close()
    nome = f"Simi-is-Back_{datetime.now():%Y%m%d_%H%M%S}.db"
    return Response(contenuto, media_type="application/vnd.sqlite3",
                    headers={"Content-Disposition": f'attachment; filename="{nome}"'})

@router.post("/backup-database/ripristina")
def ripristina_database(request: Request, file: UploadFile = File(...),
                        conferma: str = Form(""), csrf: str = Form(""),
                        u=Depends(solo_admin), db=Depends(get_db)):
    controlla_csrf(request, csrf)
    if conferma != "RIPRISTINA":
        flash(request, "Per confermare, scrivi RIPRISTINA nell'apposito campo.", "errore")
        return vai("/backup-database")
    nome = (file.filename or "").lower()
    if not nome.endswith((".db", ".sqlite", ".sqlite3")):
        flash(request, "Seleziona un file database .db, .sqlite o .sqlite3.", "errore")
        return vai("/backup-database")
    contenuto = file.file.read(100 * 1024 * 1024 + 1)
    if not contenuto or len(contenuto) > 100 * 1024 * 1024:
        flash(request, "File vuoto o troppo grande (massimo 100 MB).", "errore")
        return vai("/backup-database")

    percorso = _percorso_database(request)
    percorso.parent.mkdir(parents=True, exist_ok=True)
    bloccato = False
    fd, temporaneo = tempfile.mkstemp(prefix=".ripristino-", suffix=".db",
                                       dir=str(percorso.parent))
    os.close(fd)
    try:
        with open(temporaneo, "wb") as f:
            f.write(contenuto)
        controllo = sqlite3.connect(temporaneo)
        try:
            esito = controllo.execute("PRAGMA integrity_check").fetchone()
            if not esito or esito[0] != "ok":
                raise ValueError("Il controllo di integrità SQLite non è riuscito.")
            versione_db = _versione_backup(controllo)
            if versione_db is not None and versione_db > migrazioni.VERSIONE_ATTUALE:
                raise ValueError("Il backup viene da una versione più recente dell'app.")
            if "utenti" not in {r[0] for r in controllo.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}:
                raise ValueError("Database non compatibile: mancano tabelle obbligatorie.")
        finally:
            controllo.close()
        # Un backup di una versione precedente viene aggiornato prima dei controlli.
        motore = create_engine(f"sqlite:///{temporaneo}")
        try:
            migrazioni.aggiorna(motore, Base.metadata, copia=False)
        finally:
            motore.dispose()
        controllo = sqlite3.connect(temporaneo)
        try:
            tabelle = {r[0] for r in controllo.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if set(Base.metadata.tables) - tabelle:
                raise ValueError("Database non compatibile: mancano tabelle obbligatorie.")
            for tabella, modello in Base.metadata.tables.items():
                colonne = {r[1] for r in controllo.execute(f'PRAGMA table_info("{tabella}")')}
                richieste = {c.name for c in modello.columns}
                if not richieste.issubset(colonne):
                    raise ValueError(f"Database non compatibile: tabella {tabella} incompleta.")
            if controllo.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("Il database contiene riferimenti interni non validi.")
            admin = controllo.execute(
                "SELECT COUNT(*) FROM utenti WHERE is_admin = 1 AND attivo = 1").fetchone()[0]
            if not admin:
                raise ValueError("Il database non contiene un amministratore attivo.")
        finally:
            controllo.close()

        # Blocca le nuove richieste e attende (max 30 s) che finiscano quelle in corso.
        stato = request.app.state.attivita
        with stato["lock"]:
            if stato["ripristino"]:
                raise ValueError("C'è già un ripristino in corso.")
            stato["ripristino"] = True
        bloccato = True
        scadenza = time.monotonic() + 30
        while time.monotonic() < scadenza:
            with stato["lock"]:
                if stato["in_corso"] <= 1:      # solo questa richiesta
                    break
            time.sleep(0.1)
        else:
            raise ValueError("Ci sono ancora operazioni in corso: riprova tra poco.")
        # Prima di sostituire il database, salva automaticamente lo stato corrente.
        backup_service.create_sqlite_backup(
            percorso, config.data_dir(), "pre-ripristino")
        db.rollback()
        db.close()
        engine = request.app.state.Session.kw["bind"]
        engine.dispose()
        for suffisso in ("-wal", "-shm"):
            sidecar = Path(str(percorso) + suffisso)
            if sidecar.exists():
                sidecar.unlink()
        os.replace(temporaneo, percorso)
        temporaneo = ""
        request.session.clear()
        request.session["flash"] = [["ok", "Database ripristinato. Accedi con le credenziali presenti nel database importato."]]
        return vai("/login")
    except (sqlite3.DatabaseError, OSError, ValueError, RuntimeError, DBAPIError) as ex:
        flash(request, f"Ripristino non eseguito: {ex}", "errore")
        return vai("/backup-database")
    finally:
        if bloccato:
            with request.app.state.attivita["lock"]:
                request.app.state.attivita["ripristino"] = False
        if temporaneo and os.path.exists(temporaneo):
            os.unlink(temporaneo)
