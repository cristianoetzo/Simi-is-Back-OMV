"""Riconosce i comuni italiani fuori dalla Sardegna: le loro trasferte sono in fascia SS-NU.

L'elenco (data/comuni_non_sardi.txt) contiene i nomi normalizzati dei comuni attivi, uno per
riga, dai dati del pacchetto python-codicefiscale (licenza MIT). I nomi che esistono anche in
Sardegna, come San Teodoro e San Vito, non ci sono: valgono come comuni sardi. Una città sarda
o sconosciuta non viene mai considerata fuori dalla Sardegna.
"""
from functools import lru_cache
from pathlib import Path

ELENCO = Path(__file__).parent / "data" / "comuni_non_sardi.txt"


@lru_cache(maxsize=1)
def _non_sardi() -> frozenset[str]:
    return frozenset(ELENCO.read_text(encoding="utf-8").split("\n")) - {""}


def fuori_sardegna(nome_norm: str) -> bool:
    """`nome_norm` è il nome come lo restituisce calcolo.norm_comune."""
    return nome_norm in _non_sardi()
