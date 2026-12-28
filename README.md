# Simi-is-Back OMV

Edizione indipendente di Simi-is-Back predisposta per OpenMediaVault e Docker Compose.

## Installazione su OpenMediaVault

1. Installa Docker e il plugin Compose (openmediavault-compose).
2. Crea una cartella dedicata ai file dell'applicazione, ad esempio `/srv/dev-disk-by-uuid-XXXX/appdata/simi-is-back-omv`.
3. In OpenMediaVault apri Compose e crea uno stack incollando il file `docker-compose.yml`
   (usa l'immagine già pronta `ghcr.io/cristianoetzo/simi-is-back-omv:latest`).
   Se lo stack è in un'altra cartella, metti in `volumes` il percorso assoluto di `data`.
4. Premi Pull e poi Up.

La porta predefinita è **18082**. Se è occupata, cambia solo il primo numero della riga `"18082:8000"` nel file Compose: il secondo (8000) è la porta interna dell'app.

## Dati e aggiornamenti

- Database SQLite e file caricati sono conservati in `./data`.
- Non cancellare la cartella `data` durante gli aggiornamenti.
- Per aggiornare: Pull e poi Up nella pagina Compose (`docker compose pull && docker compose up -d`).
- Dopo un rilascio (tag `vX.Y.Z`) puoi fissare una versione precisa, ad esempio `ghcr.io/cristianoetzo/simi-is-back-omv:1.3.0`.
- Questa installazione è indipendente da ZimaOS e dalle altre installazioni.

## Comandi utili

```bash
docker compose pull && docker compose up -d
docker compose logs -f web
# creare o reimpostare un utente (con l'utente del container, non root)
docker compose exec -u 1000:100 web python -m app.cli crea-utente mario --admin
docker compose exec -u 1000:100 web python -m app.cli reimposta-password mario
```

## Utente e permessi dei file

Il container non gira più come root. All'avvio sistema il proprietario di `./data` e poi
passa all'utente indicato da `PUID`/`PGID` (predefiniti `1000`/`100`, cioè il primo utente
di OpenMediaVault e il gruppo `users`). Se la tua condivisione usa un altro utente,
imposta `PUID` e `PGID` nello stack con i valori restituiti da `id nomeutente`.
Le installazioni esistenti, con file creati da root, vengono convertite al primo avvio.

## Reverse proxy e HTTPS

- Se l'app è pubblicata dietro un proxy HTTPS, imposta `RIEPILOGHI_HTTPS_ONLY=1`.
- Imposta `FORWARDED_ALLOW_IPS` con l'IP del reverse proxy (ad esempio l'IP del container
  Nginx Proxy Manager o della rete Docker). Così l'app vede l'IP reale dei client e il
  limite ai tentativi di accesso vale per singolo client, non per tutti insieme.
  Non usare `*` se la porta dell'app è raggiungibile anche senza passare dal proxy.

## Backup

L'app crea ogni giorno un backup verificato del database (variabili
`RIEPILOGHI_BACKUP_INTERVAL_HOURS` e `RIEPILOGHI_BACKUP_RETENTION`). Per default i backup
stanno in `./data/backups`, cioè sullo stesso disco del database. Per proteggerti da un
guasto del disco, monta una cartella di un altro disco o di una condivisione e imposta
`RIEPILOGHI_BACKUP_DIR` (vedi le righe commentate nel compose).

Durante un ripristino da backup l'app attende la fine delle operazioni in corso e risponde
503 alle nuove richieste per qualche secondo.

## Costi (note spese)

Dalla sezione **Costi** (solo amministratori) si carica il file Excel mensile delle spese, con un
foglio per dipendente e le tabelle «Rimborsi spese» e «Rimborsi chilometrici». Per ogni voce
si salvano dipendente, matricola, categoria, descrizione, data, km, costo e costo rimborsabile.
Con rimborsabile a 0 la spesa è pagata dall'azienda; altrimenti è anticipata dal dipendente e
rimborsata in busta paga. IBAN e codice fiscale non vengono salvati. Il mese si ricava dal nome
del file («… - Novembre 2026.xlsx») o dalle date; i totali scritti nel file vengono verificati.

## Etichette

Dalla pagina **Etichette** (solo amministratori) si cambiano i testi fissi dell'app: menu, titoli,
colonne, pulsanti, note, stati e anomalie. Un'etichetta cambia ovunque compaia, anche in Excel, CSV e
PDF, e per tutti gli utenti. Restano invariati i nomi dei mesi nelle pagine, i messaggi di conferma ed
errore, le email e il CSV delle zone, che deve poter essere ricaricato.

I testi scritti nei template sono modificabili senza altro lavoro; quelli prodotti dal codice Python
passano da `et` e vanno elencati in `app/etichette.py`.

## Aggiornamenti del database

Lo schema del database ha un numero di versione (tabella `schema_versione`). All'avvio
l'app applica da sola le migrazioni mancanti; prima di farlo salva una copia verificata
in `backups` (file `simi-is-back_pre-migrazione_…`). Anche un backup di una versione
precedente può essere ripristinato: viene aggiornato prima dei controlli. Non si può
invece usare un database creato da una versione più recente dell'app.

## Email (SMTP)

La configurazione SMTP si fa da **Impostazioni** e vale sia per il recupero password sia per
le email di prova. Le variabili `RIEPILOGHI_SMTP_*` restano come riserva se in Impostazioni non
c'è una configurazione completa. La password è cifrata con una chiave dedicata
(`RIEPILOGHI_SMTP_KEY` oppure `data/smtp.key`): se cambi `secret.key` non va persa. Se sposti
i dati su un altro server, copia anche `data/smtp.key`.

## Stato del container

Docker controlla ogni 30 secondi l'indirizzo `/healthz`: lo stack mostra `healthy` quando
l'app risponde e il database è raggiungibile. I log del container sono limitati a 3 file
da 10 MB.

## Sviluppo e test

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q --cov                 # test con copertura (minimo 80%)
ruff check app tests
```

Le versioni delle dipendenze sono fissate in `requirements.txt` e Dependabot apre una PR
quando ne esce una nuova. La CI esegue lint, test e copertura (80% in totale, 90% su
`calcolo.py` e `costi.py`) a ogni push e pull request, e pubblica l'immagine su GHCR solo
se passano. I test non usano dati reali: i PDF e gli Excel di prova sono generati al volo.

## Rilasci

1. Aggiorna `app/version.py` e sposta le voci di «Non rilasciato» in una nuova sezione
   `## [X.Y.Z] - data` di `CHANGELOG.md`; unisci la PR.
2. Crea il tag su `main` e pubblicalo: `git tag vX.Y.Z && git push origin vX.Y.Z`.
3. La CI controlla che tag, `version.py` e CHANGELOG coincidano, pubblica l'immagine
   `ghcr.io/cristianoetzo/simi-is-back-omv:X.Y.Z` e crea il rilascio GitHub con le note.
