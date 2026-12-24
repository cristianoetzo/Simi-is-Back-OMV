"""Elenco lavoratori e scheda del singolo lavoratore."""
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select

from .. import calcolo, zone as zone_mod
from ..confronto import ORE_E_COSTO, SOLO_COSTO, SOLO_ORE, Archivio
from ..models import CostoMese, Mese, Riga, SceltaTrasferta
from ..servizi import gruppi_dict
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

def _lavoratori_senza_ore(archivio: Archivio, anno: int | None, con_ore: set[str],
                          con_costi: bool) -> list[dict]:
    """Chi compare nell'export SIMI o nei PDF dei costi ma non ha ore nel periodo.

    I PDF dei costi sono riservati agli amministratori: senza `con_costi` non si leggono."""
    trovati = {}

    def voce(nome):
        chiave = calcolo.norm_comune(nome)
        if not chiave or chiave in con_ore:
            return None
        return trovati.setdefault(chiave, dict(nome=nome.strip(), mesi_costo=0, costo=0.0))

    for m in archivio.mesi(anno):
        for nome in archivio.nomi_simi(m):
            voce(nome)
    if con_costi:
        for c in archivio.costi(anno):
            mesi_visti = set()
            for v in c.voci:
                r = voce(v.nome)
                if r is not None:
                    r["costo"] = round(r["costo"] + v.totale_cent / 100, 2)
                    chiave = calcolo.norm_comune(v.nome)
                    r["mesi_costo"] += chiave not in mesi_visti
                    mesi_visti.add(chiave)
    return sorted(trovati.values(), key=lambda r: r["nome"].casefold())

def _senza_importi_dict(d: dict) -> dict:
    return {k: v for k, v in d.items() if not k.startswith("Importo")}

@router.get("/lavoratori")
def elenco_lavoratori(request: Request, q: str = "", anno: str = "",
                      u=Depends(utente_corrente), db=Depends(get_db)):
    lista = _riepiloghi_mesi(db)
    archivio = Archivio(db)
    anni = {m.anno for m, _ in lista}
    if u.is_admin:
        anni |= {c.anno for c in archivio.costi()}
    anni = sorted(anni, reverse=True)
    sel = int(anno) if anno.isdigit() and int(anno) in anni else None
    parti = [r for m, r in lista if sel is None or m.anno == sel]
    tot = calcolo.somma_riepiloghi(parti)
    mesi_n = {}
    for r in parti:
        for n in r["Collaboratore"]:
            chiave = calcolo.chiave_nome(n)
            mesi_n[chiave] = mesi_n.get(chiave, 0) + 1
    gruppi = gruppi_dict(db)
    qn = calcolo.norm_comune(q)
    righe = []
    for r in tot.to_dict("records"):
        nome = r["Collaboratore"]
        if qn and qn not in calcolo.norm_comune(nome):
            continue
        r["Mesi"] = mesi_n.get(calcolo.chiave_nome(nome), 0)
        r["Gruppi"] = ", ".join(sorted(g for g, membri in gruppi.items()
                                       if calcolo.norm_comune(nome) in membri))
        righe.append(r if u.is_admin else _senza_importi_dict(r))
    con_ore = {calcolo.norm_comune(n) for n in tot["Collaboratore"]}
    senza_ore = [r for r in _lavoratori_senza_ore(archivio, sel, con_ore, u.is_admin)
                 if qn in calcolo.norm_comune(r["nome"])]
    return render(request, "lavoratori.html", u, lavoratori=righe, senza_ore=senza_ore, anni=anni, anno=sel,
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
                "mese": m, "riep": r, "attivita": True,
                "costo": 0.0, "costo_senza_ore": 0.0,
                "pdf_presente": False, "dipendente_nel_pdf": False}
            tutti_riepiloghi.append(r)

    if con_importi:
        for c in db.scalars(select(CostoMese).order_by(CostoMese.anno, CostoMese.mese)):
            periodo = per_anno.setdefault(c.anno, {}).get(c.mese)
            if periodo is None:
                mese_simi = db.scalar(select(Mese).where(
                    Mese.anno == c.anno, Mese.mese == c.mese))
                periodo = {"mese": mese_simi, "riep": None, "attivita": False,
                           "costo": 0.0, "costo_senza_ore": 0.0, "pdf_presente": False,
                           "dipendente_nel_pdf": False}
                per_anno[c.anno][c.mese] = periodo
            periodo["pdf_presente"] = True
            # Un dipendente può avere più matricole nello stesso PDF: si sommano.
            centesimi = [v.totale_cent for v in c.voci
                         if calcolo.norm_comune(v.nome) == chiave_nome]
            if centesimi:
                costo_voce = sum(centesimi) / 100
                if periodo["attivita"]:
                    periodo["costo"] = costo_voce
                    periodo["dipendente_nel_pdf"] = True
                else:
                    periodo["costo_senza_ore"] = costo_voce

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
        costo_senza_ore_anno = 0.0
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
                costo_senza_ore_anno += round(p.get("costo_senza_ore", 0.0), 2)
                costo_anno += costo
                if p["pdf_presente"]:
                    mesi_costi += 1
                if attivita and p["dipendente_nel_pdf"]:
                    mesi_confrontati += 1
                if not p["pdf_presente"]:
                    stato = "PDF costi non caricato"
                elif attivita and p["dipendente_nel_pdf"]:
                    stato = ORE_E_COSTO
                elif attivita:
                    stato = SOLO_ORE
                elif p.get("costo_senza_ore", 0) > 0:
                    stato = SOLO_COSTO
                else:
                    stato = "Né ore né costo"
                record.update(costo_pdf=costo,
                              costo_senza_ore=round(p.get("costo_senza_ore", 0.0), 2),
                              differenza=round(float(record.get("Importo totale", 0) or 0) - costo, 2),
                              stato_confronto=stato)
            righe.append(pulisci(record))
            tutti_periodi.append(p)

        tot = totale_attivita(riepiloghi_anno)
        if con_importi:
            importo_anno = float(tot.get("Importo totale", 0) or 0)
            tot.update(costo_pdf=round(costo_anno, 2),
                       costo_senza_ore=round(costo_senza_ore_anno, 2),
                       differenza=round(importo_anno - costo_anno, 2))
        anni.append(dict(anno=anno, righe=righe, tot=pulisci(tot),
                         mesi_costi=mesi_costi, mesi_importi=mesi_importi,
                         mesi_confrontati=mesi_confrontati))

    complessivo = totale_attivita(tutti_riepiloghi)
    if con_importi:
        costo_totale = round(sum(p["costo"] for p in tutti_periodi), 2)
        importo_totale = float(complessivo.get("Importo totale", 0) or 0)
        complessivo.update(costo_pdf=costo_totale,
                           costo_senza_ore=round(sum(
                               float(p.get("costo_senza_ore", 0.0) or 0.0)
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
