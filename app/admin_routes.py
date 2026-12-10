"""Endpoint amministrativi per gestione utenti, gruppi e backup database."""

import json
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, Request
from sqlalchemy import select

from .db import SessionLocal, engine, Base
from .models import Mese, Utente, Gruppo, Comune
from .security import controlla_password_nuova, hash_password
from .middleware import JWTAuthMiddleware


# =============================================================================
# Protezione JWT per tutti gli endpoint admin
# =============================================================================

def require_jwt(request: Request):
    """
    Verifica che la richiesta abbia un token JWT valido.
    
    Deve essere chiamato prima di ogni endpoint amministrativo.
    """
    auth_header = request.headers.get("Authorization", "")
    
    if not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=401, 
            detail="Manca header Authorization. Formato: Bearer <token>"
        )
    
    token = auth_header.split(" ")[1]
    
    # Verifica token (deve essere implementato in security.py)
    from .security import get_user_from_jwt
    
    user_info = get_user_from_jwt(token)
    
    if not user_info:
        raise HTTPException(
            status_code=401, 
            detail="Token JWT non valido o scaduto. Esegui login per ottenere un nuovo token."
        )
    
    # Salva informazioni utente nella request per uso successivo
    request.state.current_user = user_info
    
    return user_info


# =============================================================================
# Gestione Utenti
# =============================================================================

@router.get("/utenti", summary="Elenco tutti gli utenti")
async def elenca_utenti(request: Request, db=Depends(get_db_session)):
    """Restituisce la lista di tutti gli utenti."""
    
    # Verifica JWT
    require_jwt(request)
    
    stmt = select(Utente)
    utenti = db.scalars(stmt).all()
    
    return {
        "utenti": [
            {
                "id": u.id,
                "username": u.username,
                "is_admin": u.is_admin,
                "attivo": u.attivo,
                "creato_il": u.creato_il.isoformat() if u.creato_il else None
            }
            for u in utenti
        ]
    }


@router.post("/utenti", summary="Crea un nuovo utente")
async def crea_utente(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    is_admin: bool = Form(False),
    attivo: bool = Form(True),
    db=Depends(get_db_session)
):
    """Crea un nuovo utente."""
    
    # Verifica JWT e che sia admin per creare altri utenti
    require_jwt(request)
    if not request.state.current_user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Solo amministratori possono creare utenti")
    
    # Verifica se username esiste già
    existing = db.scalar(select(Utente).where(Utente.username == username))
    if existing:
        raise HTTPException(status_code=400, detail="Username già esistente")
    
    # Validazione password
    errore = controlla_password_nuova(password)
    if errore:
        raise HTTPException(status_code=400, detail=errore)
    
    # Crea utente
    new_user = Utente(
        username=username,
        password_hash=hash_password(password),
        is_admin=is_admin,
        attivo=attivo
    )
    db.add(new_user)
    db.commit()
    
    return {
        "success": True,
        "message": f"Utente '{username}' creato con successo",
        "user_id": new_user.id
    }


@router.put("/utenti/{utente_id}", summary="Aggiorna un utente")
async def aggiorna_utente(
    request: Request,
    utente_id: int,
    username: str = Form(""),
    is_admin: bool = Form(None),
    attivo: bool = Form(None),
    new_password: str = Form(""),
    db=Depends(get_db_session)
):
    """Aggiorna le informazioni di un utente."""
    
    # Verifica JWT
    require_jwt(request)
    
    stmt = select(Utente).where(Utente.id == utente_id)
    utente = db.scalar(stmt)
    
    if not utente:
        raise HTTPException(status_code=404, detail="Utente non trovato")
    
    # Controllo permessi: admin può modificare tutti, utenti solo se stessi
    current_user_is_admin = request.state.current_user.get("is_admin", False)
    if not current_user_is_admin and utente_id != request.state.current_user.get("user_id"):
        raise HTTPException(status_code=403, detail="Non hai permessi per modificare questo utente")
    
    # Aggiorna campi
    if username and username.strip():
        # Verifica che il nuovo username sia unico
        existing = db.scalar(select(Utente).where(
            Utente.username == username.strip() & 
            Utente.id != utente_id
        ))
        if existing:
            raise HTTPException(status_code=400, detail="Username già esistente")
        utente.username = username.strip()
    
    if is_admin is not None:
        utente.is_admin = is_admin
    
    if attivo is not None:
        utente.attivo = attivo
    
    # Aggiorna password se fornita
    if new_password and len(new_password) >= 10:
        utente.password_hash = hash_password(new_password)
    
    db.commit()
    
    return {
        "success": True,
        "message": f"Utente '{utente.username}' aggiornato con successo",
        "user_id": utente.id
    }


@router.delete("/utenti/{utente_id}", summary="Elimina un utente")
async def elimina_utente(request: Request, utente_id: int, db=Depends(get_db_session)):
    """Elimina un utente dal sistema."""
    
    # Verifica JWT e che sia admin per eliminare utenti
    require_jwt(request)
    if not request.state.current_user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Solo amministratori possono eliminare utenti")
    
    stmt = select(Utente).where(Utente.id == utente_id)
    utente = db.scalar(stmt)
    
    if not utente:
        raise HTTPException(status_code=404, detail="Utente non trovato")
    
    # Non permettere l'eliminazione dell'ultimo utente o di se stessi (se non admin)
    count = db.scalar(select(Utente).where(Utente.attivo == True)).rowcount
    if count <= 1:
        raise HTTPException(status_code=400, detail="Non è possibile eliminare l'ultimo utente")
    
    # Admin può eliminare se stesso solo se ci sono altri utenti attivi
    current_user_id = request.state.current_user.get("user_id")
    if utente_id == current_user_id and count <= 1:
        raise HTTPException(status_code=400, detail="Non puoi eliminare l'ultimo utente attivo")
    
    db.delete(utente)
    db.commit()
    
    return {
        "success": True,
        "message": f"Utente '{utente.username}' eliminato con successo",
        "user_id": utente.id
    }


# =============================================================================
# Gestione Gruppi
# =============================================================================

@router.get("/gruppi", summary="Elenco tutti i gruppi")
async def elenca_gruppi(request: Request, db=Depends(get_db_session)):
    """Restituisce la lista di tutti i gruppi e i loro membri."""
    
    # Verifica JWT (qualsiasi utente può vedere i gruppi)
    require_jwt(request)
    
    stmt = select(Gruppo)
    gruppi = db.scalars(stmt).all()
    
    result = []
    for gruppo in gruppi:
        # Ottieni i membri del gruppo
        membri_stmt = select(Utente).where(
            Utente.username.in_(gruppo.membri) & 
            Utente.attivo == True
        )
        membri_attivi = [u.username for u in db.scalars(membri_stmt).all()]
        
        result.append({
            "id": gruppo.id,
            "nome": gruppo.nome,
            "membri_totali": len(gruppo.membri),
            "membri_attivi": membri_attivi,
            "creato_il": gruppo.creato_il.isoformat() if gruppo.creato_il else None
        })
    
    return {"gruppi": result}


@router.post("/gruppi", summary="Crea un nuovo gruppo")
async def crea_gruppo(
    request: Request,
    nome: str = Form(...),
    db=Depends(get_db_session)
):
    """Crea un nuovo gruppo."""
    
    # Verifica JWT (qualsiasi utente può creare gruppi)
    require_jwt(request)
    
    # Verifica se il nome esiste già
    existing = db.scalar(select(Gruppo).where(Gruppo.nome == nome))
    if existing:
        raise HTTPException(status_code=400, detail="Nome gruppo già esistente")
    
    new_gruppo = Gruppo(nome=nome)
    db.add(new_gruppo)
    db.commit()
    
    return {
        "success": True,
        "message": f"Gruppo '{nome}' creato con successo",
        "gruppo_id": new_gruppo.id
    }


# =============================================================================
# Backup Database
# =============================================================================

@router.get("/backup/export", summary="Esporta database completo")
async def esporta_database(request: Request, db=Depends(get_db_session)):
    """
    Esporta l'intero database in formato JSON.
    
    Include: utenti, impostazioni, mesi con righe, gruppi con membri, comuni.
    """
    
    # Verifica JWT (qualsiasi utente può esportare)
    require_jwt(request)
    
    from .db_backup import export_database
    
    data = export_database(db)
    
    return {
        "success": True,
        "timestamp": datetime.now().isoformat(),
        "data": json.loads(data),
        "note": [
            "L'export include tutti i dati del database",
            "I password hash NON sono inclusi per sicurezza",
            "Importare solo su database dello stesso tipo (SQLite/PostgreSQL)",
            "Fai sempre un backup prima dell'importazione"
        ]
    }


@router.post("/backup/import", summary="Importa database da file JSON")
async def importa_database(
    request: Request,
    file: UploadFile = File(...),
    db=Depends(get_db_session)
):
    """
    Importa dati dal database in formato JSON.
    
    ATTENZIONE: Questa operazione sovrascrive i dati esistenti!
    """
    
    # Verifica JWT (solo admin può importare)
    require_jwt(request)
    if not request.state.current_user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Solo amministratori possono importare database")
    
    from .db_backup import import_database
    
    # Leggi il file uploadato
    contents = await file.read()
    
    try:
        data_json = contents.decode('utf-8')
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Errore nella lettura del file: {str(e)}")
    
    # Importa i dati
    results = import_database(db, data_json)
    
    if not results["success"]:
        raise HTTPException(status_code=400, detail=f"Errore nell'importazione: {results.get('error', 'Unknown error')}")
    
    return {
        "success": True,
        "timestamp": datetime.now().isoformat(),
        "risultato": results,
        "note": [
            f"Dati importati con successo",
            f"Totale righe: {results['totale_righe']}",
            f"Inserite: {results['righe_inserite']}",
            f"Esistenti (skippate): {results['righe_esistenti']}"
        ]
    }


# =============================================================================
# Utility
# =============================================================================

@router.get("/stats", summary="Statistiche database")
async def database_stats(request: Request, db=Depends(get_db_session)):
    """Restituisce statistiche sul database."""
    
    # Verifica JWT (solo admin può vedere stats)
    require_jwt(request)
    if not request.state.current_user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Solo amministratori possono vedere le statistiche")
    
    stats = {
        "utenti_attivi": db.scalar(select(Utente).where(Utente.attivo == True)),
        "gruppi": db.scalar(select(Gruppo)),
        "comuni": db.scalar(select(Comune)),
    }
    
    return {
        "success": True,
        "stats": stats
    }
