"""Dashboard annuale: importi calcolati, costi e anomalie."""
from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request

from .. import calcolo
from ..confronto import Archivio, copertura
from ..web import MESI_IT, get_db, render, utente_corrente

router = APIRouter()


# ------------------------------------------------------------- dashboard
@router.get("/dashboard")
def dashboard(request: Request, anno: int | None = None,
              u=Depends(utente_corrente), db=Depends(get_db)):
    """Dashboard: caricamento export per tutti e riepiloghi economici per gli amministratori."""
    if not u.is_admin:
        archivio = Archivio(db)
        confronti_attivita = []
        for m in archivio.mesi():
            tot = calcolo.totali(archivio.riepilogo(m))
            precedente = (archivio.mese(m.anno - 1, 12) if m.mese == 1
                          else archivio.mese(m.anno, m.mese - 1))
            if precedente is not None:
                tot_prec = calcolo.totali(archivio.riepilogo(precedente))
                var_ore = float(tot.get("ore", 0) or 0) - float(tot_prec.get("ore", 0) or 0)
                var_collaboratori = (int(tot.get("collaboratori", 0) or 0)
                                     - int(tot_prec.get("collaboratori", 0) or 0))
            else:
                var_ore = var_collaboratori = None
            confronti_attivita.append(dict(
                nome=f"{MESI_IT[m.mese]} {m.anno}",
                collaboratori=int(tot.get("collaboratori", 0) or 0),
                ore=float(tot.get("ore", 0) or 0),
                var_collaboratori=var_collaboratori, var_ore=var_ore,
                ha_precedente=precedente is not None))
        return render(request, "dashboard.html", u,
                      confronti_attivita=confronti_attivita)
    archivio = Archivio(db)
    anni = sorted({m.anno for m in archivio.mesi()} | {c.anno for c in archivio.costi()})
    if not anni:
        anni = [date.today().year]
    if anno not in anni:
        anno = anni[-1]

    dati = {n: dict(importi=0.0, costi=0.0, senza_ore=0.0, ha_importi=False, ha_costi=False)
            for n in range(1, 13)}
    dipendenti = {}
    dipendenti_senza_ore = []
    for m in archivio.mesi(anno):
        riep = archivio.riepilogo(m)
        dati[m.mese]["importi"] = float(calcolo.totali(riep).get("totale", 0.0))
        dati[m.mese]["ha_importi"] = True
        for r in riep.to_dict("records"):
            nome = str(r.get("Collaboratore", "")).strip()
            if not nome:
                continue
            voce = dipendenti.setdefault(calcolo.chiave_nome(nome), dict(
                nome=nome, sede=0.0, trasferte=0.0, totale=0.0))
            voce["sede"] += float(r.get("Importo sede", 0.0) or 0.0)
            voce["trasferte"] += float(r.get("Importo trasferta", 0.0) or 0.0)
            voce["totale"] += float(r.get("Importo totale", 0.0) or 0.0)
    for cm in archivio.costi(anno):
        confronto = archivio.confronto(anno, cm.mese)
        dati[cm.mese]["costi"] = confronto["tot_costo"]
        dati[cm.mese]["ha_costi"] = True
        dati[cm.mese]["senza_ore"] = confronto["tot_senza_ore"]
        dipendenti_senza_ore.extend(archivio.senza_ore(anno, cm.mese))
    # Prima le anomalie dei mesi con export SIMI, poi i PDF senza riepilogo.
    periodi = archivio.periodi(anno)
    anomalie = ([a for n in periodi if archivio.mese(anno, n) for a in archivio.anomalie(anno, n)]
                + [a for n in periodi if not archivio.mese(anno, n)
                   for a in archivio.anomalie(anno, n)])

    mesi = []
    grafico = []
    tot_importi = sum(v["importi"] for v in dati.values())
    tot_costi = sum(v["costi"] for v in dati.values())
    max_valore = max([v["importi"] for v in dati.values()] +
                     [v["costi"] for v in dati.values()] + [1.0])
    for n in range(1, 13):
        v = dati[n]
        differenza_mese = v["importi"] - v["costi"]
        if n == 1:      # gennaio si confronta con dicembre dell'anno prima
            mese_precedente = archivio.mese(anno - 1, 12)
            confronto_precedente = archivio.confronto(anno - 1, 12)
            importi_precedenti = (float(calcolo.totali(archivio.riepilogo(mese_precedente))
                                        .get("totale", 0.0))
                                  if mese_precedente is not None else None)
            costi_precedenti = (confronto_precedente["tot_costo"]
                                if confronto_precedente is not None else None)
            ha_importi_precedenti = mese_precedente is not None
            ha_costi_precedenti = confronto_precedente is not None
        else:
            vp = dati[n - 1]
            importi_precedenti = vp["importi"] if vp["ha_importi"] else None
            costi_precedenti = vp["costi"] if vp["ha_costi"] else None
            ha_importi_precedenti = vp["ha_importi"]
            ha_costi_precedenti = vp["ha_costi"]
        var_importi = (v["importi"] - importi_precedenti
                        if v["ha_importi"] and ha_importi_precedenti else None)
        var_costi = (v["costi"] - costi_precedenti
                     if v["ha_costi"] and ha_costi_precedenti else None)
        perc_importi = (var_importi / importi_precedenti * 100
                        if var_importi is not None and importi_precedenti != 0 else None)
        perc_costi = (var_costi / costi_precedenti * 100
                      if var_costi is not None and costi_precedenti != 0 else None)
        mesi.append(dict(
            nome=MESI_IT[n], importi=v["importi"], costi=v["costi"],
            senza_ore=v["senza_ore"], copertura=copertura(v["ha_importi"], v["ha_costi"]),
            differenza=differenza_mese, ha_importi=v["ha_importi"],
            ha_costi=v["ha_costi"], var_importi=var_importi,
            perc_importi=perc_importi, var_costi=var_costi,
            perc_costi=perc_costi))
        h_importi = round(v["importi"] / max_valore * 150)
        h_costi = round(v["costi"] / max_valore * 150)
        grafico.append(dict(
            x=34 + (n - 1) * 55, y_importi=180 - h_importi,
            h_importi=h_importi, y_costi=180 - h_costi,
            h_costi=h_costi, sigla=MESI_IT[n][:3]))

    classifica = [
        dict(nome=v["nome"], nome_url=quote(v["nome"], safe=""),
             sede=round(v["sede"], 2), trasferte=round(v["trasferte"], 2),
             totale=round(v["totale"], 2))
        for v in sorted(dipendenti.values(), key=lambda v: v["totale"], reverse=True)[:10]
    ]
    return render(
        request, "dashboard.html", u, anno=anno, anni=anni, mesi=mesi,
        grafico=grafico, classifica=classifica, n_dipendenti=len(dipendenti),
        tot_importi=tot_importi, tot_costi=tot_costi,
        differenza=tot_importi - tot_costi,
        mesi_importi=sum(1 for v in dati.values() if v["ha_importi"]),
        mesi_costi=sum(1 for v in dati.values() if v["ha_costi"]),
        anomalie=anomalie[:100], n_anomalie=len(anomalie),
        dipendenti_senza_ore=dipendenti_senza_ore,
        tot_senza_ore=round(sum(x["costo"] for x in dipendenti_senza_ore), 2))
