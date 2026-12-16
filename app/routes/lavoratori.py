"""Elenco lavoratori e scheda del singolo lavoratore."""
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select

from .. import calcolo, zone as zone_mod
from ..models import CostoMese, Mese, Riga, SceltaTrasferta
from ..servizi import gruppi_dict, nomi_simi
from ..web import MESI_IT, get_db, render, utente_corrente

router = APIRouter()


# ------------------------------------------------------------- lavoratori
def _riepiloghi_mesi(db) -> list:
    """[(Mese, riepilogo)] di tutti i mesi, dal più vecchio."""
    zone = zone_mod.mappa_zone(db)
    out = []
    for m in db.scalars(select(Mese).order_by(Mese.anno, Mese.mese)):
        righe = db.scalars(select(Riga).where(Riga.mese_id == m.id)).all()
        scelte = db.scalars(
            select(SceltaTrasferta).where(SceltaTrasferta.mese_id == m.id)).all()
        out.append((m, calcolo.calcola_mese(m, righe, scelte, zone)[0]))
    return out

def _senza_importi_dict(d: dict) -> dict:
    return {k: v for k, v in d.items() if not k.startswith("Importo")}

@router.get("/lavoratori")
def elenco_lavoratori(request: Request, q: str = "", anno: str = "",
                      u=Depends(utente_corrente), db=Depends(get_db)):
    lista = _riepiloghi_mesi(db)
    anni = sorted({m.anno for m, _ in lista}, reverse=True)
    sel = int(anno) if anno.isdigit() and int(anno) in anni else None
    parti = [r for m, r in lista if sel is None or m.anno == sel]
    tot = calcolo.somma_riepiloghi(parti)
    mesi_n = {}
    for r in parti:
        for n in r["Collaboratore"]:
            mesi_n[n] = mesi_n.get(n, 0) + 1
    gruppi = gruppi_dict(db)
    qn = calcolo.norm_comune(q)
    righe = []
    for r in tot.to_dict("records"):
        nome = r["Collaboratore"]
        if qn and qn not in calcolo.norm_comune(nome):
            continue
        r["Mesi"] = mesi_n.get(nome, 0)
        r["Gruppi"] = ", ".join(sorted(g for g, membri in gruppi.items()
                                       if calcolo.norm_comune(nome) in membri))
        righe.append(r if u.is_admin else _senza_importi_dict(r))
    return render(request, "lavoratori.html", u, lavoratori=righe, anni=anni, anno=sel,
                  q=q[:100])

def _scheda(db, nome: str, con_importi: bool) -> dict:
    """Storico individuale; per gli amministratori include anche il confronto con i PDF."""
    per_anno: dict[int, dict[int, dict]] = {}
    tutti_riepiloghi = []
    chiave_nome = calcolo.norm_comune(nome)
    for m, riep in _riepiloghi_mesi(db):
        r = riep[riep["Collaboratore"].map(calcolo.norm_comune) == chiave_nome]
        if not r.empty:
            per_anno.setdefault(m.anno, {})[m.mese] = {
                "mese": m, "riep": r, "attivita": True, "simi_presente": True,
                "costo": 0.0, "costo_non_simi": 0.0,
                "pdf_presente": False, "dipendente_nel_pdf": False}
            tutti_riepiloghi.append(r)

    if con_importi:
        for c in db.scalars(select(CostoMese).order_by(CostoMese.anno, CostoMese.mese)):
            periodo = per_anno.setdefault(c.anno, {}).get(c.mese)
            if periodo is None:
                mese_simi = db.scalar(select(Mese).where(
                    Mese.anno == c.anno, Mese.mese == c.mese))
                simi_presente = bool(mese_simi and chiave_nome in {
                    calcolo.norm_comune(x) for x in nomi_simi(db, mese_simi)})
                periodo = {"mese": mese_simi, "riep": None, "attivita": False,
                           "simi_presente": simi_presente,
                           "costo": 0.0, "costo_non_simi": 0.0, "pdf_presente": False,
                           "dipendente_nel_pdf": False}
                per_anno[c.anno][c.mese] = periodo
            periodo["pdf_presente"] = True
            voce = next((v for v in c.voci
                         if calcolo.norm_comune(v.nome) == chiave_nome), None)
            if voce is not None:
                costo_voce = float(voce.totale_cent) / 100
                if periodo.get("simi_presente", periodo["attivita"]):
                    periodo["costo"] = costo_voce
                    periodo["dipendente_nel_pdf"] = True
                else:
                    periodo["costo_non_simi"] = costo_voce

    if not nome or not per_anno:
        raise HTTPException(404, "Lavoratore non trovato.")

    def riepilogo_vuoto():
        return {
            "Collaboratore": nome, "Ore lavorate": 0.0, "Ore in sede": 0.0,
            "Ore trasferta": 0.0, "di cui viaggio": 0.0, "Giorni lavorati": 0,
            "Giorni di trasferta": 0, "Importo sede": 0.0,
            "Importo trasferta": 0.0, "Importo totale": 0.0}

    def totale_attivita(lista):
        if not lista:
            return riepilogo_vuoto()
        risultato = calcolo.somma_riepiloghi(lista)
        return (risultato.to_dict("records")[0] if not risultato.empty
                else riepilogo_vuoto())

    pulisci = (lambda d: d) if con_importi else _senza_importi_dict
    anni = []
    tutti_periodi = []
    for anno in sorted(per_anno, reverse=True):
        periodi = per_anno[anno]
        righe = []
        riepiloghi_anno = []
        costo_anno = 0.0
        mesi_costi = 0
        mesi_importi = 0
        mesi_confrontati = 0
        costo_non_simi_anno = 0.0
        for numero in sorted(periodi):
            p = periodi[numero]
            m, riep = p["mese"], p["riep"]
            attivita = p["attivita"]
            if attivita:
                riepiloghi_anno.append(riep)
                mesi_importi += 1
                record = riep.to_dict("records")[0]
            else:
                record = riepilogo_vuoto()
            record = dict(record)
            record["id"] = m.id if m else None
            record["nome"] = MESI_IT[numero]
            if con_importi:
                costo = round(p["costo"], 2)
                costo_non_simi_anno += round(p.get("costo_non_simi", 0.0), 2)
                costo_anno += costo
                if p["pdf_presente"]:
                    mesi_costi += 1
                simi_presente = p.get("simi_presente", attivita)
                if simi_presente and p["dipendente_nel_pdf"]:
                    mesi_confrontati += 1
                if not p["pdf_presente"]:
                    stato = "PDF non caricato"
                elif simi_presente and p["dipendente_nel_pdf"]:
                    stato = "OK"
                elif simi_presente:
                    stato = "Solo importo"
                elif p.get("costo_non_simi", 0) > 0:
                    stato = "Non SIMI · escluso"
                else:
                    stato = "Assente da SIMI"
                record.update(costo_pdf=costo,
                              costo_non_simi=round(p.get("costo_non_simi", 0.0), 2),
                              differenza=round(float(record.get("Importo totale", 0) or 0) - costo, 2),
                              stato_confronto=stato)
            righe.append(pulisci(record))
            tutti_periodi.append(p)

        tot = totale_attivita(riepiloghi_anno)
        if con_importi:
            importo_anno = float(tot.get("Importo totale", 0) or 0)
            tot.update(costo_pdf=round(costo_anno, 2),
                       costo_non_simi=round(costo_non_simi_anno, 2),
                       differenza=round(importo_anno - costo_anno, 2))
        anni.append(dict(anno=anno, righe=righe, tot=pulisci(tot),
                         mesi_costi=mesi_costi, mesi_importi=mesi_importi,
                         mesi_confrontati=mesi_confrontati))

    complessivo = totale_attivita(tutti_riepiloghi)
    if con_importi:
        costo_totale = round(sum(p["costo"] for p in tutti_periodi), 2)
        importo_totale = float(complessivo.get("Importo totale", 0) or 0)
        complessivo.update(costo_pdf=costo_totale,
                           costo_non_simi=round(sum(
                               float(p.get("costo_non_simi", 0.0) or 0.0)
                               for p in tutti_periodi), 2),
                           differenza=round(importo_totale - costo_totale, 2))
    complessivo = pulisci(complessivo)
    gruppi = sorted(g for g, membri in gruppi_dict(db).items()
                    if calcolo.norm_comune(nome) in membri)
    return dict(anni=anni, complessivo=complessivo, gruppi=gruppi,
                n_mesi=sum(1 for p in tutti_periodi if p["attivita"]))

@router.get("/lavoratore")
def scheda_lavoratore(request: Request, nome: str = "", u=Depends(utente_corrente),
                      db=Depends(get_db)):
    nome = nome.strip()[:200]
    return render(request, "lavoratore.html", u, nome=nome, **_scheda(db, nome, u.is_admin))

@router.get("/lavoratore/esporta.xlsx")
def esporta_lavoratore(nome: str = "", u=Depends(utente_corrente), db=Depends(get_db)):
    nome = nome.strip()[:200]
    d = _scheda(db, nome, u.is_admin)
    corpo = calcolo.esporta_xlsx_lavoratore(nome, d["anni"], d["complessivo"], u.is_admin)
    sicuro = re.sub(r"[^A-Za-z0-9]+", "_", calcolo.norm_comune(nome)).strip("_") or "lavoratore"
    return Response(
        corpo, headers={"Content-Disposition": f'attachment; filename="Riepilogo_{sicuro}.xlsx"'},
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
