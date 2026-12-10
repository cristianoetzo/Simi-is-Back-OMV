# Simi-is-Back OMV

Edizione indipendente di Simi-is-Back predisposta per OpenMediaVault e Docker Compose.

## Installazione su OpenMediaVault

1. Installa Docker e il plugin Compose (openmediavault-compose).
2. Crea una cartella dedicata ai file dell'applicazione, ad esempio `/srv/dev-disk-by-uuid-XXXX/appdata/simi-is-back-omv`.
3. Clona questa repository o copia al suo interno i file del progetto.
4. In OpenMediaVault apri Compose e crea uno stack usando il file `docker-compose.yml`.
5. Avvia lo stack con la build dell'immagine.

La porta predefinita è **18082**. Se è occupata, cambia il valore di `SIMI_PORT` nel file Compose.

## Dati e aggiornamenti

- Database SQLite e file caricati sono conservati in `./data`.
- Non cancellare la cartella `data` durante gli aggiornamenti.
- Per aggiornare: aggiorna i file della repository e ricrea lo stack con build.
- Questa installazione è indipendente da ZimaOS e dalle altre installazioni.

## Comandi utili

```bash
docker compose up -d --build
docker compose logs -f web
```

Se l'app è pubblicata dietro un proxy HTTPS, imposta `RIEPILOGHI_HTTPS_ONLY=1`.
