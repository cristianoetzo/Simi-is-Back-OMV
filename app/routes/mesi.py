"""Mesi importati: caricamento, dettaglio, parametri, trasferte ed export."""
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import delete, select

from .. import calcolo, config, zone as zone_mod
from ..models import CostoMese, Mese, Riga, SceltaTrasferta
from ..confronto import confronto_costi
from ..servizi import (aggregati, calcola_mese, descrivi_periodi,
    formazione_ricevuta, mese_o_404, tariffe_da_form, importa_file)
from ..web import (MESI_IT, controlla_csrf, flash, get_db, render, solo_admin, utente_corrente,
    vai)

router = APIRouter()


# ---------------------------------------------------------------- mesi
@router.get("/mesi")
def elenco_mesi(request: Request, u=Depends(utente_corrente), db=Depends(get_db)):
    mesi = db.scalars(select(Mese).order_by(Mese.anno.desc(), Mese.mese.desc())).all()
    righe = []
    for m in mesi:
        riep, _, _ = calcola_mese(db, m)
        t = calcolo.totali(riep)
        if not u.is_admin:      # niente importi per gli utenti non amministratori
            t = {k: t[k] for k in ("collaboratori", "ore", "giorni_lavorati", "giorni")}
        righe.append((m, t))
    anni = sorted({m.anno for m, _ in righe}, reverse=True)
    return render(request, "mesi.html", u, mesi=righe, anni=anni)

@router.get("/import")
def pagina_import(request: Request, u=Depends(utente_corrente)):
    return render(request, "importa.html", u)

@router.post("/mesi/carica")
def carica_mese(request: Request, file: UploadFile = File(...), csrf: str = Form(""),
                sostituisci: str | None = Form(None), periodo: str = Form(""),
                u=Depends(utente_corrente), db=Depends(get_db)):
    controlla_csrf(request, csrf)
    if sostituisci and not u.is_admin:
        # La sostituzione cancella righe e scelte trasferta: solo per gli amministratori.
        raise HTTPException(403, "Solo un amministratore può sostituire i mesi già presenti.")
    limite = config.max_upload_bytes()
    contenuto = file.file.read(limite + 1)
    if not contenuto:
        flash(request, "Seleziona un file da caricare.", "errore")
        return vai("/dashboard")
    if len(contenuto) > limite:
        flash(request, f"File troppo grande (massimo {limite // 1024 // 1024} MB).", "errore")
        return vai("/dashboard")
    try:
        ris = importa_file(db, u, contenuto, file.filename or "file",
                           bool(sostituisci), periodo)
    except calcolo.ErroreFile as ex:
        flash(request, str(ex), "errore")
        return vai("/dashboard")
    mesi, saltati = ris["mesi"], ris["saltati"]
    if not mesi:
        flash(request, f"Nessun mese caricato: {descrivi_periodi(saltati)} "
              f"{'è già presente' if len(saltati) == 1 else 'sono già presenti'}. "
              + ("Spunta «Sostituisci» per ricaricarli." if u.is_admin else
                 "Per ricaricarli serve un amministratore."), "errore")
        return vai("/dashboard")
    msg = (f"Caricato {descrivi_periodi([(m.anno, m.mese) for m in mesi])}: "
           f"{ris['righe']} righe.")
    if ris["escluse"]:
        msg += f" {ris['escluse']} righe escluse (orario non valido o di altri mesi)."
    if saltati:
        msg += (f" Già presenti e lasciati invariati: {descrivi_periodi(saltati)}"
                + (" (spunta «Sostituisci» per ricaricarli)." if u.is_admin else
                   " (per ricaricarli serve un amministratore)."))
    flash(request, msg)
    if len(mesi) == 1:
        return vai(f"/mesi/{mesi[0].id}")
    anni = {m.anno for m in mesi}
    return vai(f"/anni/{anni.pop()}" if len(anni) == 1 else "/mesi")

@router.get("/mesi/{mese_id}")
def dettaglio_mese(mese_id: int, request: Request, u=Depends(utente_corrente),
                   db=Depends(get_db)):
    m = mese_o_404(db, mese_id)
    riep, det, scelte = calcola_mese(db, m)
    confronto = None
    if u.is_admin:
        costo_mese = db.scalar(select(CostoMese).where(
            CostoMese.anno == m.anno, CostoMese.mese == m.mese))
        confronto = (confronto_costi(riep.to_dict("records"), costo_mese.voci)
                     if costo_mese else None)
    tot = calcolo.totali(riep)
    manuali = {(calcolo.chiave_nome(s.collaboratore), s.data, s.citta) for s in scelte}
    senza_zona = int((det["Origine"] == "predefinita").sum())    # solo per l'amministratore
    if not u.is_admin:          # solo ore e giorni: importi e tariffe non lasciano il server
        riep, det = calcolo.senza_importi(riep, det)
        tot = {k: tot[k] for k in ("collaboratori", "ore", "giorni_lavorati", "giorni")}
        manuali = set()
    per_gruppo = aggregati(db, m, u.is_admin)
    return render(request, "mese.html", u, m=m, riep=riep.to_dict("records"),
                  gruppi=per_gruppo.to_dict("records"),
                  det=det.to_dict("records"), tot=tot,
                  manuali=manuali, tariffe=calcolo.TARIFFE_TRASF if u.is_admin else [],
                  senza_zona=senza_zona if u.is_admin else 0,
                  formazione=formazione_ricevuta(db, m.id), confronto=confronto)

@router.post("/mesi/{mese_id}/parametri")
def salva_parametri(mese_id: int, request: Request, csrf: str = Form(""),
                    sede: str = Form(""), tariffa_giornaliera: str = Form(""),
                    tariffa_ca_or: str = Form(""), tariffa_ss_nu: str = Form(""),
                    tariffa_predefinita: str = Form("CA-OR"),
                    includi_viaggio: str | None = Form(None),
                    includi_formazione: str | None = Form(None),
                    u=Depends(solo_admin), db=Depends(get_db)):
    controlla_csrf(request, csrf)
    m = mese_o_404(db, mese_id)
    try:
        (m.sede, m.tariffa_giornaliera, m.tariffa_ca_or, m.tariffa_ss_nu,
         m.tariffa_predefinita) = tariffe_da_form(
            sede, tariffa_giornaliera, tariffa_ca_or, tariffa_ss_nu, tariffa_predefinita)
    except ValueError as ex:
        flash(request, str(ex), "errore")
        return vai(f"/mesi/{m.id}")
    m.includi_viaggio = bool(includi_viaggio)
    m.includi_formazione = bool(includi_formazione)
    db.commit()
    flash(request, "Parametri aggiornati.")
    return vai(f"/mesi/{m.id}")

@router.post("/mesi/{mese_id}/trasferta")
def scegli_tariffa(mese_id: int, request: Request, csrf: str = Form(""),
                   collaboratore: str = Form(""), data: str = Form(""),
                   citta: str = Form(""), tariffa: str = Form(""),
                   u=Depends(solo_admin), db=Depends(get_db)):
    controlla_csrf(request, csrf)
    m = mese_o_404(db, mese_id)
    try:
        giorno = date.fromisoformat(data)
    except ValueError:
        raise HTTPException(400, "Data non valida.") from None
    if tariffa not in (*calcolo.TARIFFE_TRASF, ""):
        raise HTTPException(400, "Tariffa non valida.")
    chiave = calcolo.chiave_nome(collaboratore)
    nomi = db.scalars(select(Riga.collaboratore).where(
        Riga.mese_id == m.id, Riga.data == giorno, Riga.citta == citta).distinct())
    if chiave not in {calcolo.chiave_nome(n) for n in nomi}:
        raise HTTPException(400, "Trasferta non trovata in questo mese.")
    attuali = [s for s in db.scalars(select(SceltaTrasferta).where(
                   SceltaTrasferta.mese_id == m.id, SceltaTrasferta.data == giorno,
                   SceltaTrasferta.citta == citta))
               if calcolo.chiave_nome(s.collaboratore) == chiave]
    automatica = (zone_mod.mappa_zone(db).get(calcolo.norm_comune(citta))
                  or m.tariffa_predefinita)
    if tariffa == "" or tariffa == automatica:
        for s in attuali:
            db.delete(s)            # torna alla tariffa automatica (zona o predefinita)
    elif attuali:
        for s in attuali:
            s.tariffa = tariffa
    else:
        db.add(SceltaTrasferta(mese_id=m.id, collaboratore=collaboratore, data=giorno,
                               citta=citta, tariffa=tariffa))
    db.commit()
    return vai(f"/mesi/{m.id}#trasferte")

@router.post("/mesi/{mese_id}/azzera-scelte")
def azzera_scelte(mese_id: int, request: Request, csrf: str = Form(""),
                  u=Depends(solo_admin), db=Depends(get_db)):
    controlla_csrf(request, csrf)
    m = mese_o_404(db, mese_id)
    db.execute(delete(SceltaTrasferta).where(SceltaTrasferta.mese_id == m.id))
    db.commit()
    flash(request, "Scelte manuali azzerate.")
    return vai(f"/mesi/{m.id}#trasferte")

@router.post("/mesi/{mese_id}/elimina")
def elimina_mese(mese_id: int, request: Request, csrf: str = Form(""),
                 u=Depends(solo_admin), db=Depends(get_db)):
    controlla_csrf(request, csrf)
    m = mese_o_404(db, mese_id)
    etichetta = f"{MESI_IT[m.mese]} {m.anno}"
    db.delete(m)
    db.commit()
    flash(request, f"{etichetta} eliminato.")
    return vai("/mesi")

@router.get("/mesi/{mese_id}/esporta.{formato}")
def esporta(mese_id: int, formato: str, u=Depends(utente_corrente), db=Depends(get_db)):
    if formato not in ("xlsx", "csv"):
        raise HTTPException(404, "Formato non disponibile.")
    m = mese_o_404(db, mese_id)
    riep, det, _ = calcola_mese(db, m)
    nome = f"Riepilogo_{m.anno}-{m.mese:02d}.{formato}"
    if formato == "xlsx":
        corpo = calcolo.esporta_xlsx(m, riep, det, con_importi=u.is_admin,
                                     per_gruppo=aggregati(db, m, u.is_admin))
        tipo = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        if not u.is_admin:
            riep, _ = calcolo.senza_importi(riep, det)
        corpo, tipo = calcolo.esporta_csv(riep), "text/csv; charset=utf-8"
    return Response(corpo, media_type=tipo,
                    headers={"Content-Disposition": f'attachment; filename="{nome}"'})
