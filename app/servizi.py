"""Funzioni di dominio condivise dalle rotte: mesi, importazione e confronto costi."""
import os
import re
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import delete, func, select

from . import calcolo, zone as zone_mod
from .models import Gruppo, Impostazioni, Mese, Riga, SceltaTrasferta, Utente
from .web import MESI_IT

def mese_o_404(db, mese_id: int) -> Mese:
    m = db.get(Mese, mese_id)
    if m is None:
        raise HTTPException(404, "Mese non trovato.")
    return m


def calcola_mese(db, m: Mese):
    righe = db.scalars(select(Riga).where(Riga.mese_id == m.id)).all()
    scelte = db.scalars(select(SceltaTrasferta).where(SceltaTrasferta.mese_id == m.id)).all()
    riep, det = calcolo.calcola_mese(m, righe, scelte, zone_mod.mappa_zone(db))
    return riep, det, scelte

def nomi_simi(db, m: Mese) -> list[str]:
    """Nomi presenti nell'export SIMI, anche se le righe non generano ore calcolate."""
    return db.scalars(select(Riga.collaboratore).where(
        Riga.mese_id == m.id).distinct()).all()


def gruppi_dict(db) -> dict:
    return {g.nome: {x.collaboratore for x in g.membri}
            for g in db.scalars(select(Gruppo).order_by(Gruppo.nome))}


def aggregati(db, m: Mese, con_importi: bool):
    righe = db.scalars(select(Riga).where(Riga.mese_id == m.id)).all()
    scelte = db.scalars(select(SceltaTrasferta).where(SceltaTrasferta.mese_id == m.id)).all()
    per_gruppo = calcolo.aggregati_mese(m, righe, gruppi_dict(db), scelte,
                                        zone_mod.mappa_zone(db))
    if not con_importi:     # gli importi non lasciano il server per chi non è amministratore
        per_gruppo = per_gruppo.drop(columns=calcolo.COL_IMPORTI_AGG, errors="ignore")
    return per_gruppo


def collaboratori_noti(db) -> list[str]:
    return list(db.scalars(select(Riga.collaboratore).distinct().order_by(Riga.collaboratore)))


def nome_gruppo_valido(db, nome: str, escludi_id: int | None = None) -> str:
    """Restituisce il nome pulito o solleva ValueError con un messaggio leggibile."""
    nome = " ".join(nome.split())
    if not nome or len(nome) > 100:
        raise ValueError("Il nome del gruppo deve avere da 1 a 100 caratteri.")
    if nome.casefold() == calcolo.SENZA_GRUPPO.casefold():
        raise ValueError(f"«{calcolo.SENZA_GRUPPO}» è un nome riservato.")
    for g in db.scalars(select(Gruppo)):
        if g.id != escludi_id and g.nome.casefold() == nome.casefold():
            raise ValueError("Esiste già un gruppo con questo nome.")
    return nome


def non_formazione_ricevuta():
    """Condizione SQL: la riga NON è di «Formazione ricevuta»."""
    return func.lower(func.trim(Riga.tipologia_attivita)) != calcolo.FORMAZIONE_RICEVUTA


def formazione_esclusa(db, mese_id: int) -> tuple[int, float]:
    """(righe, ore) di «Formazione ricevuta» di un mese, escluse dal calcolo."""
    n, ore = db.execute(
        select(func.count(), func.coalesce(func.sum(Riga.ore), 0.0))
        .where(Riga.mese_id == mese_id, ~non_formazione_ricevuta())).one()
    return int(n), float(ore)



def tariffe_da_form(sede, g, ca, ss, pred):
    """Valida i parametri; solleva ValueError con un messaggio leggibile."""
    sede = sede.strip()
    if not sede or len(sede) > 100:
        raise ValueError("Indica la città della sede (max 100 caratteri).")
    valori = []
    for nome, v in (("giornaliera", g), ("CA-OR", ca), ("SS-NU", ss)):
        try:
            x = calcolo.numero(v)
        except ValueError:
            raise ValueError(f"Tariffa {nome} non valida.") from None
        if not 0 <= x <= 1_000_000:
            raise ValueError(f"Tariffa {nome} fuori dai limiti consentiti.")
        valori.append(round(x, 2))
    if pred not in calcolo.TARIFFE_TRASF:
        raise ValueError("Tariffa di trasferta predefinita non valida.")
    return sede, *valori, pred


# --------------------------------------------------------------------- importazione
def salva_mese(db, utente: Utente, nome: str, anno: int, mese_n: int, righe_df,
                esistente: Mese | None) -> Mese:
    """Crea (o sostituisce) un mese con le righe date. Non esegue il commit."""
    nome_file = os.path.basename(nome)[:255]
    if esistente:                       # conserva parametri e scelte, sostituisce le righe
        m = esistente
        db.execute(delete(Riga).where(Riga.mese_id == m.id))
        m.nome_file, m.caricato_da, m.caricato_il = nome_file, utente.username, datetime.now()
    else:
        imp = db.get(Impostazioni, 1)
        m = Mese(anno=anno, mese=mese_n, nome_file=nome_file, caricato_da=utente.username,
                 sede=imp.sede, includi_viaggio=imp.includi_viaggio,
                 tariffa_giornaliera=imp.tariffa_giornaliera,
                 tariffa_ca_or=imp.tariffa_ca_or, tariffa_ss_nu=imp.tariffa_ss_nu,
                 tariffa_predefinita=imp.tariffa_predefinita)
        db.add(m)
        db.flush()

    def _hm(v):
        return str(v)[:5] if v is not None else ""

    record = [dict(mese_id=m.id, collaboratore=r["Collaboratore"][:200],
                   data=r["Data"].date(), citta=r["Città"][:200],
                   dalle=_hm(r["Dalle"]), alle=_hm(r["Alle"]),
                   viaggio=bool(r["Viaggio"]), ore=float(r["Ore"]),
                   tipologia_attivita=str(r["TipoAttivita"])[:100])
              for r in righe_df.to_dict("records")]
    db.execute(Riga.__table__.insert(), record)
    db.flush()
    if esistente:  # elimina le scelte riferite a trasferte che non esistono più
        chiavi = {(r["collaboratore"], r["data"], r["citta"]) for r in record}
        for s in db.scalars(select(SceltaTrasferta).where(SceltaTrasferta.mese_id == m.id)):
            if (s.collaboratore, s.data, s.citta) not in chiavi:
                db.delete(s)
    return m


def importa_file(db, utente: Utente, contenuto: bytes, nome: str,
                 sostituisci: bool, periodo: str) -> dict:
    """Salva un export. Un file con più mesi (anche un anno intero) viene diviso: un mese
    per ciascuno. I mesi già presenti si saltano, salvo `sostituisci`. Tutto o niente.

    Restituisce dict(mesi=[Mese], saltati=[(anno, mese)], righe=int, escluse=int).
    """
    valide, scartate = calcolo.prepara(calcolo.leggi_file(contenuto, nome))
    totale = len(valide)
    periodo = (periodo or "").strip()
    if periodo:
        mt = re.fullmatch(r"(\d{4})-(\d{2})", periodo)
        if not mt or not 1 <= int(mt[2]) <= 12:
            raise calcolo.ErroreFile("Mese di riferimento non valido (usa il formato AAAA-MM).")
        valide = valide[(valide["Data"].dt.year == int(mt[1]))
                        & (valide["Data"].dt.month == int(mt[2]))]
        if valide.empty:
            raise calcolo.ErroreFile("Nel file non ci sono righe del mese indicato.")

    mesi, saltati, n_righe = [], [], 0
    for (anno, mese_n) in sorted(calcolo.periodi(valide)):
        sub = valide[(valide["Data"].dt.year == anno) & (valide["Data"].dt.month == mese_n)]
        esistente = db.scalar(select(Mese).where(Mese.anno == anno, Mese.mese == mese_n))
        if esistente and not sostituisci:
            saltati.append((anno, mese_n))
            continue
        mesi.append(salva_mese(db, utente, nome, anno, mese_n, sub, esistente))
        n_righe += len(sub)
    db.commit()
    return dict(mesi=mesi, saltati=saltati, righe=n_righe,
                escluse=len(scartate) + (totale - len(valide)))


def descrivi_periodi(coppie: list[tuple[int, int]]) -> str:
    nomi = [f"{MESI_IT[m]} {a}" for a, m in sorted(coppie)]
    if len(nomi) <= 3:
        return ", ".join(nomi)
    return f"{nomi[0]} … {nomi[-1]} ({len(nomi)} mesi)"


def confronto_costi(riep, voci, nomi_simi=None):
    """Confronta i costi PDF con la lista SIMI; gli assenti SIMI sono separati ed esclusi dai totali."""
    calcolati = {}
    for r in riep:
        nome = str(r.get("Collaboratore", "")).strip()
        chiave = calcolo.norm_comune(nome)
        if chiave:
            voce = calcolati.setdefault(chiave, {"nome": nome, "importo": 0.0})
            voce["importo"] += float(r.get("Importo totale", 0) or 0)
    for nome_simi in (nomi_simi or []):
        nome = str(nome_simi).strip()
        chiave = calcolo.norm_comune(nome)
        if chiave:
            calcolati.setdefault(chiave, {"nome": nome, "importo": 0.0})
    costi = {}
    for v in voci:
        nome = str(v.nome).strip()
        chiave = calcolo.norm_comune(nome)
        if chiave:
            voce = costi.setdefault(chiave, {"nome": nome, "costo": 0.0})
            voce["costo"] += float(v.totale_cent) / 100
    righe = []
    for chiave, a in calcolati.items():
        c = costi.get(chiave)
        importo = round(a["importo"], 2)
        costo = round(c["costo"], 2) if c else 0.0
        righe.append(dict(nome=a["nome"], importo=importo, costo=costo,
                          differenza=round(importo - costo, 2),
                          stato="OK" if c else "Solo importo"))
    non_simi = [
        dict(nome=c["nome"], costo=round(c["costo"], 2))
        for chiave, c in costi.items() if chiave not in calcolati
    ]
    righe.sort(key=lambda x: x["nome"].casefold())
    non_simi.sort(key=lambda x: x["nome"].casefold())
    tot_importo = round(sum(x["importo"] for x in righe), 2)
    tot_costo = round(sum(x["costo"] for x in righe), 2)
    return dict(righe=righe, non_simi=non_simi,
                tot_importo=tot_importo, tot_costo=tot_costo,
                differenza=round(tot_importo - tot_costo, 2),
                n_solo_importo=sum(x["stato"] == "Solo importo" for x in righe),
                n_solo_costo=len(non_simi))
