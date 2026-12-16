"""Dashboard annuale: importi calcolati, costi e anomalie."""
from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from .. import calcolo
from ..models import CostoMese, Mese
from ..servizi import calcola_mese, confronto_costi, nomi_simi
from ..web import MESI_IT, euro, get_db, render, utente_corrente

router = APIRouter()


# ------------------------------------------------------------- dashboard
@router.get("/dashboard")
def dashboard(request: Request, anno: int | None = None,
              u=Depends(utente_corrente), db=Depends(get_db)):
    """Dashboard: caricamento export per tutti e riepiloghi economici per gli amministratori."""
    if not u.is_admin:
        archivio_operatore = db.scalars(
            select(Mese).order_by(Mese.anno, Mese.mese)).all()
        dati_attivita = {(m.anno, m.mese): m for m in archivio_operatore}
        confronti_attivita = []
        for m in archivio_operatore:
            riep, _, _ = calcola_mese(db, m)
            tot = calcolo.totali(riep)
            periodo_precedente = (m.anno - 1, 12) if m.mese == 1 else (m.anno, m.mese - 1)
            precedente = dati_attivita.get(periodo_precedente)
            if precedente is not None:
                riep_prec, _, _ = calcola_mese(db, precedente)
                tot_prec = calcolo.totali(riep_prec)
                var_ore = float(tot.get("ore", 0) or 0) - float(tot_prec.get("ore", 0) or 0)
                var_collaboratori = int(tot.get("collaboratori", 0) or 0) - int(tot_prec.get("collaboratori", 0) or 0)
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
    mesi_archivio = db.scalars(select(Mese).order_by(Mese.anno, Mese.mese)).all()
    costi_archivio = db.scalars(select(CostoMese).order_by(
        CostoMese.anno, CostoMese.mese)).all()
    anni = sorted({m.anno for m in mesi_archivio} |
                  {c.anno for c in costi_archivio})
    if not anni:
        anni = [date.today().year]
    if anno not in anni:
        anno = anni[-1]

    mesi_anno = [m for m in mesi_archivio if m.anno == anno]
    costi_anno = [c for c in costi_archivio if c.anno == anno]
    dati = {n: dict(importi=0.0, costi=0.0, ha_importi=False, ha_costi=False)
            for n in range(1, 13)}
    dipendenti = {}
    anomalie = []
    costi_per_mese = {c.mese: c for c in costi_anno}
    mesi_per_numero = {m.mese: m for m in mesi_anno}

    for m in mesi_anno:
        riep, _, _ = calcola_mese(db, m)
        tot = calcolo.totali(riep)
        dati[m.mese]["importi"] = float(tot.get("totale", 0.0))
        dati[m.mese]["ha_importi"] = True
        for r in riep.to_dict("records"):
            nome = str(r.get("Collaboratore", "")).strip()
            if not nome:
                continue
            voce = dipendenti.setdefault(nome, dict(sede=0.0, trasferte=0.0, totale=0.0))
            voce["sede"] += float(r.get("Importo sede", 0.0) or 0.0)
            voce["trasferte"] += float(r.get("Importo trasferta", 0.0) or 0.0)
            voce["totale"] += float(r.get("Importo totale", 0.0) or 0.0)

        cm = costi_per_mese.get(m.mese)
        if cm is None:
            anomalie.append(dict(tipo="PDF costi mancante",
                periodo=f"{MESI_IT[m.mese]} {m.anno}", dipendente="",
                dettaglio="È presente il riepilogo, ma non il PDF dei costi.",
                url=f"/mesi/{m.id}"))
        else:
            confronto_mese = confronto_costi(riep.to_dict("records"), cm.voci, nomi_simi(db, m))
            for voce in confronto_mese["righe"]:
                if voce["stato"] != "OK":
                    anomalie.append(dict(tipo=voce["stato"],
                        periodo=f"{MESI_IT[m.mese]} {m.anno}", dipendente=voce["nome"],
                        dettaglio="Dipendente presente solo in uno dei due archivi.",
                        url=f"/mesi/{m.id}"))
                elif abs(voce["differenza"]) > 0.01:
                    anomalie.append(dict(tipo="Differenza importi",
                        periodo=f"{MESI_IT[m.mese]} {m.anno}", dipendente=voce["nome"],
                        dettaglio=f"Scostamento: € {euro(voce['differenza'])}.",
                        url=f"/mesi/{m.id}"))

    dipendenti_non_simi = []
    for cm in costi_anno:
        mese_simi = mesi_per_numero.get(cm.mese)
        if mese_simi is not None:
            riep_simi, _, _ = calcola_mese(db, mese_simi)
            confronto_simi = confronto_costi(riep_simi.to_dict("records"), cm.voci, nomi_simi(db, mese_simi))
        else:
            confronto_simi = confronto_costi([], cm.voci)
        dati[cm.mese]["costi"] = confronto_simi["tot_costo"]
        dati[cm.mese]["ha_costi"] = True
        for voce in confronto_simi["non_simi"]:
            dipendenti_non_simi.append(dict(
                periodo=f"{MESI_IT[cm.mese]} {cm.anno}",
                nome=voce["nome"], costo=voce["costo"]))
        if mese_simi is None:
            anomalie.append(dict(tipo="Riepilogo ore mancante",
                periodo=f"{MESI_IT[cm.mese]} {cm.anno}", dipendente="",
                dettaglio="È presente il PDF dei costi, ma non il riepilogo mensile.",
                url=f"/costi/{cm.id}"))

    mesi = []
    grafico = []
    tot_importi = sum(v["importi"] for v in dati.values())
    tot_costi = sum(v["costi"] for v in dati.values())
    max_valore = max([v["importi"] for v in dati.values()] +
                     [v["costi"] for v in dati.values()] + [1.0])
    for n in range(1, 13):
        v = dati[n]
        differenza_mese = v["importi"] - v["costi"]
        if n == 1:
            mese_precedente = next((x for x in mesi_archivio
                if x.anno == anno - 1 and x.mese == 12), None)
            costo_precedente = next((x for x in costi_archivio
                if x.anno == anno - 1 and x.mese == 12), None)
            if mese_precedente is not None:
                riep_precedente, _, _ = calcola_mese(db, mese_precedente)
                importi_precedenti = float(calcolo.totali(riep_precedente).get("totale", 0.0))
            else:
                importi_precedenti = None
            if costo_precedente is not None:
                if mese_precedente is not None:
                    riep_prec, _, _ = calcola_mese(db, mese_precedente)
                    costi_precedenti = confronto_costi(
                        riep_prec.to_dict("records"), costo_precedente.voci,
                        nomi_simi(db, mese_precedente))["tot_costo"]
                else:
                    costi_precedenti = 0.0
            else:
                costi_precedenti = None
            ha_importi_precedenti = mese_precedente is not None
            ha_costi_precedenti = costo_precedente is not None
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
        dict(nome=nome, nome_url=quote(nome, safe=""),
             sede=round(v["sede"], 2), trasferte=round(v["trasferte"], 2),
             totale=round(v["totale"], 2))
        for nome, v in sorted(dipendenti.items(),
                              key=lambda item: item[1]["totale"], reverse=True)[:10]
    ]
    return render(
        request, "dashboard.html", u, anno=anno, anni=anni, mesi=mesi,
        grafico=grafico, classifica=classifica, n_dipendenti=len(dipendenti),
        tot_importi=tot_importi, tot_costi=tot_costi,
        differenza=tot_importi - tot_costi,
        mesi_importi=sum(1 for v in dati.values() if v["ha_importi"]),
        mesi_costi=sum(1 for v in dati.values() if v["ha_costi"]),
        anomalie=anomalie[:100], n_anomalie=len(anomalie),
        dipendenti_non_simi=sorted(dipendenti_non_simi,
            key=lambda x: (x["periodo"], x["nome"].casefold())))
