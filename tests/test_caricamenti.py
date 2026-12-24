"""Logo aziendale e messaggi per i file caricati vuoti o troppo grandi."""
import pytest

PNG = bytes.fromhex("89504e470d0a1a0a") + b"x"
JPG = bytes.fromhex("ffd8ff") + b"x"


def _carica(client, url, nome, contenuto):
    r = client.post(url, data={"csrf": client.csrf}, files={"file": (nome, contenuto, "x/y")})
    assert r.status_code == 303
    return client.get(r.headers["location"]).text


def test_logo_caricato_sostituito_ed_eliminato(admin):
    assert admin.get("/logo-aziendale").status_code == 404
    for nome, contenuto, tipo in (("a.png", PNG, "image/png"), ("b.jpg", JPG, "image/jpeg")):
        assert "caricato correttamente" in _carica(admin, "/impostazioni/logo", nome, contenuto)
        r = admin.get("/logo-aziendale")
        assert (r.content, r.headers["content-type"]) == (contenuto, tipo)
    assert "non è valido" in _carica(admin, "/impostazioni/logo", "c.png", JPG)
    admin.post("/impostazioni/logo/elimina", data={"csrf": admin.csrf})
    assert admin.get("/logo-aziendale").status_code == 404


@pytest.mark.parametrize("url, nome, variabile", [
    ("/mesi/carica", "a.csv", "RIEPILOGHI_MAX_UPLOAD_MB"),
    ("/costi/carica", "a.pdf", "RIEPILOGHI_MAX_PDF_MB"),
    ("/spese/carica", "a.xlsx", "RIEPILOGHI_MAX_UPLOAD_MB")])
def test_file_vuoto_o_troppo_grande(admin, monkeypatch, url, nome, variabile):
    monkeypatch.setenv(variabile, "1")
    assert "Seleziona un" in _carica(admin, url, nome, b"")
    assert "massimo 1 MB" in _carica(admin, url, nome, b"x" * (1024 * 1024 + 1))
