"""Riepilogo annuale."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from .. import calcolo
from ..confronto import ORE_E_COSTO, SOLO_ORE, Archivio, confronto_costi
from ..web import MESI_IT, get_db, render, utente_corrente

router = APIRouter()


# ------------------------------------------------------------ riepilogo annuale
def _anno(archivio: Archivio, anno: int, con_importi: bool) -> dict:
    mesi = archivio.mesi(anno)
    if not mesi:
        raise HTTPException(404, "Nessun mese caricato per questo anno.")
    riep_m, grp_m, righe_mesi, per_mese = [], [], [], {}
    for m in mesi:
        riep = archivio.riepilogo(m)
        riep_m.append(riep)
        grp_m.append(archivio.per_gruppo(m))
        per_mese[m.mese] = riep
        righe_mesi.append(dict(id=m.id, nome=MESI_IT[m.mese], **calcolo.totali(riep)))
    riep_anno = calcolo.somma_riepiloghi(riep_m)
    grp_anno = calcolo.somma_gruppi(grp_m, archivio.gruppi, set(riep_anno["Collaboratore"]))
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
    archivio = Archivio(db)
    d = _anno(archivio, anno, u.is_admin)
    confronto = None
    costi_anno = []
    if u.is_admin:
        costi_anno = archivio.costi(anno)
        confronto = confronto_costi(d["riep"].to_dict("records"), [])
        # Costi annuali: somma dei soli dipendenti con ore SIMI, mese per mese.
        costi_ammessi = {}
        dipendenti_senza_ore_anno = []
        for cm in costi_anno:
            confronto_mese = archivio.confronto(anno, cm.mese)
            for voce in confronto_mese["righe"]:
                if voce["stato"] == ORE_E_COSTO:
                    chiave = calcolo.norm_comune(voce["nome"])
                    costi_ammessi[chiave] = costi_ammessi.get(chiave, 0.0) + voce["costo"]
            dipendenti_senza_ore_anno.extend(archivio.senza_ore(anno, cm.mese))
        for voce in confronto["righe"]:
            chiave = calcolo.norm_comune(voce["nome"])
            voce["costo"] = round(costi_ammessi.get(chiave, 0.0), 2)
            voce["differenza"] = round(voce["importo"] - voce["costo"], 2)
            voce["stato"] = ORE_E_COSTO if chiave in costi_ammessi else SOLO_ORE
        confronto["tot_costo"] = round(sum(x["costo"] for x in confronto["righe"]), 2)
        confronto["tot_importo"] = round(sum(x["importo"] for x in confronto["righe"]), 2)
        confronto["differenza"] = round(
            confronto["tot_importo"] - confronto["tot_costo"], 2)
        confronto["senza_ore"] = dipendenti_senza_ore_anno
        confronto["tot_senza_ore"] = round(
            sum(x["costo"] for x in dipendenti_senza_ore_anno), 2)
    return render(request, "anno.html", u, anno=anno, righe_mesi=d["righe_mesi"],
                  tot=d["tot"], riep=d["riep"].to_dict("records"),
                  gruppi=d["gruppi"].to_dict("records"),
                  matrice=d["matrice"].to_dict("records"), mesi_abb=calcolo.MESI_ABB,
                  confronto=confronto, mesi_costi=len(costi_anno),
                  mesi_importi=len(d["righe_mesi"]))

@router.get("/anni/{anno}/esporta.xlsx")
def esporta_anno(anno: int, u=Depends(utente_corrente), db=Depends(get_db)):
    d = _anno(Archivio(db), anno, u.is_admin)
    corpo = calcolo.esporta_xlsx_anno(
        anno, calcolo.tabella_mesi(d["righe_mesi"], u.is_admin), d["matrice"],
        d["riep"], d["gruppi"], u.is_admin)
    return Response(
        corpo, headers={"Content-Disposition": f'attachment; filename="Riepilogo_{anno}.xlsx"'},
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
