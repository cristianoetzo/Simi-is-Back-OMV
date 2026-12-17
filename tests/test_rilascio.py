"""Coerenza tra numero di versione e CHANGELOG."""
import re
from pathlib import Path

from app.version import VERSION

CHANGELOG = (Path(__file__).parent.parent / "CHANGELOG.md").read_text(encoding="utf-8")


def test_versione_semver():
    assert re.fullmatch(r"\d+\.\d+\.\d+", VERSION)


def test_changelog_ha_la_versione_corrente():
    assert re.search(rf"^## \[{re.escape(VERSION)}\] - \d{{4}}-\d{{2}}-\d{{2}}$", CHANGELOG, re.M), (
        f"Aggiungi a CHANGELOG.md la sezione [{VERSION}]")


def test_changelog_ha_la_sezione_non_rilasciato():
    assert "## [Non rilasciato]" in CHANGELOG
