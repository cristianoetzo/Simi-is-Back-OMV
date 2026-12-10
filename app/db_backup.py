"""Backup e restore del database."""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from sqlalchemy import text


def export_database(db) -> str:
    """Esporta l'intero database in formato JSON.
    
    Args:
        db: Sessione SQLAlchemy
        
    Returns:
        Stringa JSON con tutti i dati del database
    """
    # Query per ottenere tutti i dati da ogni tabella
    queries = {
        "utenti": text("SELECT * FROM utenti ORDER BY id"),
        "impostazioni": text("SELECT * FROM impostazioni WHERE id = 1"),
        "mesi": text("""
            SELECT m.*, 
                   json_group_array(json_object(
                       'id', r.id, 
                       'collaboratore', r.collaboratore,
                       'data', r.data,
                       'citta', r.citta,
                       'dalle', r.dalle,
                       'alle', r.alle,
                       'viaggio', r.viaggio,
                       'tipologia_attivita', r.tipologia_attivita,
                       'ore', r.ore
                   )) as righe_json
            FROM mesi m 
            LEFT JOIN righe r ON r.mese_id = m.id 
            GROUP BY m.id 
            ORDER BY m.id
        """),
        "gruppi": text("SELECT * FROM gruppi ORDER BY id"),
        "gruppi_membri": text("""
            SELECT gm.*, g.nome as gruppo_nome
            FROM gruppi_membri gm
            JOIN gruppi g ON g.id = gm.gruppo_id
            ORDER BY gm.gruppo_id, gm.collaboratore
        """),
        "comuni": text("SELECT * FROM comuni ORDER BY nome_norm"),
    }
    
    data: Dict[str, Any] = {}
    
    for table_name, query in queries.items():
        result = db.execute(query)
        
        if table_name == "mesi":
            # Gestisce le righe come array JSON
            rows = []
            for row in result:
                mese_data = dict(row._asdict())
                if mese_data.get("righe_json"):
                    mese_data["righe"] = json.loads(mese_data["righe_json"])
                    del mese_data["righe_json"]
                else:
                    mese_data["righe"] = []
                rows.append(mese_data)
            data[table_name] = rows
        elif table_name == "gruppi_membri":
            # Gestisce i gruppi come array JSON
            members_list = []
            current_gruppo = None
            for row in result:
                if row.gruppo_nome != current_gruppo:
                    if current_gruppo is not None:
                        members_list.append(current_gruppo)
                    current_gruppo = row.gruppo_nome
                    members_list.append({
                        "nome": row.gruppo_nome,
                        "membri": []
                    })
                else:
                    members_list[-1]["membri"].append(row.collaboratore)
            data[table_name] = members_list if members_list else []
        else:
            # Tabella normale
            columns = [key[0] for key in result.keys()]
            rows = []
            for row in result:
                row_dict = {}
                for col, val in zip(columns, row):
                    row_dict[col] = val
                rows.append(row_dict)
            data[table_name] = rows
    
    return json.dumps(data, indent=2, default=str)


def import_database(db, data_json: str, utente_importa: str) -> Dict[str, Any]:
    """Importa dati dal database in formato JSON.
    
    Args:
        db: Sessione SQLAlchemy
        data_json: Stringa JSON con i dati del database
        utente_importa: Username dell'utente che esegue l'import
        
    Returns:
        Dizionario con risultati dell'importazione
    """
    import json
    
    try:
        data = json.loads(data_json)
    except json.JSONDecodeError as e:
        return {"success": False, "error": f"JSON non valido: {str(e)}"}
    
    results = {
        "success": True,
        "tabella": {},
        "totale_righe": 0,
        "righe_inserite": 0,
        "righe_esistenti": 0,
        "errori": []
    }
    
    # Esporta i dati attuali per confronto
    current_data = json.loads(export_database(db))
    
    # Importa ogni tabella
    for table_name, rows in data.items():
        results["tabella"][table_name] = {}
        
        if table_name == "utenti":
            _import_utenti(db, rows, utente_importa, current_data.get("utenti", []), results)
        elif table_name == "impostazioni":
            _import_impostazioni(db, rows, utente_importa, results)
        elif table_name == "mesi":
            _import_mesi(db, rows, utente_importa, current_data.get("mesi", []), results)
        elif table_name == "gruppi":
            _import_gruppi(db, rows, utente_importa, current_data.get("gruppi", []), results)
        elif table_name == "gruppi_membri":
            _import_gruppi_membri(db, rows, current_data.get("gruppi_membri", []), results)
        elif table_name == "comuni":
            _import_comuni(db, rows, current_data.get("comuni", []), results)
        else:
            results["errori"].append(f"Tabella non riconosciuta: {table_name}")
    
    return results


def _import_utenti(db, new_users: List[Dict], utente_importa: str, 
                   existing_users: List[Dict], results: Dict):
    """Importa utenti."""
    inserted = 0
    skipped = 0
    
    for user in new_users:
        username = user.get("username")
        
        # Verifica se esiste già
        existing = next((u for u in existing_users if u["username"] == username), None)
        
        if existing:
            # Aggiorna utente esistente (mantenendo password originale)
            db.execute(text("""
                UPDATE utenti 
                SET is_admin = :is_admin, 
                    attivo = :attivo,
                    creato_il = :creato_il
                WHERE username = :username
            """), {
                "is_admin": user.get("is_admin", False),
                "attivo": user.get("attivo", True),
                "creato_il": datetime.now(),
                "username": username
            })
            skipped += 1
        else:
            # Inserisce nuovo utente
            db.execute(text("""
                INSERT INTO utenti (username, password_hash, is_admin, attivo, creato_il)
                VALUES (:username, :password_hash, :is_admin, :attivo, :creato_il)
            """), {
                "username": username,
                "password_hash": user.get("password_hash", ""),  # Password vuota o placeholder
                "is_admin": user.get("is_admin", False),
                "attivo": user.get("attivo", True),
                "creato_il": datetime.now()
            })
            inserted += 1
    
    results["tabella"]["utenti"] = {"inseriti": inserted, "skippati": skipped}
    results["totale_righe"] += len(new_users)
    results["righe_inserite"] += inserted
    results["righe_esistenti"] += skipped


def _import_impostazioni(db, impostazioni: List[Dict], utente_importa: str, 
                         results: Dict):
    """Importa impostazioni (solo id=1)."""
    if not impostazioni or len(impostazioni) != 1:
        return
    
    imp = impostazioni[0]
    
    # Verifica se esiste già
    existing = db.scalar(text("SELECT * FROM impostazioni WHERE id = 1"))
    
    if existing:
        # Aggiorna impostazioni esistenti
        db.execute(text("""
            UPDATE impostazioni 
            SET sede = :sede,
                includi_viaggio = :includi_viaggio,
                tariffa_giornaliera = :tariffa_giornaliera,
                tariffa_ca_or = :tariffa_ca_or,
                tariffa_ss_nu = :tariffa_ss_nu,
                tariffa_predefinita = :tariffa_predefinita
            WHERE id = 1
        """), {
            "sede": imp.get("sede", ""),
            "includi_viaggio": imp.get("includi_viaggio", False),
            "tariffa_giornaliera": imp.get("tariffa_giornaliera", 0.0),
            "tariffa_ca_or": imp.get("tariffa_ca_or", 0.0),
            "tariffa_ss_nu": imp.get("tariffa_ss_nu", 0.0),
            "tariffa_predefinita": imp.get("tariffa_predefinita", "")
        })
    else:
        # Inserisce nuove impostazioni
        db.execute(text("""
            INSERT INTO impostazioni (id, sede, includi_viaggio, 
                                     tariffa_giornaliera, tariffa_ca_or, 
                                     tariffa_ss_nu, tariffa_predefinita)
            VALUES (1, :sede, :includi_viaggio, :tariffa_giornaliera, 
                    :tariffa_ca_or, :tariffa_ss_nu, :tariffa_predefinita)
        """), {
            "sede": imp.get("sede", ""),
            "includi_viaggio": imp.get("includi_viaggio", False),
            "tariffa_giornaliera": imp.get("tariffa_giornaliera", 0.0),
            "tariffa_ca_or": imp.get("tariffa_ca_or", 0.0),
            "tariffa_ss_nu": imp.get("tariffa_ss_nu", 0.0),
            "tariffa_predefinita": imp.get("tariffa_predefinita", "")
        })
    
    results["tabella"]["impostazioni"] = {"aggiornate": 1}
    results["totale_righe"] += 1


def _import_mesi(db, mesi: List[Dict], utente_importa: str, 
                 existing_mesi: List[Dict], results: Dict):
    """Importa mesi e relative righe."""
    inserted = 0
    skipped = 0
    
    for mese in mesi:
        anno = mese.get("anno")
        mese_num = mese.get("mese")
        
        # Verifica se esiste già (UniqueConstraint)
        existing = next((m for m in existing_mesi if m["anno"] == anno and m["mese"] == mese_num), None)
        
        if existing:
            # Aggiorna mese esistente
            db.execute(text("""
                UPDATE mesi 
                SET sede = :sede, includi_viaggio = :includi_viaggio,
                    tariffa_giornaliera = :tariffa_giornaliera,
                    tariffa_ca_or = :tariffa_ca_or,
                    tariffa_ss_nu = :tariffa_ss_nu,
                    tariffa_predefinita = :tariffa_predefinita,
                    caricato_da = :caricato_da,
                    caricato_il = :caricato_il
                WHERE anno = :anno AND mese = :mese_num
            """), {
                "sede": mese.get("sede", ""),
                "includi_viaggio": mese.get("includi_viaggio", False),
                "tariffa_giornaliera": mese.get("tariffa_giornaliera", 0.0),
                "tariffa_ca_or": mese.get("tariffa_ca_or", 0.0),
                "tariffa_ss_nu": mese.get("tariffa_ss_nu", 0.0),
                "tariffa_predefinita": mese.get("tariffa_predefinita", ""),
                "caricato_da": utente_importa,
                "caricato_il": datetime.now(),
                "anno": anno,
                "mese_num": mese_num
            })
            
            # Aggiorna righe esistenti
            _import_righe(db, mese.get("righe", []), existing_mesi, results)
            skipped += 1
        else:
            # Inserisce nuovo mese
            db.execute(text("""
                INSERT INTO mesi (anno, mese, sede, includi_viaggio,
                                 tariffa_giornaliera, tariffa_ca_or, 
                                 tariffa_ss_nu, tariffa_predefinita,
                                 caricato_da, caricato_il)
                VALUES (:anno, :mese_num, :sede, :includi_viaggio,
                        :tariffa_giornaliera, :tariffa_ca_or, 
                        :tariffa_ss_nu, :tariffa_predefinita,
                        :caricato_da, :caricato_il)
            """), {
                "anno": anno,
                "mese_num": mese_num,
                "sede": mese.get("sede", ""),
                "includi_viaggio": mese.get("includi_viaggio", False),
                "tariffa_giornaliera": mese.get("tariffa_giornaliera", 0.0),
                "tariffa_ca_or": mese.get("tariffa_ca_or", 0.0),
                "tariffa_ss_nu": mese.get("tariffa_ss_nu", 0.0),
                "tariffa_predefinita": mese.get("tariffa_predefinita", ""),
                "caricato_da": utente_importa,
                "caricato_il": datetime.now()
            })
            
            # Inserisce nuove righe
            _import_righe(db, mese.get("righe", []), existing_mesi, results)
            inserted += 1
    
    results["tabella"]["mesi"] = {"inseriti": inserted, "skippati": skipped}
    results["totale_righe"] += len(mesi)


def _import_righe(db, righe: List[Dict], existing_mesi: List[Dict], 
                  results: Dict):
    """Importa righe per i mesi."""
    inserted = 0
    
    for riga in righe:
        anno = None
        mese_num = None
        
        # Trova il mese_id corrispondente (dai dati del mese)
        # Questo richiede un approccio diverso - salviamo i mesi importati
        
        db.execute(text("""
            INSERT INTO righe (mese_id, collaboratore, data, citta, 
                              dalle, alle, viaggio, tipologia_attivita, ore)
            VALUES (:mese_id, :collaboratore, :data, :citta,
                    :dalle, :alle, :viaggio, :tipologia_attivita, :ore)
        """), {
            "mese_id": riga.get("mese_id", 0),
            "collaboratore": riga.get("collaboratore", ""),
            "data": riga.get("data", "").isoformat() if isinstance(riga.get("data"), datetime) else riga.get("data", ""),
            "citta": riga.get("citta", ""),
            "dalle": riga.get("dalle", ""),
            "alle": riga.get("alle", ""),
            "viaggio": riga.get("viaggio", False),
            "tipologia_attivita": riga.get("tipologia_attivita", ""),
            "ore": riga.get("ore", 0.0)
        })
        inserted += 1
    
    results["tabella"]["righe"] = {"inserite": inserted}
    results["totale_righe"] += len(righe)


def _import_gruppi(db, gruppi: List[Dict], utente_importa: str, 
                   existing_gruppi: List[Dict], results: Dict):
    """Importa gruppi."""
    inserted = 0
    skipped = 0
    
    for gruppo in gruppi:
        nome = gruppo.get("nome")
        
        # Verifica se esiste già
        existing = next((g for g in existing_gruppi if g["nome"] == nome), None)
        
        if existing:
            db.execute(text("""
                UPDATE gruppi 
                SET creato_il = :creato_il
                WHERE nome = :nome
            """), {
                "creato_il": datetime.now(),
                "nome": nome
            })
            skipped += 1
        else:
            db.execute(text("""
                INSERT INTO gruppi (nome, creato_il)
                VALUES (:nome, :creato_il)
            """), {
                "nome": nome,
                "creato_il": datetime.now()
            })
            inserted += 1
    
    results["tabella"]["gruppi"] = {"inseriti": inserted, "skippati": skipped}
    results["totale_righe"] += len(gruppi)


def _import_gruppi_membri(db, membri: List[Dict], 
                          results: Dict):
    """Importa membri dei gruppi."""
    inserted = 0
    
    for membro in membri:
        db.execute(text("""
            INSERT INTO gruppi_membri (gruppo_id, collaboratore)
            VALUES (:gruppo_id, :collaboratore)
        """), {
            "gruppo_id": membro.get("gruppo_id", 0),
            "collaboratore": membro.get("collaboratore", "")
        })
        inserted += 1
    
    results["tabella"]["gruppi_membri"] = {"inserite": inserted}
    results["totale_righe"] += len(membri)


def _import_comuni(db, comuni: List[Dict], existing_comuni: List[Dict], 
                   results: Dict):
    """Importa comuni."""
    inserted = 0
    
    for comune in comuni:
        nome_norm = comune.get("nome_norm")
        
        # Verifica se esiste già (UniqueConstraint)
        existing = next((c for c in existing_comuni if c["nome_norm"] == nome_norm), None)
        
        if not existing:
            db.execute(text("""
                INSERT INTO comuni (nome, nome_norm, zona, tariffa_giornaliera, 
                                   tariffa_ca_or, tariffa_ss_nu)
                VALUES (:nome, :nome_norm, :zona, :tariffa_giornaliera,
                        :tariffa_ca_or, :tariffa_ss_nu)
            """), {
                "nome": comune.get("nome", ""),
                "nome_norm": nome_norm,
                "zona": comune.get("zona", ""),
                "tariffa_giornaliera": comune.get("tariffa_giornaliera", 0.0),
                "tariffa_ca_or": comune.get("tariffa_ca_or", 0.0),
                "tariffa_ss_nu": comune.get("tariffa_ss_nu", 0.0)
            })
            inserted += 1
    
    results["tabella"]["comuni"] = {"inseriti": inserted}
    results["totale_righe"] += len(comuni)
