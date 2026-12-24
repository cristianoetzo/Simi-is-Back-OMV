"""Logo aziendale, parametri predefiniti e configurazione email."""
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from .. import calcolo, config, smtp
from ..models import Impostazioni
from ..servizi import tariffe_da_form
from ..web import controlla_csrf, flash, get_db, render, solo_admin, vai

router = APIRouter()


# --------------------------------------------------------- logo aziendale
@router.get("/logo-aziendale")
def logo_aziendale():
    for ext, media in ((".png", "image/png"), (".jpg", "image/jpeg"),
                       (".jpeg", "image/jpeg"), (".webp", "image/webp")):
        percorso = config.data_dir() / f"logo_aziendale{ext}"
        if percorso.is_file():
            return FileResponse(percorso, media_type=media,
                                headers={"Cache-Control": "no-store"})
    raise HTTPException(404, "Logo aziendale non caricato.")

@router.post("/impostazioni/logo")
def carica_logo(request: Request, csrf: str = Form(""), file: UploadFile = File(...),
                u=Depends(solo_admin)):
    controlla_csrf(request, csrf)
    estensione = Path(file.filename or "").suffix.lower()
    firme = {
        ".png": lambda b: b.startswith(bytes.fromhex("89504e470d0a1a0a")),
        ".jpg": lambda b: b.startswith(bytes.fromhex("ffd8ff")),
        ".jpeg": lambda b: b.startswith(bytes.fromhex("ffd8ff")),
        ".webp": lambda b: len(b) >= 12 and b[:4] == b"RIFF" and b[8:12] == b"WEBP",
    }
    if estensione not in firme:
        flash(request, "Formato non valido. Usa PNG, JPG o WEBP.", "errore")
        return vai("/impostazioni")
    contenuto = file.file.read(2 * 1024 * 1024 + 1)
    if len(contenuto) > 2 * 1024 * 1024:
        flash(request, "Il logo supera il limite di 2 MB.", "errore")
        return vai("/impostazioni")
    if not contenuto or not firme[estensione](contenuto):
        flash(request, "Il file immagine non è valido per il formato selezionato.", "errore")
        return vai("/impostazioni")
    cartella = config.data_dir()
    destinazione = cartella / f"logo_aziendale{estensione}"
    temporaneo = cartella / f".logo_aziendale{estensione}.tmp"
    temporaneo.write_bytes(contenuto)
    temporaneo.replace(destinazione)
    for ext in firme:
        precedente = cartella / f"logo_aziendale{ext}"
        if precedente != destinazione:
            precedente.unlink(missing_ok=True)
    flash(request, "Logo aziendale caricato correttamente.")
    return vai("/impostazioni")

@router.post("/impostazioni/logo/elimina")
def elimina_logo(request: Request, csrf: str = Form(""), u=Depends(solo_admin)):
    controlla_csrf(request, csrf)
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        (config.data_dir() / f"logo_aziendale{ext}").unlink(missing_ok=True)
    flash(request, "Logo aziendale rimosso.")
    return vai("/impostazioni")

# --------------------------------------------------------- impostazioni
@router.get("/impostazioni")
def impostazioni(request: Request, u=Depends(solo_admin), db=Depends(get_db)):
    imp = db.get(Impostazioni, 1)
    return render(request, "impostazioni.html", u, imp=imp,
                  tariffe=calcolo.TARIFFE_TRASF,
                  email_configurata=bool(imp.smtp_password_encrypted),
                  email_origine=getattr(smtp.configurazione(db), "origine", None))

@router.post("/impostazioni")
def salva_impostazioni(request: Request, csrf: str = Form(""), sede: str = Form(""),
                       tariffa_giornaliera: str = Form(""), tariffa_ca_or: str = Form(""),
                       tariffa_ss_nu: str = Form(""),
                       tariffa_predefinita: str = Form("CA-OR"),
                       includi_viaggio: str | None = Form(None),
                       includi_formazione: str | None = Form(None),
                       u=Depends(solo_admin), db=Depends(get_db)):
    controlla_csrf(request, csrf)
    imp = db.get(Impostazioni, 1)
    try:
        (imp.sede, imp.tariffa_giornaliera, imp.tariffa_ca_or, imp.tariffa_ss_nu,
         imp.tariffa_predefinita) = tariffe_da_form(
            sede, tariffa_giornaliera, tariffa_ca_or, tariffa_ss_nu, tariffa_predefinita)
    except ValueError as ex:
        flash(request, str(ex), "errore")
        return vai("/impostazioni")
    imp.includi_viaggio = bool(includi_viaggio)
    imp.includi_formazione = bool(includi_formazione)
    db.commit()
    flash(request, "Impostazioni salvate. Valgono per i mesi che caricherai da ora in poi.")
    return vai("/impostazioni")

@router.post("/impostazioni/email")
def salva_impostazioni_email(
    request: Request, csrf: str = Form(""),
    smtp_host: str = Form("smtps.aruba.it"),
    smtp_port: str = Form("465"),
    smtp_security: str = Form("ssl"),
    smtp_username: str = Form(""),
    smtp_from: str = Form(""),
    smtp_password: str = Form(""),
    u=Depends(solo_admin), db=Depends(get_db)
):
    controlla_csrf(request, csrf)
    imp = db.get(Impostazioni, 1)
    host, username, mittente = smtp_host.strip(), smtp_username.strip(), smtp_from.strip()
    try:
        porta = int(smtp_port)
    except (TypeError, ValueError):
        porta = 0
    if not host or len(host) > 255 or not 1 <= porta <= 65535:
        flash(request, "Server SMTP o porta non validi.", "errore")
    elif smtp_security not in ("ssl", "starttls"):
        flash(request, "Seleziona una modalità di sicurezza valida.", "errore")
    elif not username or len(username) > 254 or "@" not in mittente or len(mittente) > 254:
        flash(request, "Inserisci username SMTP e indirizzo mittente validi.", "errore")
    elif not (smtp_password or imp.smtp_password_encrypted):
        flash(request, "Inserisci la password SMTP.", "errore")
    else:
        imp.smtp_host, imp.smtp_port = host, porta
        imp.smtp_security = smtp_security
        imp.smtp_username, imp.smtp_from = username, mittente
        if smtp_password:
            imp.smtp_password_encrypted = smtp.cifra(smtp_password)
        db.commit()
        flash(request, "Configurazione email salvata in modo protetto.")
    return vai("/impostazioni")

@router.post("/impostazioni/email/test")
def testa_impostazioni_email(
    request: Request, csrf: str = Form(""),
    destinatario: str = Form(""),
    u=Depends(solo_admin), db=Depends(get_db)
):
    controlla_csrf(request, csrf)
    destinatario = destinatario.strip()
    cfg = smtp.configurazione(db)
    if cfg is None:
        flash(request, "Completa prima la configurazione SMTP e salvala.", "errore")
    elif not destinatario or "@" not in destinatario or " " in destinatario:
        flash(request, "Inserisci un indirizzo email destinatario valido.", "errore")
    else:
        try:
            smtp.invia(cfg, [destinatario], "Test invio email - NT Sardegna",
                       "Configurazione SMTP corretta. L'applicazione Riepiloghi SIMI "
                       "riesce a inviare email.")
            flash(request, f"Email di prova inviata a {destinatario}.")
        except Exception:
            logging.exception("Test configurazione SMTP non riuscito")
            flash(request, "Invio di prova non riuscito. Controlla server, porta, sicurezza e credenziali.", "errore")
    return vai("/impostazioni")
