#!/bin/sh
# Avvia l'app con un utente non privilegiato (PUID/PGID, predefiniti 1000:100).
# Se il container parte come root, prima sistema la proprietà della cartella dati:
# così le installazioni esistenti, con file creati da root, continuano a funzionare.
set -eu

DATA="${RIEPILOGHI_DATA:-/app/data}"
PUID="${PUID:-1000}"
PGID="${PGID:-100}"

mkdir -p "$DATA"

if [ "$(id -u)" = "0" ]; then
    if [ "$(stat -c %u:%g "$DATA")" != "$PUID:$PGID" ] || \
       [ -n "$(find "$DATA" \( ! -user "$PUID" -o ! -group "$PGID" \) -print -quit)" ]; then
        echo "Imposto il proprietario di $DATA a $PUID:$PGID"
        chown -R "$PUID:$PGID" "$DATA"
    fi
    # Cartella dei backup su un altro disco (facoltativa): solo i file creati da root.
    if [ -n "${RIEPILOGHI_BACKUP_DIR:-}" ]; then
        mkdir -p "$RIEPILOGHI_BACKUP_DIR"
        chown "$PUID:$PGID" "$RIEPILOGHI_BACKUP_DIR"
        find "$RIEPILOGHI_BACKUP_DIR" -user 0 -exec chown "$PUID:$PGID" {} +
    fi
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups "$@"
fi

exec "$@"
