"""Costi del personale letto dai tabulati PDF."""
import io
import os

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import select

from .. import calcolo, config, costi as costi_mod
from ..models import CostoDipendente, CostoMese
from ..confronto import Archivio
from ..web import MESI_IT, euro, controlla_csrf, flash, get_db, render, solo_admin, vai

router = APIRouter()


# ------------------------------------------------- costo dipendenti (PDF)
# Dati sensibili (costo del lavoro per dipendente): tutto riservato agli amministratori.
def _costo_o_404(db, cid: int) -> CostoMese:
    c = db.get(CostoMese, cid)
    if c is None:
        raise HTTPException(404, "Mese dei costi non trovato.")
    return c

@router.get("/costi")
def elenco_costi(request: Request, u=Depends(solo_admin), db=Depends(get_db)):
    archivio = Archivio(db)
    righe = []
    for c in reversed(archivio.costi()):
        totale_pdf = sum(v.totale_cent for v in c.voci) / 100
        totale_con_ore = (archivio.confronto(c.anno, c.mese)["tot_costo"]
                       if archivio.mese(c.anno, c.mese) is not None else 0.0)
        righe.append(dict(c=c, n=len(c.voci), totale=totale_pdf, totale_con_ore=totale_con_ore,
                          totale_senza_ore=round(totale_pdf - totale_con_ore, 2)))
    return render(request, "costi.html", u, mesi=righe)

@router.post("/costi/carica")
def carica_costi(request: Request, file: UploadFile = File(...), csrf: str = Form(""),
                 sostituisci: str | None = Form(None), u=Depends(solo_admin),
                 db=Depends(get_db)):
    controlla_csrf(request, csrf)
    limite = config.max_pdf_bytes()
    contenuto = file.file.read(limite + 1)
    if not contenuto:
        flash(request, "Seleziona un PDF da caricare.", "errore")
        return vai("/costi")
    if len(contenuto) > limite:
        flash(request, f"File troppo grande (massimo {limite // 1024 // 1024} MB).", "errore")
        return vai("/costi")
    try:
        est = costi_mod.leggi_pdf(contenuto)
    except costi_mod.ErroreCosti as ex:
        flash(request, str(ex), "errore")
        return vai("/costi")
    etichetta = f"{MESI_IT[est['mese']]} {est['anno']}"
    esistente = db.scalar(select(CostoMese).where(CostoMese.anno == est["anno"],
                                                   CostoMese.mese == est["mese"]))
    if esistente and not sostituisci:
        flash(request, f"{etichetta} è già presente: spunta «Sostituisci» per ricaricarlo.",
              "errore")
        return vai("/costi")
    if esistente:
        db.delete(esistente)
        db.flush()
    nuovo = CostoMese(anno=est["anno"], mese=est["mese"], ditta=est["ditta_nome"][:200],
                      nome_file=os.path.basename(file.filename or "file.pdf")[:255],
                      caricato_da=u.username)
    nuovo.voci = [CostoDipendente(codice=v["codice"], nome=v["nome"][:200],
                                  totale_cent=v["totale_cent"]) for v in est["voci"]]
    db.add(nuovo)
    db.commit()
    flash(request, f"Caricato {etichetta} ({est['ditta_nome']}): {len(est['voci'])} dipendenti, "
                   f"totale € {euro(sum(v['totale_cent'] for v in est['voci']) / 100)}.")
    return vai(f"/costi/{nuovo.id}")

@router.get("/costi/{cid}")
def dettaglio_costi(cid: int, request: Request, u=Depends(solo_admin), db=Depends(get_db)):
    c = _costo_o_404(db, cid)
    archivio = Archivio(db)
    confronto = archivio.confronto(c.anno, c.mese)
    chiavi_senza_ore = {calcolo.norm_comune(x["nome"]) for x in confronto["senza_ore"]}
    voci_senza_ore = [v for v in c.voci if calcolo.norm_comune(v.nome) in chiavi_senza_ore]
    voci_con_ore = [v for v in c.voci if calcolo.norm_comune(v.nome) not in chiavi_senza_ore]
    totale_con_ore = sum(v.totale_cent for v in voci_con_ore) / 100
    totale_senza_ore = sum(v.totale_cent for v in voci_senza_ore) / 100
    return render(request, "costo.html", u, c=c, voci=voci_con_ore,
                  voci_senza_ore=voci_senza_ore, totale=totale_con_ore,
                  totale_senza_ore=totale_senza_ore, confronto=confronto)

@router.get("/costi/{cid}/esporta.{formato}")
def esporta_costi(cid: int, formato: str, u=Depends(solo_admin), db=Depends(get_db)):
    if formato not in ("xlsx", "csv"):
        raise HTTPException(404, "Formato non disponibile.")
    c = _costo_o_404(db, cid)
    import pandas as pd
    df = pd.DataFrame([(v.codice, v.nome, v.totale_cent / 100) for v in c.voci],
                      columns=["Matricola", "Dipendente", "G TOTALI GENERALI"])
    df = calcolo._pulisci_testi(df)
    nome = f"Costo_dipendenti_{c.anno}-{c.mese:02d}.{formato}"
    if formato == "csv":
        corpo = df.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")
        tipo = "text/csv; charset=utf-8"
    else:
        df.loc[len(df)] = ["", "Totale", round(df["G TOTALI GENERALI"].sum(), 2)]
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as w:
            df.to_excel(w, sheet_name="Costi del personale", index=False)
            ws = w.book["Costi del personale"]
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = (
                    max(len(str(x.value or "")) for x in col) + 3)
            for cella in list(ws["C"])[1:]:
                cella.number_format = "#,##0.00"
        corpo = buf.getvalue()
        tipo = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(corpo, media_type=tipo,
                    headers={"Content-Disposition": f'attachment; filename="{nome}"'})

@router.post("/costi/{cid}/elimina")
def elimina_costi(cid: int, request: Request, csrf: str = Form(""),
                  u=Depends(solo_admin), db=Depends(get_db)):
    controlla_csrf(request, csrf)
    c = _costo_o_404(db, cid)
    etichetta = f"{MESI_IT[c.mese]} {c.anno}"
    db.delete(c)
    db.commit()
    flash(request, f"Costi del personale di {etichetta} eliminati.")
    return vai("/costi")
