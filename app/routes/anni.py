"""Riepilogo annuale."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select

from .. import calcolo, zone as zone_mod
from ..models import Mese, Riga, SceltaTrasferta
from ..confronto import Archivio, confronto_costi
from ..servizi import gruppi_dict
from ..web import MESI_IT, get_db, render, utente_corrente

router = APIRouter()


# ------------------------------------------------------------ riepilogo annuale
def _anno(db, anno: int, con_importi: bool) -> dict:
    mesi = db.scalars(select(Mese).where(Mese.anno == anno).order_by(Mese.mese)).all()
    if not mesi:
        raise HTTPException(404, "Nessun mese caricato per questo anno.")
    gruppi, zone = gruppi_dict(db), zone_mod.mappa_zone(db)
    riep_m, grp_m, righe_mesi, per_mese = [], [], [], {}
    for m in mesi:
        righe = db.scalars(select(Riga).where(Riga.mese_id == m.id)).all()
        scelte = db.scalars(
            select(SceltaTrasferta).where(SceltaTrasferta.mese_id == m.id)).all()
        riep, _ = calcolo.calcola_mese(m, righe, scelte, zone)
        riep_m.append(riep)
        grp_m.append(calcolo.aggregati_mese(m, righe, gruppi, scelte, zone))
        per_mese[m.mese] = riep
        righe_mesi.append(dict(id=m.id, nome=MESI_IT[m.mese], **calcolo.totali(riep)))
    riep_anno = calcolo.somma_riepiloghi(riep_m)
    grp_anno = calcolo.somma_gruppi(grp_m, gruppi, set(riep_anno["Collaboratore"]))
    matrice = calcolo.matrice_ore(per_mese)
    tot = calcolo.totali(riep_anno)
    if not con_importi:     # gli importi non lasciano il server per chi non è amministratore
        chiavi = ("collaboratori", "ore", "giorni_lavorati", "giorni")
        tot = {k: tot[k] for k in chiavi}
        righe_mesi = [{k: v for k, v in r.items() if k in ("id", "nome") + chiavi}
                      for r in righe_mesi]
        riep_anno = riep_anno.drop(columns=calcolo.COL_IMPORTI_RIEPILOGO, errors="ignore")
        grp_anno = grp_anno.drop(columns=calcolo.COL_IMPORTI_AGG, errors="ignore")
    return dict(righe_mesi=righe_mesi, tot=tot, riep=riep_anno, gruppi=grp_anno,
                matrice=matrice)

@router.get("/anni/{anno}")
def riepilogo_anno(anno: int, request: Request, u=Depends(utente_corrente),
                   db=Depends(get_db)):
    d = _anno(db, anno, u.is_admin)
    confronto = None
    costi_anno = []
    if u.is_admin:
        archivio = Archivio(db)
        costi_anno = archivio.costi(anno)
        nomi_simi_anno = [n for m in archivio.mesi(anno) for n in archivio.nomi_simi(m)]
        confronto = confronto_costi(d["riep"].to_dict("records"), [], nomi_simi_anno)
        # Costi annuali: somma dei soli dipendenti riconosciuti in SIMI mese per mese.
        costi_ammessi = {}
        dipendenti_non_simi_anno = []
        for cm in costi_anno:
            confronto_mese = archivio.confronto(anno, cm.mese)
            for voce in confronto_mese["righe"]:
                if voce["stato"] == "OK":
                    chiave = calcolo.norm_comune(voce["nome"])
                    costi_ammessi[chiave] = costi_ammessi.get(chiave, 0.0) + voce["costo"]
            for voce in confronto_mese["non_simi"]:
                dipendenti_non_simi_anno.append(dict(
                    periodo=f"{MESI_IT[cm.mese]} {anno}",
                    nome=voce["nome"], costo=voce["costo"]))
        for voce in confronto["righe"]:
            chiave = calcolo.norm_comune(voce["nome"])
            voce["costo"] = round(costi_ammessi.get(chiave, 0.0), 2)
            voce["differenza"] = round(voce["importo"] - voce["costo"], 2)
            voce["stato"] = "OK" if chiave in costi_ammessi else "Solo importo"
        confronto["tot_costo"] = round(sum(x["costo"] for x in confronto["righe"]), 2)
        confronto["tot_importo"] = round(sum(x["importo"] for x in confronto["righe"]), 2)
        confronto["differenza"] = round(
            confronto["tot_importo"] - confronto["tot_costo"], 2)
        confronto["non_simi"] = sorted(dipendenti_non_simi_anno,
            key=lambda x: (x["periodo"], x["nome"].casefold()))
    return render(request, "anno.html", u, anno=anno, righe_mesi=d["righe_mesi"],
                  tot=d["tot"], riep=d["riep"].to_dict("records"),
                  gruppi=d["gruppi"].to_dict("records"),
                  matrice=d["matrice"].to_dict("records"), mesi_abb=calcolo.MESI_ABB,
                  confronto=confronto, mesi_costi=len(costi_anno),
                  mesi_importi=len(d["righe_mesi"]))

@router.get("/anni/{anno}/esporta.xlsx")
def esporta_anno(anno: int, u=Depends(utente_corrente), db=Depends(get_db)):
    d = _anno(db, anno, u.is_admin)
    corpo = calcolo.esporta_xlsx_anno(
        anno, calcolo.tabella_mesi(d["righe_mesi"], u.is_admin), d["matrice"],
        d["riep"], d["gruppi"], u.is_admin)
    return Response(
        corpo, headers={"Content-Disposition": f'attachment; filename="Riepilogo_{anno}.xlsx"'},
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
