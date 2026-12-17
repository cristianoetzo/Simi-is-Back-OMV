"""Note spese mensili: caricamento dell'export Excel, riepiloghi ed esportazione.

Dati riservati agli amministratori, come i costi dei dipendenti.
"""
import io
import os
from collections import defaultdict

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import select

from .. import calcolo, config, spese as spese_mod
from ..models import SpesaVoce, SpeseMese
from ..web import MESI_IT, controlla_csrf, euro, flash, get_db, render, solo_admin, vai

router = APIRouter()


def _spese_o_404(db, sid: int) -> SpeseMese:
    s = db.get(SpeseMese, sid)
    if s is None:
        raise HTTPException(404, "Mese delle spese non trovato.")
    return s


def _totali(voci) -> dict:
    costo = sum(v.costo_cent for v in voci)
    rimborsato = sum(v.rimborsabile_cent for v in voci)
    return dict(n=len(voci), costo=costo / 100, rimborsato=rimborsato / 100,
                azienda=(costo - rimborsato) / 100)


def _raggruppa(voci, chiave) -> list[dict]:
    gruppi = defaultdict(list)
    for v in voci:
        gruppi[chiave(v)].append(v)
    return [dict(nome=k, **_totali(g)) for k, g in sorted(gruppi.items(), key=lambda x: x[0].casefold())]


@router.get("/spese")
def elenco_spese(request: Request, u=Depends(solo_admin), db=Depends(get_db)):
    mesi = db.scalars(select(SpeseMese).order_by(SpeseMese.anno.desc(), SpeseMese.mese.desc())).all()
    righe = [dict(s=s, dipendenti=len({v.dipendente_norm for v in s.voci}), **_totali(s.voci))
             for s in mesi]
    return render(request, "spese.html", u, mesi=righe)


@router.post("/spese/carica")
def carica_spese(request: Request, file: UploadFile = File(...), csrf: str = Form(""),
                 sostituisci: str | None = Form(None), u=Depends(solo_admin),
                 db=Depends(get_db)):
    controlla_csrf(request, csrf)
    limite = config.max_upload_bytes()
    contenuto = file.file.read(limite + 1)
    nome_file = os.path.basename(file.filename or "spese.xlsx")
    if not contenuto:
        flash(request, "Seleziona un file Excel da caricare.", "errore")
        return vai("/spese")
    if len(contenuto) > limite:
        flash(request, f"File troppo grande (massimo {limite // 1024 // 1024} MB).", "errore")
        return vai("/spese")
    if not nome_file.lower().endswith((".xlsx", ".xlsm")):
        flash(request, "Formato non supportato: carica il file .xlsx delle note spese.", "errore")
        return vai("/spese")
    try:
        est = spese_mod.leggi_excel(contenuto, nome_file)
    except spese_mod.ErroreSpese as ex:
        flash(request, str(ex), "errore")
        return vai("/spese")
    etichetta = f"{MESI_IT[est['mese']]} {est['anno']}"
    esistente = db.scalar(select(SpeseMese).where(SpeseMese.anno == est["anno"],
                                                   SpeseMese.mese == est["mese"]))
    if esistente and not sostituisci:
        flash(request, f"Le spese di {etichetta} sono già presenti: spunta «Sostituisci» "
                       "per ricaricarle.", "errore")
        return vai("/spese")
    if esistente:
        db.delete(esistente)
        db.flush()
    nuovo = SpeseMese(anno=est["anno"], mese=est["mese"], ditta=est["ditta"][:200],
                      nome_file=nome_file[:255], caricato_da=u.username)
    nuovo.voci = [SpesaVoce(dipendente_norm=calcolo.norm_comune(v["dipendente"]), **v)
                  for v in est["voci"]]
    db.add(nuovo)
    db.commit()
    t = _totali(nuovo.voci)
    flash(request, f"Caricate le spese di {etichetta}: {t['n']} voci, totale € {euro(t['costo'])} "
                   f"(azienda € {euro(t['azienda'])}, rimborsi in busta paga € {euro(t['rimborsato'])}).")
    return vai(f"/spese/{nuovo.id}")


@router.get("/spese/{sid}")
def dettaglio_spese(sid: int, request: Request, u=Depends(solo_admin), db=Depends(get_db)):
    s = _spese_o_404(db, sid)
    return render(request, "spesa.html", u, s=s, totali=_totali(s.voci),
                  per_dipendente=_raggruppa(s.voci, lambda v: v.dipendente),
                  per_categoria=_raggruppa(s.voci, lambda v: v.categoria))


@router.get("/spese/{sid}/esporta.xlsx")
def esporta_spese(sid: int, u=Depends(solo_admin), db=Depends(get_db)):
    import pandas as pd
    s = _spese_o_404(db, sid)
    voci = pd.DataFrame([dict(Dipendente=v.dipendente, Matricola=v.matricola, Data=v.data,
                              Categoria=v.categoria, Descrizione=v.descrizione,
                              Viaggio=v.viaggio, KM=v.km, **{"Costo (€)": v.costo,
                              "Rimborsato in busta paga (€)": v.rimborsabile,
                              "Pagato dall'azienda (€)": v.costo - v.rimborsabile,
                              "Pagata da": v.pagata_da}) for v in s.voci])

    def tabella(righe, nome):
        return pd.DataFrame([{nome: r["nome"], "Voci": r["n"], "Costo (€)": r["costo"],
                              "Pagato dall'azienda (€)": r["azienda"],
                              "Rimborsato in busta paga (€)": r["rimborsato"]} for r in righe])
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        calcolo._pulisci_testi(tabella(_raggruppa(s.voci, lambda v: v.dipendente), "Dipendente")
                               ).to_excel(w, sheet_name="Per dipendente", index=False)
        calcolo._pulisci_testi(tabella(_raggruppa(s.voci, lambda v: v.categoria), "Categoria")
                               ).to_excel(w, sheet_name="Per categoria", index=False)
        calcolo._pulisci_testi(voci).to_excel(w, sheet_name="Voci", index=False)
        for ws in w.book.worksheets:
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(50, (
                    max(len(str(c.value or "")) for c in col) + 3))
                if "(€)" in str(col[0].value):
                    for cella in col[1:]:
                        cella.number_format = "#,##0.00"
    nome = f"Spese_{s.anno}-{s.mese:02d}.xlsx"
    return Response(buf.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{nome}"'})


@router.post("/spese/{sid}/elimina")
def elimina_spese(sid: int, request: Request, csrf: str = Form(""),
                  u=Depends(solo_admin), db=Depends(get_db)):
    controlla_csrf(request, csrf)
    s = _spese_o_404(db, sid)
    etichetta = f"{MESI_IT[s.mese]} {s.anno}"
    db.delete(s)
    db.commit()
    flash(request, f"Spese di {etichetta} eliminate.")
    return vai("/spese")
