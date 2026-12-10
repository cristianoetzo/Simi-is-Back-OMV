"""Invio email SMTP per report e verifiche della configurazione."""
import smtplib
import ssl
from email.message import EmailMessage


def invia_email_smtp(*, host: str, port: int, sicurezza: str, username: str,
                     password: str, mittente: str, destinatari: list[str],
                     oggetto: str, testo: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = oggetto
    msg["From"] = mittente
    msg["To"] = ", ".join(destinatari)
    msg.set_content(testo)
    if sicurezza == "ssl":
        with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(),
                              timeout=20) as server:
            server.login(username, password)
            server.send_message(msg)
    elif sicurezza == "starttls":
        with smtplib.SMTP(host, port, timeout=20) as server:
            server.ehlo()
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
            server.login(username, password)
            server.send_message(msg)
    else:
        raise ValueError("Modalità SMTP non supportata.")
