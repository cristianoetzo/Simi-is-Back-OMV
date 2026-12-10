"""Gestione da riga di comando: creazione e reimpostazione utenti.

  python -m app.cli crea-utente mario --admin
  python -m app.cli reimposta-password mario
"""
import argparse
import getpass
import re
import sys

from sqlalchemy import select

from . import config
from .db import crea_session_factory
from .models import Utente
from .security import controlla_password_nuova, hash_password


def _chiedi_password() -> str:
    while True:
        p1 = getpass.getpass("Password: ")
        err = controlla_password_nuova(p1)
        if err:
            print(err)
            continue
        if p1 != getpass.getpass("Ripeti la password: "):
            print("Le password non coincidono.")
            continue
        return p1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("crea-utente")
    c.add_argument("username")
    c.add_argument("--admin", action="store_true")
    r = sub.add_parser("reimposta-password")
    r.add_argument("username")
    a = ap.parse_args(argv)

    Session = crea_session_factory(config.db_url())
    with Session() as db:
        u = db.scalar(select(Utente).where(Utente.username == a.username))
        if a.cmd == "crea-utente":
            if not re.fullmatch(r"[A-Za-z0-9._-]{3,64}", a.username):
                print("Nome utente non valido (3-64 caratteri: lettere, numeri . _ -).")
                return 1
            if u:
                print("Esiste già un utente con questo nome.")
                return 1
            db.add(Utente(username=a.username, password_hash=hash_password(_chiedi_password()),
                          is_admin=a.admin))
            db.commit()
            print(f"Utente «{a.username}» creato{' (amministratore)' if a.admin else ''}.")
        else:
            if not u:
                print("Utente non trovato.")
                return 1
            u.password_hash = hash_password(_chiedi_password())
            u.attivo = True
            db.commit()
            print("Password reimpostata.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
