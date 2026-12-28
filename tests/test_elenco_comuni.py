"""Elenco dei comuni incluso nel programma: serve alle nuove installazioni."""
from datetime import date

import pytest
from sqlalchemy import select

from app import calcolo, zone
from app.db import crea_session_factory
from app.models import Comune, Mese, Riga, SceltaTrasferta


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


@pytest.mark.parametrize("citta, zone, atteso", [
    ("Santarcangelo di Romagna", {}, ("SS-NU", "fuori Sardegna")),
    ("ROMA", {}, ("SS-NU", "fuori Sardegna")),
    ("Reggio Emilia", {}, ("SS-NU", "fuori Sardegna")),
    ("Roma", {"roma": "CA-OR"}, ("CA-OR", "zona")),            # la zona assegnata prevale
    ("Iglesias", {}, ("CA-OR", "predefinita")),                # sardi non in elenco
    ("Sassari", {}, ("CA-OR", "predefinita")),
    ("San Teodoro", {}, ("CA-OR", "predefinita")),             # esiste anche in Sicilia
    ("Porto Cervo", {}, ("CA-OR", "predefinita")),             # non è un comune
])
def test_tariffa_automatica(citta, zone, atteso):
    assert calcolo.tariffa_automatica(citta, zone, "CA-OR") == atteso


def test_comuni_non_sardi_in_pagine_e_importi(app, admin):
    with app.state.Session() as db:
        db.add(Mese(anno=2026, mese=9, sede="Cagliari", tariffa_giornaliera=100,
                    tariffa_ca_or=150, tariffa_ss_nu=200, righe=[
                        Riga(collaboratore="Anna", data=date(2026, 9, 1), citta="Rimini", ore=8),
                        Riga(collaboratore="Anna", data=date(2026, 9, 2), citta="Iglesias", ore=8)]))
        db.commit()
    pagina = admin.get("/mesi/1").text
    assert "fuori Sardegna" in pagina and "350,00" in pagina
    zone_html = admin.get("/zone").text
    assert "Zona di Iglesias" in zone_html and "Rimini" not in zone_html
    # scegliere la tariffa automatica non crea una scelta manuale
    admin.post("/mesi/1/trasferta", data=dict(csrf=admin.csrf, collaboratore="Anna",
                                              data="2026-09-01", citta="Rimini", tariffa="SS-NU"))
    with app.state.Session() as db:
        assert db.scalars(select(SceltaTrasferta)).all() == []
