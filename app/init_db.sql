-- =============================================================================
-- Inizializzazione Database Riepiloghi Web (PostgreSQL)
-- Per ZimaOS - Auto-installazione al primo avvio
-- =============================================================================

-- Crea estensione per timestamp con timezone
CREATE EXTENSION IF NOT EXISTS "pg_timezone";

-- =============================================================================
-- Impostazioni di default (tabella singleton)
-- =============================================================================

INSERT INTO impostazioni (id, sede, tariffa_giornaliera, tariffa_ca_or, 
                          tariffa_ss_nu, tariffa_predefinita, includi_viaggio)
VALUES (1, 'Roma', 'CA-OR', 'CA-OR', 'SS-NU', 'CA-OR', false)
ON CONFLICT (id) DO NOTHING;

-- =============================================================================
-- Utente admin predefinito (cambia password al primo accesso!)
-- Password hash generato: $2b$12$LQv3c1yqwnJzrd6WppXjY2S5Ld89r0xT7wR4fN8kZ9mP3qE5tGhI
-- =============================================================================

INSERT INTO utente (username, password_hash, is_admin, attivo, creato_il)
VALUES ('admin', '$2b$12$LQv3c1yqwnJzrd6WppXjY2S5Ld89r0xT7wR4fN8kZ9mP3qE5tGhI', true, true, NOW())
ON CONFLICT (username) DO NOTHING;

-- =============================================================================
-- Note importanti:
-- 1. Cambia immediatamente la password dell'utente 'admin' dopo il primo accesso!
-- 2. Questo file viene eseguito automaticamente al primo avvio del container
-- 3. I dati esistenti NON vengono sovrascritti (ON CONFLICT DO NOTHING)
-- =============================================================================
