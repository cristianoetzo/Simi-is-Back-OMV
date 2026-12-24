"""Dashboard annuale: importi calcolati, costi e anomalie."""
from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request

from .. import calcolo
from ..confronto import Archivio, copertura
from ..web import MESI_IT, get_db, render, utente_corrente

router = APIRouter()


# ------------------------------------------------------------- dashboard
def _attivita(archivio: Archivio) -> list[dict]:
    """Ore e collaboratori di ogni mese, con la variazione sul mese precedente."""
    out = []
    for m in archivio.mesi():
        tot = calcolo.totali(archivio.riepilogo(m))
        precedente = archivio.mese(*_mese_prima(m.anno, m.mese))
        prec = calcolo.totali(archivio.riepilogo(precedente)) if precedente else None
        out.append(dict(
            nome=f"{MESI_IT[m.mese]} {m.anno}",
            collaboratori=tot["collaboratori"], ore=tot["ore"],
            var_collaboratori=tot["collaboratori"] - prec["collaboratori"] if prec else None,
            var_ore=tot["ore"] - prec["ore"] if prec else None,
            ha_precedente=prec is not None))
    return out


def _mese_prima(anno: int, n: int) -> tuple[int, int]:
    return (anno - 1, 12) if n == 1 else (anno, n - 1)


def _valori(archivio: Archivio, anno: int, n: int) -> dict:
    """Importi e costi di un mese; None dove manca l'export SIMI o il PDF."""
    m, confronto = archivio.mese(anno, n), archivio.confronto(anno, n)
    return dict(importi=calcolo.totali(archivio.riepilogo(m))["totale"] if m else None,
                costi=confronto["tot_costo"] if confronto else None,
                senza_ore=confronto["tot_senza_ore"] if confronto else 0.0)


def _variazione(attuale: float | None, precedente: float | None) -> tuple:
    """(differenza, percentuale) sul mese precedente; None dove non si può calcolare."""
    if attuale is None or precedente is None:
        return None, None
    differenza = attuale - precedente
    return differenza, differenza / precedente * 100 if precedente else None


def _riga_mese(archivio: Archivio, anno: int, n: int) -> dict:
    v, prima = _valori(archivio, anno, n), _valori(archivio, *_mese_prima(anno, n))
    var_importi, perc_importi = _variazione(v["importi"], prima["importi"])
    var_costi, perc_costi = _variazione(v["costi"], prima["costi"])
    ha_importi, ha_costi = v["importi"] is not None, v["costi"] is not None
    importi, costi = v["importi"] or 0.0, v["costi"] or 0.0
    return dict(
        nome=MESI_IT[n], importi=importi, costi=costi, senza_ore=v["senza_ore"],
        copertura=copertura(ha_importi, ha_costi), differenza=importi - costi,
        ha_importi=ha_importi, ha_costi=ha_costi, var_importi=var_importi,
        perc_importi=perc_importi, var_costi=var_costi, perc_costi=perc_costi)


def _grafico(mesi: list[dict]) -> list[dict]:
    """Posizione e altezza delle barre (area di 150 punti con base a 180)."""
    massimo = max([m["importi"] for m in mesi] + [m["costi"] for m in mesi] + [1.0])
    barre = []
    for i, m in enumerate(mesi):
        h_importi = round(m["importi"] / massimo * 150)
        h_costi = round(m["costi"] / massimo * 150)
        barre.append(dict(x=34 + i * 55, y_importi=180 - h_importi, h_importi=h_importi,
                          y_costi=180 - h_costi, h_costi=h_costi, sigla=m["nome"][:3]))
    return barre


def _importi_dipendenti(archivio: Archivio, anno: int) -> list[dict]:
    """Importi dell'anno per dipendente, dal più alto."""
    somme = calcolo.somma_riepiloghi([archivio.riepilogo(m) for m in archivio.mesi(anno)])
    righe = [dict(nome=r["Collaboratore"], nome_url=quote(r["Collaboratore"], safe=""),
                  sede=r["Importo sede"], trasferte=r["Importo trasferta"],
                  totale=r["Importo totale"]) for r in somme.to_dict("records")]
    return sorted(righe, key=lambda r: r["totale"], reverse=True)


@router.get("/dashboard")
def dashboard(request: Request, anno: int | None = None,
              u=Depends(utente_corrente), db=Depends(get_db)):
    """Dashboard: caricamento export per tutti e riepiloghi economici per gli amministratori."""
    archivio = Archivio(db)
    if not u.is_admin:
        return render(request, "dashboard.html", u, confronti_attivita=_attivita(archivio))
    anni = archivio.anni() or [date.today().year]
    if anno not in anni:
        anno = anni[-1]

    mesi = [_riga_mese(archivio, anno, n) for n in range(1, 13)]
    dipendenti = _importi_dipendenti(archivio, anno)
    periodi = archivio.periodi(anno)
    # Prima le anomalie dei mesi con export SIMI, poi i PDF senza riepilogo.
    ordinati = sorted(periodi, key=lambda n: archivio.mese(anno, n) is None)
    anomalie = [a for n in ordinati for a in archivio.anomalie(anno, n)]
    senza_ore = [d for n in periodi for d in archivio.senza_ore(anno, n)]
    tot_importi, tot_costi = sum(m["importi"] for m in mesi), sum(m["costi"] for m in mesi)
    return render(
        request, "dashboard.html", u, anno=anno, anni=anni, mesi=mesi,
        grafico=_grafico(mesi), classifica=dipendenti[:10], n_dipendenti=len(dipendenti),
        tot_importi=tot_importi, tot_costi=tot_costi, differenza=tot_importi - tot_costi,
        mesi_importi=sum(m["ha_importi"] for m in mesi),
        mesi_costi=sum(m["ha_costi"] for m in mesi),
        anomalie=anomalie[:100], n_anomalie=len(anomalie), dipendenti_senza_ore=senza_ore,
        tot_senza_ore=round(sum(x["costo"] for x in senza_ore), 2))
