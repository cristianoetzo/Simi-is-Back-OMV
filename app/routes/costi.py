"""Costo dipendenti letto dai tabulati PDF."""
import io
import os

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import select

from .. import calcolo, config, costi as costi_mod
from ..models import CostoDipendente, CostoMese, Mese
from ..servizi import calcola_mese, confronto_costi, nomi_simi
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
    righe = []
    for c in db.scalars(select(CostoMese).order_by(CostoMese.anno.desc(), CostoMese.mese.desc())):
        totale_pdf = sum(v.totale_cent for v in c.voci) / 100
        mese_simi = db.scalar(select(Mese).where(
            Mese.anno == c.anno, Mese.mese == c.mese))
        if mese_simi is not None:
            riep_simi, _, _ = calcola_mese(db, mese_simi)
            confronto_simi = confronto_costi(riep_simi.to_dict("records"), c.voci, nomi_simi(db, mese_simi))
            totale_simi = confronto_simi["tot_costo"]
        else:
            totale_simi = 0.0
        totale_non_simi = round(totale_pdf - totale_simi, 2)
        righe.append(dict(c=c, n=len(c.voci), totale=totale_pdf,
                          totale_simi=totale_simi, totale_non_simi=totale_non_simi))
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
    m = db.scalar(select(Mese).where(Mese.anno == c.anno, Mese.mese == c.mese))
    riep = calcola_mese(db, m)[0] if m else []
    confronto = confronto_costi(riep.to_dict("records") if hasattr(riep, "to_dict") else [],
                                 c.voci, nomi_simi(db, m) if m else [])
    chiavi_non_simi = {calcolo.norm_comune(x["nome"]) for x in confronto["non_simi"]}
    voci_non_simi = [v for v in c.voci if calcolo.norm_comune(v.nome) in chiavi_non_simi]
    voci_simi = [v for v in c.voci if calcolo.norm_comune(v.nome) not in chiavi_non_simi]
    totale_simi = sum(v.totale_cent for v in voci_simi) / 100
    totale_non_simi = sum(v.totale_cent for v in voci_non_simi) / 100
    return render(request, "costo.html", u, c=c, voci=voci_simi,
                  voci_non_simi=voci_non_simi, totale=totale_simi,
                  totale_non_simi=totale_non_simi, confronto=confronto)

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
            df.to_excel(w, sheet_name="Costo dipendenti", index=False)
            ws = w.book["Costo dipendenti"]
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
    flash(request, f"Costi di {etichetta} eliminati.")
    return vai("/costi")
