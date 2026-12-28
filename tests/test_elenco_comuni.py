"""Elenco dei comuni incluso nel programma: serve alle nuove installazioni."""
from sqlalchemy import select

from app import zone
from app.db import crea_session_factory
from app.models import Comune


def test_nuova_installazione_parte_con_le_zone(tmp_path):
    with crea_session_factory(f"sqlite:///{tmp_path / 'nuovo.db'}")() as db:
        mappa = zone.mappa_zone(db)
    assert len(mappa) == len(zone.interpreta_elenco(zone.ELENCO_PREDEFINITO.read_bytes()))
    assert (mappa["oristano"], mappa["alghero"]) == ("CA-OR", "SS-NU")


def test_elenco_personale_non_viene_toccato(tmp_path):
    url = f"sqlite:///{tmp_path / 'esistente.db'}"
    with crea_session_factory(url, seed_zone=False)() as db:
        db.add(Comune(nome="Alghero", nome_norm="alghero", tariffa="CA-OR"))
        db.commit()
    with crea_session_factory(url)() as db:
        assert [(c.nome, c.tariffa) for c in db.scalars(select(Comune))] == [("Alghero", "CA-OR")]
