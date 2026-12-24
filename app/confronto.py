"""Confronto tra costi dei tabulati PDF e importi calcolati dagli export SIMI.

Un solo punto per dashboard, report, riepilogo annuale, costi e dettaglio mese.
`Archivio` è l'unico punto che carica e calcola i mesi: tiene mesi, costi, riepiloghi e
confronti per la durata di una richiesta, così lo stesso mese non viene ricalcolato.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property

import pandas as pd
from sqlalchemy import select

from . import calcolo, zone as zone_mod
from .models import CostoMese, Mese
from .servizi import gruppi_dict, nomi_simi, righe_e_scelte
from .web import MESI_IT, euro


# Etichette mostrate in pagine ed esportazioni.
ORE_E_COSTO = "Ore e costo"
SOLO_ORE = "Ore senza costo"
SOLO_COSTO = "Costo senza ore"
NESSUNA_ORA = "Nessuna ora lavorata nel mese"
EXPORT_MANCANTE = "Export SIMI del mese non caricato"


def copertura(ha_ore: bool, ha_costi: bool) -> str:
    """Quali archivi sono stati caricati per il mese."""
    if ha_ore and ha_costi:
        return "Ore SIMI e costi"
    if ha_ore:
        return "Solo ore SIMI (manca il PDF costi)"
    return "Solo costi (manca l'export SIMI)" if ha_costi else "Nessun dato"


def confronto_costi(riep, voci):
    """Confronta i costi PDF con gli importi di chi ha ore SIMI nel mese.

    `riep` contiene solo chi ha ore lavorate (o di viaggio): chi non c'è
    finisce in `senza_ore` ed è escluso dai totali. La «Formazione ricevuta» conta se il mese ha la
    spunta `includi_formazione`."""
    calcolati = {}
    for r in riep:
        nome = str(r.get("Collaboratore", "")).strip()
        chiave = calcolo.norm_comune(nome)
        if chiave:
            voce = calcolati.setdefault(chiave, {"nome": nome, "importo": 0.0})
            voce["importo"] += float(r.get("Importo totale", 0) or 0)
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
                          stato=ORE_E_COSTO if c else SOLO_ORE))
    senza_ore = [
        dict(nome=c["nome"], costo=round(c["costo"], 2))
        for chiave, c in costi.items() if chiave not in calcolati
    ]
    righe.sort(key=lambda x: x["nome"].casefold())
    senza_ore.sort(key=lambda x: x["nome"].casefold())
    tot_importo = round(sum(x["importo"] for x in righe), 2)
    tot_costo = round(sum(x["costo"] for x in righe), 2)
    return dict(righe=righe, senza_ore=senza_ore,
                tot_importo=tot_importo, tot_costo=tot_costo,
                differenza=round(tot_importo - tot_costo, 2),
                tot_senza_ore=round(sum(x["costo"] for x in senza_ore), 2))


@dataclass
class Archivio:
    db: object
    _mesi: dict = field(default=None, init=False, repr=False)
    _costi: dict = field(default=None, init=False, repr=False)
    _calcoli: dict = field(default_factory=dict, init=False, repr=False)
    _ultimo: tuple = field(default=(None, None), init=False, repr=False)
    _nomi: dict = field(default_factory=dict, init=False, repr=False)
    _confronti: dict = field(default_factory=dict, init=False, repr=False)

    # ------------------------------------------------------------ caricamento
    def _carica(self) -> None:
        if self._mesi is None:
            self._mesi = {(m.anno, m.mese): m for m in self.db.scalars(select(Mese))}
            self._costi = {(c.anno, c.mese): c for c in self.db.scalars(select(CostoMese))}

    def mesi(self, anno: int | None = None) -> list[Mese]:
        self._carica()
        return [self._mesi[k] for k in sorted(self._mesi) if anno is None or k[0] == anno]

    def costi(self, anno: int | None = None) -> list[CostoMese]:
        self._carica()
        return [self._costi[k] for k in sorted(self._costi) if anno is None or k[0] == anno]

    def mese(self, anno: int, n: int) -> Mese | None:
        self._carica()
        return self._mesi.get((anno, n))

    def costo(self, anno: int, n: int) -> CostoMese | None:
        self._carica()
        return self._costi.get((anno, n))

    def anni(self) -> list[int]:
        """Anni con un export SIMI o un PDF costi."""
        self._carica()
        return sorted({k[0] for k in (*self._mesi, *self._costi)})

    def periodi(self, anno: int, mese: int | None = None) -> list[int]:
        """Numeri dei mesi dell'anno con un export SIMI o un PDF costi."""
        self._carica()
        numeri = {k[1] for k in (*self._mesi, *self._costi) if k[0] == anno}
        return sorted(n for n in numeri if mese is None or n == mese)

    # --------------------------------------------------------------- calcoli
    @cached_property
    def zone(self) -> dict:
        return zone_mod.mappa_zone(self.db)

    @cached_property
    def gruppi(self) -> dict:
        return gruppi_dict(self.db)

    def _righe_e_scelte(self, m: Mese) -> tuple[list, list]:
        # Solo l'ultimo mese letto: serve a calcolo e gruppi, senza tenere anni di righe.
        if self._ultimo[0] != m.id:
            self._ultimo = (m.id, righe_e_scelte(self.db, m))
        return self._ultimo[1]

    def calcolo_mese(self, m: Mese) -> tuple[pd.DataFrame, pd.DataFrame]:
        """(riepilogo, dettaglio trasferte) del mese."""
        if m.id not in self._calcoli:
            self._calcoli[m.id] = calcolo.calcola_mese(m, *self._righe_e_scelte(m), self.zone)
        return self._calcoli[m.id]

    def riepilogo(self, m: Mese) -> pd.DataFrame:
        return self.calcolo_mese(m)[0]

    def scelte(self, m: Mese) -> list:
        """Tariffe di trasferta scelte a mano nel mese."""
        return self._righe_e_scelte(m)[1]

    def per_gruppo(self, m: Mese, con_importi: bool = True) -> pd.DataFrame:
        righe, scelte = self._righe_e_scelte(m)
        df = calcolo.aggregati_mese(m, righe, self.gruppi, scelte, self.zone)
        # Gli importi non lasciano il server per chi non è amministratore.
        return df if con_importi else df.drop(columns=calcolo.COL_IMPORTI_AGG, errors="ignore")

    def nomi_simi(self, m: Mese) -> list[str]:
        if m.id not in self._nomi:
            self._nomi[m.id] = nomi_simi(self.db, m)
        return self._nomi[m.id]

    def confronto(self, anno: int, n: int) -> dict | None:
        """Confronto del periodo, o None se manca il PDF dei costi."""
        cm = self.costo(anno, n)
        if cm is None:
            return None
        if (anno, n) not in self._confronti:
            m = self.mese(anno, n)
            if m is None:
                self._confronti[(anno, n)] = confronto_costi([], cm.voci)
            else:
                self._confronti[(anno, n)] = confronto_costi(
                    self.riepilogo(m).to_dict("records"), cm.voci)
        return self._confronti[(anno, n)]

    def senza_ore(self, anno: int, n: int) -> list[dict]:
        """Dipendenti con un costo nel PDF ma senza ore SIMI nel periodo, con il motivo."""
        confronto = self.confronto(anno, n)
        if confronto is None:
            return []
        motivo = NESSUNA_ORA if self.mese(anno, n) else EXPORT_MANCANTE
        return [dict(periodo=f"{MESI_IT[n]} {anno}", nome=v["nome"], costo=v["costo"],
                     motivo=motivo) for v in confronto["senza_ore"]]

    def anomalie(self, anno: int, n: int) -> list[dict]:
        """Archivi mancanti e differenze per dipendente nel periodo."""
        m, cm = self.mese(anno, n), self.costo(anno, n)
        periodo = f"{MESI_IT[n]} {anno}"

        def voce(tipo, dettaglio, url, dipendente=""):
            return dict(tipo=tipo, periodo=periodo, dipendente=dipendente,
                        dettaglio=dettaglio, url=url)

        if m is not None and cm is None:
            return [voce("PDF costi mancante",
                         "È presente l'export SIMI delle ore, ma non il PDF dei costi.", f"/mesi/{m.id}")]
        if cm is not None and m is None:
            return [voce("Export SIMI mancante",
                         "È presente il PDF dei costi, ma non l'export SIMI delle ore.",
                         f"/costi/{cm.id}")]
        if m is None:
            return []
        out = []
        for r in self.confronto(anno, n)["righe"]:
            if r["stato"] != ORE_E_COSTO:
                out.append(voce(r["stato"], "Ha ore SIMI nel mese ma nessun costo nel PDF.",
                                f"/mesi/{m.id}", r["nome"]))
            elif abs(r["differenza"]) > 0.01:
                out.append(voce("Differenza importi", f"Scostamento: € {euro(r['differenza'])}.",
                                f"/mesi/{m.id}", r["nome"]))
        return out
