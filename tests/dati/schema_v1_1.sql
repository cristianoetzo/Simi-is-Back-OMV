-- Schema del database di Simi-is-Back 1.1 (prima delle migrazioni versionate).
CREATE TABLE audit_eventi (
	id INTEGER NOT NULL, 
	utente VARCHAR(64) NOT NULL, 
	azione VARCHAR(20) NOT NULL, 
	dettagli VARCHAR(300) NOT NULL, 
	creato_il DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE comuni (
	id INTEGER NOT NULL, 
	nome VARCHAR(200) NOT NULL, 
	nome_norm VARCHAR(200) NOT NULL, 
	provincia VARCHAR(100) NOT NULL, 
	tariffa VARCHAR(10) NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE costi_dipendenti (
	id INTEGER NOT NULL, 
	costo_mese_id INTEGER NOT NULL, 
	codice VARCHAR(30) NOT NULL, 
	nome VARCHAR(200) NOT NULL, 
	totale_cent INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (costo_mese_id, codice), 
	FOREIGN KEY(costo_mese_id) REFERENCES costi_mesi (id)
);
CREATE TABLE costi_mesi (
	id INTEGER NOT NULL, 
	anno INTEGER NOT NULL, 
	mese INTEGER NOT NULL, 
	ditta VARCHAR(200) NOT NULL, 
	nome_file VARCHAR(255) NOT NULL, 
	caricato_da VARCHAR(64) NOT NULL, 
	caricato_il DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (anno, mese)
);
CREATE TABLE gruppi (
	id INTEGER NOT NULL, 
	nome VARCHAR(100) NOT NULL, 
	creato_il DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (nome)
);
CREATE TABLE gruppi_membri (
	id INTEGER NOT NULL, 
	gruppo_id INTEGER NOT NULL, 
	collaboratore VARCHAR(200) NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (gruppo_id, collaboratore), 
	FOREIGN KEY(gruppo_id) REFERENCES gruppi (id)
);
CREATE TABLE impostazioni (
	id INTEGER NOT NULL, 
	sede VARCHAR(100) NOT NULL, 
	includi_viaggio BOOLEAN NOT NULL, 
	tariffa_giornaliera FLOAT NOT NULL, 
	tariffa_ca_or FLOAT NOT NULL, 
	tariffa_ss_nu FLOAT NOT NULL, 
	tariffa_predefinita VARCHAR(10) NOT NULL, 
	smtp_host VARCHAR(255), 
	smtp_port INTEGER, 
	smtp_security VARCHAR(20) NOT NULL, 
	smtp_username VARCHAR(254), 
	smtp_from VARCHAR(254), 
	smtp_password_encrypted VARCHAR(1000), 
	PRIMARY KEY (id)
);
CREATE TABLE mesi (
	id INTEGER NOT NULL, 
	anno INTEGER NOT NULL, 
	mese INTEGER NOT NULL, 
	nome_file VARCHAR(255) NOT NULL, 
	caricato_da VARCHAR(64) NOT NULL, 
	caricato_il DATETIME NOT NULL, 
	sede VARCHAR(100) NOT NULL, 
	includi_viaggio BOOLEAN NOT NULL, 
	tariffa_giornaliera FLOAT NOT NULL, 
	tariffa_ca_or FLOAT NOT NULL, 
	tariffa_ss_nu FLOAT NOT NULL, 
	tariffa_predefinita VARCHAR(10) NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (anno, mese)
);
CREATE TABLE righe (
	id INTEGER NOT NULL, 
	mese_id INTEGER NOT NULL, 
	collaboratore VARCHAR(200) NOT NULL, 
	data DATE NOT NULL, 
	citta VARCHAR(200) NOT NULL, 
	dalle VARCHAR(5) NOT NULL, 
	alle VARCHAR(5) NOT NULL, 
	viaggio BOOLEAN NOT NULL, 
	tipologia_attivita VARCHAR(100) DEFAULT '' NOT NULL, 
	ore FLOAT NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(mese_id) REFERENCES mesi (id)
);
CREATE TABLE scelte_trasferta (
	id INTEGER NOT NULL, 
	mese_id INTEGER NOT NULL, 
	collaboratore VARCHAR(200) NOT NULL, 
	data DATE NOT NULL, 
	citta VARCHAR(200) NOT NULL, 
	tariffa VARCHAR(10) NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (mese_id, collaboratore, data, citta), 
	FOREIGN KEY(mese_id) REFERENCES mesi (id)
);
CREATE TABLE token_recupero (
	id INTEGER NOT NULL, 
	utente_id INTEGER NOT NULL, 
	token_hash VARCHAR(64) NOT NULL, 
	creato_il DATETIME NOT NULL, 
	scade_il DATETIME NOT NULL, 
	usato_il DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(utente_id) REFERENCES utenti (id) ON DELETE CASCADE
);
CREATE TABLE utenti (
	id INTEGER NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	password_hash VARCHAR(300) NOT NULL, 
	is_admin BOOLEAN NOT NULL, 
	attivo BOOLEAN NOT NULL, 
	creato_il DATETIME NOT NULL, 
	email VARCHAR(254), 
	PRIMARY KEY (id)
);
CREATE INDEX ix_audit_eventi_creato_il ON audit_eventi (creato_il);
CREATE UNIQUE INDEX ix_comuni_nome_norm ON comuni (nome_norm);
CREATE INDEX ix_costi_dipendenti_costo_mese_id ON costi_dipendenti (costo_mese_id);
CREATE INDEX ix_gruppi_membri_gruppo_id ON gruppi_membri (gruppo_id);
CREATE INDEX ix_righe_mese_id ON righe (mese_id);
CREATE INDEX ix_scelte_trasferta_mese_id ON scelte_trasferta (mese_id);
CREATE UNIQUE INDEX ix_token_recupero_token_hash ON token_recupero (token_hash);
CREATE INDEX ix_token_recupero_utente_id ON token_recupero (utente_id);
CREATE UNIQUE INDEX ix_utenti_email ON utenti (email);
CREATE UNIQUE INDEX ix_utenti_email_lower ON utenti (lower(email));
CREATE UNIQUE INDEX ix_utenti_username ON utenti (username);
