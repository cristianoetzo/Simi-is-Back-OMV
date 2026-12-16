"""Email di recupero password, inviata con la configurazione SMTP unica."""
from . import smtp


def invia_recupero_password(cfg: "smtp.ConfigSMTP | None", destinatario: str, link: str) -> None:
    if cfg is None:
        raise RuntimeError("Configurazione SMTP incompleta.")
    smtp.invia(cfg, [destinatario], "Reimpostazione password - NT Sardegna",
               "Hai richiesto di reimpostare la password di Riepiloghi SIMI.\n\n"
               f"Apri questo link entro 30 minuti:\n{link}\n\n"
               "Se non hai richiesto tu questa operazione, ignora questa email.")
