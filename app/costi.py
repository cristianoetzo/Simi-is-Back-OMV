"""Costo dipendenti: lettura del tabulato PDF e estrazione del costo totale del mese.

Il costo è la cifra della riga «H01 COSTO TOTALE DEL MESE»; se per un dipendente la riga non
c'è, quella di «G TOTALI GENERALI». Si conservano solo matricola, nome e questa cifra: nessun
altro importo e nessuna copia del PDF.
"""
import io
import re
from decimal import Decimal

from .calcolo import norm_comune

MAX_PAGINE = 500

RE_DITTA = re.compile(
    r"^\s*Ditta\s+(\S+)\s+(.+?)\s+Mese\s+da\s+(\d{1,2})/(\d{4})\s+a\s+(\d{1,2})/(\d{4})\s*$")
RE_DIPENDENTE = re.compile(r"^\s*Dipendente\s+(\d+)\s+(\S.*?)\s*$")
H01, G_TOTALI = "H01 COSTO TOTALE DEL MESE", "G TOTALI GENERALI"
RE_COSTO_MESE = re.compile(r"^\s*H01\s+COSTO\s+TOTALE\s+DEL\s+MESE\b(.*)$")
RE_TOTALE = re.compile(r"^\s*G\s+TOTALI\s+GENERALI\b(.*)$")
RE_NUMERO = re.compile(r"(?<![\d.,])(\d+(?:\.\d{3})*,\d{2})(-?)(?![\d,])")


class ErroreCosti(ValueError):
    """Problema nel PDF caricato, con un messaggio leggibile dall'utente."""


def a_centesimi(cifra: str, negativo: bool = False) -> int:
    """«3.027,04» -> 302704 (centesimi, per non usare numeri in virgola mobile)."""
    valore = int((Decimal(cifra.replace(".", "").replace(",", ".")) * 100).to_integral_value())
    return -valore if negativo else valore


def _cifra(riga: str, trovate: list[str]) -> int:
    """Centesimi della riga (H01 o G), dai testi che la seguono nel PDF."""
    if not trovate:
        raise ErroreCosti(f"manca la riga {H01} o {G_TOTALI}")
    if len(trovate) > 1:
        raise ErroreCosti(f"la riga {riga} compare più volte")
    valori = [a_centesimi(c, neg == "-") for c, neg in RE_NUMERO.findall(trovate[0])[:2]]
    if not valori:
        raise ErroreCosti(f"nessuna cifra nella riga {riga}")
    if len(set(valori)) > 1:        # G riporta DARE e AVERE, che devono coincidere
        raise ErroreCosti(f"i due importi della riga {riga} sono diversi")
    return valori[0]


def interpreta_righe(pagine: list[list[str]]) -> dict:
    """Legge le righe di testo (una lista per pagina).

    Restituisce dict(ditta_codice, ditta_nome, anno, mese,
    voci=[{codice, nome, totale_cent, da_h01}]); da_h01 è falso se si è ripiegato su G.
    Tutto o niente: se un dipendente non ha né H01 né G TOTALI GENERALI, se la riga da
    usare è incoerente (ripetuta, senza cifra, con DARE e AVERE diversi), o se il PDF
    mescola mesi o ditte, solleva ErroreCosti elencando i problemi.
    """
    ditte, periodi, voci, cifre, problemi = set(), set(), {}, {}, []
    corrente = None
    for n, righe in enumerate(pagine, start=1):
        for riga in righe:
            if (m := RE_DITTA.match(riga)):
                ditte.add((m[1], m[2].strip()))
                periodi.add((int(m[4]), int(m[3]), int(m[6]), int(m[5])))
            elif (m := RE_DIPENDENTE.match(riga)):
                codice, nome = m[1], " ".join(m[2].split())
                corrente = codice
                cifre.setdefault(codice, {})
                v = voci.setdefault(codice, dict(codice=codice, nome=nome, totale_cent=None))
                if norm_comune(v["nome"]) != norm_comune(nome):
                    problemi.append(f"pagina {n}: la matricola {codice} compare con due nomi "
                                    f"({v['nome']} / {nome})")
            elif (m := RE_COSTO_MESE.match(riga) or RE_TOTALE.match(riga)):
                tipo = H01 if m.re is RE_COSTO_MESE else G_TOTALI
                if corrente is None:
                    problemi.append(f"pagina {n}: riga {tipo} prima di un dipendente")
                else:
                    cifre[corrente].setdefault(tipo, []).append(m[1])

    for codice, v in voci.items():
        riga = H01 if H01 in cifre[codice] else G_TOTALI
        v["da_h01"] = riga == H01
        try:
            v["totale_cent"] = _cifra(riga, cifre[codice].get(riga, []))
        except ErroreCosti as ex:
            problemi.append(f"{v['nome']}: {ex}")

    if not voci:
        raise ErroreCosti("Non ho trovato nessun dipendente: il PDF non sembra un tabulato del "
                          "costo dipendenti (cerco le righe «Dipendente» e «H01 COSTO TOTALE DEL MESE» o "
                          "«G TOTALI GENERALI»).")
    if not periodi:
        raise ErroreCosti("Non trovo il mese nell'intestazione del PDF (riga «Ditta … Mese da … a …»).")
    if len(periodi) > 1 or len(ditte) > 1:
        raise ErroreCosti("Il PDF contiene più mesi o più ditte: carica un mese e una ditta alla volta.")
    anno, mese, anno_a, mese_a = next(iter(periodi))
    if (anno, mese) != (anno_a, mese_a) or not 1 <= mese <= 12:
        raise ErroreCosti("Il PDF non riguarda un solo mese (intestazione «Mese da … a …»).")
    if problemi:
        altri = f" (e altri {len(problemi) - 5})" if len(problemi) > 5 else ""
        raise ErroreCosti("PDF non importato: " + "; ".join(problemi[:5]) + altri + ".")
    codice, nome = next(iter(ditte))
    return dict(ditta_codice=codice, ditta_nome=nome, anno=anno, mese=mese,
                voci=sorted(voci.values(), key=lambda v: (v["nome"].casefold(), v["codice"])))


def leggi_pdf(contenuto: bytes) -> dict:
    """Legge il PDF (con testo selezionabile) ed estrae i dati; vedi `interpreta_righe`."""
    if not contenuto.startswith(b"%PDF-"):
        raise ErroreCosti("Il file non è un PDF.")
    import pdfplumber           # pdfplumber ricostruisce le righe anche quando etichette e cifre
                                # sono blocchi di testo separati (pypdf in questo caso non basta)
    try:
        with pdfplumber.open(io.BytesIO(contenuto)) as pdf:
            if len(pdf.pages) > MAX_PAGINE:
                raise ErroreCosti(f"Il PDF ha troppe pagine (massimo {MAX_PAGINE}).")
            pagine = []
            for pagina in pdf.pages:
                pagine.append((pagina.extract_text() or "").splitlines())
                pagina.flush_cache()
    except ErroreCosti:
        raise
    except Exception as ex:
        raise ErroreCosti(f"Impossibile leggere il PDF: {ex}") from ex
    if not any(r.strip() for p in pagine for r in p):
        raise ErroreCosti("Il PDF non contiene testo (forse è una scansione): serve un PDF con "
                          "testo selezionabile.")
    return interpreta_righe(pagine)
