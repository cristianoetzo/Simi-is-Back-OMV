"""Funzioni di dominio condivise dalle rotte: mesi, importazione e confronto costi."""
import os
import re
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import delete, func, select

from . import calcolo
from .models import (CostoDipendente, Gruppo, GruppoMembro, Impostazioni, Mese, Riga,
                     SceltaTrasferta, SpesaVoce, Utente)
from .web import MESI_IT

def mese_o_404(db, mese_id: int) -> Mese:
    m = db.get(Mese, mese_id)
    if m is None:
        raise HTTPException(404, "Mese non trovato.")
    return m


def righe_e_scelte(db, m: Mese) -> tuple[list, list]:
    """Righe (solo le colonne del calcolo, senza creare un oggetto per riga) e scelte manuali."""
    righe = db.execute(
        select(Riga.collaboratore, Riga.data, Riga.citta, Riga.ore, Riga.viaggio,
               Riga.tipologia_attivita).where(Riga.mese_id == m.id)).all()
    scelte = db.scalars(select(SceltaTrasferta).where(SceltaTrasferta.mese_id == m.id)).all()
    return righe, scelte


def nomi_simi(db, m: Mese) -> list[str]:
    """Nomi presenti nell'export SIMI, anche se le righe non generano ore calcolate."""
    return db.scalars(select(Riga.collaboratore).where(
        Riga.mese_id == m.id).distinct()).all()


def gruppi_dict(db) -> dict:
    """{nome gruppo: {nomi normalizzati dei membri}} (vedi calcolo.norm_comune)."""
    return {g.nome: {x.collaboratore_norm for x in g.membri}
            for g in db.scalars(select(Gruppo).order_by(Gruppo.nome))}


def lavoratori_noti(db) -> tuple[dict[str, str], dict[str, str]]:
    """({chiave: nome} di chi è negli export SIMI, {chiave: nome} di tutti gli altri).

    Gli altri vengono da PDF dei costi, note spese e gruppi: elenco per soli amministratori."""
    def nomi(*colonne):
        return {calcolo.chiave_nome(n): n for c in colonne
                for n in db.scalars(select(c).distinct().order_by(c)) if calcolo.norm_comune(n)}
    simi = nomi(Riga.collaboratore)
    altri = nomi(SpesaVoce.dipendente, CostoDipendente.nome, GruppoMembro.collaboratore)
    return simi, {k: n for k, n in altri.items() if k not in simi}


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


def formazione_ricevuta(db, mese_id: int) -> tuple[int, float]:
    """(righe, ore) di «Formazione ricevuta» di un mese; la spunta del mese decide se contano."""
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
                 includi_formazione=imp.includi_formazione,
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
        chiavi = {(calcolo.chiave_nome(r["collaboratore"]), r["data"], r["citta"]) for r in record}
        for s in db.scalars(select(SceltaTrasferta).where(SceltaTrasferta.mese_id == m.id)):
            if (calcolo.chiave_nome(s.collaboratore), s.data, s.citta) not in chiavi:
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
