"""Invio email transazionali tramite SMTP Aruba."""
import os
import smtplib
import ssl
from email.message import EmailMessage

def invia_recupero_password(destinatario: str, link: str) -> None:
    host = os.environ.get("RIEPILOGHI_SMTP_HOST", "smtps.aruba.it").strip()
    port = int(os.environ.get("RIEPILOGHI_SMTP_PORT", "465"))
    username = os.environ.get("RIEPILOGHI_SMTP_USER", "").strip()
    password = os.environ.get("RIEPILOGHI_SMTP_PASSWORD", "")
    mittente = os.environ.get("RIEPILOGHI_SMTP_FROM", username).strip()
    if not all((host, username, password, mittente)):
        raise RuntimeError("Configurazione SMTP incompleta.")
    msg = EmailMessage()
    msg["Subject"] = "Reimpostazione password - NT Sardegna"
    msg["From"] = mittente
    msg["To"] = destinatario
    msg.set_content("Hai richiesto di reimpostare la password di Riepiloghi SIMI.\n\n"
                    f"Apri questo link entro 30 minuti:\n{link}\n\n"
                    "Se non hai richiesto tu questa operazione, ignora questa email.")
    with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=20) as server:
        server.login(username, password)
        server.send_message(msg)
