"""Etichette dell'interfaccia modificabili dagli amministratori.

Un'etichetta è identificata dal suo testo originale, senza la punteggiatura ai bordi e senza
«(€)» finale: «Margine operativo», «Margine operativo (€)» e «· Margine operativo:» sono la
stessa etichetta e cambiano insieme in pagine, Excel, CSV e PDF.

I testi scritti nei template diventano modificabili da soli: `EstensioneEtichette` li trova
durante la compilazione, senza bisogno di marcarli. I testi prodotti da Python si traducono con
il filtro `et` (pagine) o con un `Traduttore` (esportazioni) e vanno elencati in `TESTI_PYTHON`.

La lettura dei file importati e la logica usano sempre i testi originali: qui si cambia solo
ciò che viene mostrato.
"""
import hashlib
import html
import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import count

from jinja2 import pass_context
from jinja2.ext import Extension
from jinja2.lexer import Token
from markupsafe import Markup, escape
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from .models import Etichetta

MAX_TESTO = 1000

# Sezioni della pagina Etichette, nell'ordine in cui compaiono: (codice, titolo, template).
SEZIONI_PAGINE = [
    ("menu", "Menu e intestazione", ["base.html"]),
    ("dashboard", "Dashboard", ["dashboard.html"]),
    ("report", "Report", ["report.html"]),
    ("mesi", "Mesi e importazione", ["mesi.html", "importa.html"]),
    ("mese", "Dettaglio del mese", ["mese.html"]),
    ("anno", "Riepilogo annuale", ["anno.html"]),
    ("lavoratori", "Lavoratori", ["lavoratori.html"]),
    ("lavoratore", "Scheda lavoratore", ["lavoratore.html"]),
    ("gruppi", "Gruppi", ["gruppi.html", "gruppo.html"]),
    ("costi", "Costi del personale", ["costi.html", "costo.html"]),
    ("spese", "Costi (note spese)", ["spese.html", "spesa.html"]),
    ("zone", "Zone", ["zone.html"]),
    ("impostazioni", "Impostazioni", ["impostazioni.html"]),
    ("etichette", "Etichette", ["etichette.html"]),
    ("backup", "Backup database", ["backup_database.html"]),
    ("utenti", "Utenti e storico attività", ["utenti.html", "storico_attivita.html"]),
    ("accesso", "Accesso, account ed errori",
     ["login.html", "account.html", "recupera_password.html", "password_inviata.html",
      "reimposta_password.html", "errore.html"]),
]

# Testi che nascono nel codice Python: (codice, titolo, testi).
TESTI_PYTHON = [
    ("stati", "Stati, motivi e anomalie", [
        "Ore e costo", "Ore senza costo", "Costo senza ore", "Né ore né costo",
        "PDF costi non caricato", "Nessuna ora lavorata nel mese",
        "Export SIMI del mese non caricato", "Ore SIMI e costi",
        "Solo ore SIMI (manca il PDF costi)", "Solo costi (manca l'export SIMI)", "Nessun dato",
        "PDF costi mancante", "Export SIMI mancante",
        "È presente l'export SIMI delle ore, ma non il PDF dei costi.",
        "È presente il PDF dei costi, ma non l'export SIMI delle ore.",
        "Ha ore SIMI nel mese ma nessun costo nel PDF.",
        "Export SIMI", "Costi del personale", "Costi (note spese)", "Gruppi",
        "zona", "manuale", "predefinita", "fuori Sardegna", "Senza gruppo",
        "Azienda", "Dipendente (rimborso in busta paga)",
    ]),
    ("esportazioni", "Excel, CSV e PDF", [
        # nomi dei fogli
        "Riepilogo", "Dettaglio trasferte", "Per gruppo", "Parametri", "Per mese",
        "Ore per mese", "Per collaboratore", "Per anno", "Per dipendente", "Per categoria",
        "Voci", "Costi del personale", "Sintesi", "Con ore SIMI", "Senza ore SIMI", "Anomalie",
        # colonne dei riepiloghi
        "Collaboratore", "Ore lavorate", "Ore in sede", "Ore trasferta", "di cui viaggio",
        "Giorni lavorati", "Giorni di trasferta", "Importo sede", "Importo trasferta",
        "Importo totale", "Data", "Città", "Ore attività", "Ore viaggio", "Tariffa", "Origine",
        "Gruppo", "Collaboratori", "Mese", "Anno", "Totale",
        "Gen", "Feb", "Mar", "Apr", "Mag", "Giu", "Lug", "Ago", "Set", "Ott", "Nov", "Dic",
        # foglio Parametri
        "Parametro", "Valore", "Sede", "Viaggi inclusi nel totale",
        "Formazione ricevuta retribuita", "Sì", "No", "Ore per giornata", "Tariffa giornaliera",
        "Tariffa trasferta CA-OR", "Tariffa trasferta SS-NU", "Tariffa trasferta predefinita",
        # costi e note spese
        "Matricola", "Dipendente", "Costo totale del mese", "Categoria", "Descrizione", "Viaggio",
        "KM", "Costo", "Rimborsato in busta paga", "Pagato dall'azienda", "Pagata da",
        # report
        "Report Simi-is-Back", "Report Nt Sardegna", "Importi calcolati",
        "Costi dipendenti con ore SIMI", "Margine operativo: importi meno costi con ore SIMI",
        "Costi dipendenti senza ore SIMI, esclusi dal margine operativo",
        "Costi con ore SIMI", "Margine operativo", "Costi senza ore SIMI", "Dati caricati",
        "Trasferte", "Importo calcolato", "Costo con ore SIMI", "Dati presenti", "Periodo",
        "Costo senza ore SIMI", "Motivo", "Tipo", "Dettaglio",
        "Costi senza ore SIMI (esclusi dal margine operativo)", "Riepilogo mensile",
        "Dipendenti con ore SIMI",
        "Dipendenti senza ore SIMI · costi esclusi dal margine operativo",
        "Nessun costo di dipendenti senza ore SIMI.", "Anomalie rilevate",
        "Nessuna anomalia rilevata.",
    ]),
]

_LETTERA = re.compile(r"[^\W\d_]")
_BORDI = re.compile(r"^([\s·←→,;:.)»—|]*)(.*?)((?:\s*\(€\))?[\s·,;:(«—|]*)$", re.DOTALL)


# ------------------------------------------------------------------- testi
@lru_cache(maxsize=4096)
def scomponi(testo: str) -> tuple[str, str, str]:
    """(prima, etichetta, dopo); etichetta vuota se non c'è nulla da tradurre."""
    prima, centro, dopo = _BORDI.match(testo).groups()
    chiave = " ".join(centro.split())
    return (prima, chiave, dopo) if _LETTERA.search(chiave) else (testo, "", "")


def codice(chiave: str) -> str:
    """Identificativo breve dell'etichetta, usato come nome del campo nel modulo."""
    return hashlib.sha256(chiave.encode()).hexdigest()[:16]


def pulisci(testo: str) -> str:
    """Una riga sola, senza caratteri di controllo (non ammessi nei file Excel)."""
    return "".join(c for c in " ".join(testo.split()) if c.isprintable())


class Traduttore:
    """Testo da mostrare per un'etichetta: quello modificato o, se non c'è, l'originale."""

    def __init__(self, modificate: dict[str, str] | None = None):
        self.modificate = modificate or {}

    def __call__(self, testo):
        if not self.modificate or not isinstance(testo, str):
            return testo
        prima, chiave, dopo = scomponi(testo)
        nuovo = self.modificate.get(chiave) if chiave else None
        return testo if nuovo is None else prima + nuovo + dopo


def traduttore(db) -> Traduttore:
    return Traduttore(dict(db.execute(select(Etichetta.originale, Etichetta.testo)).all()))


def traduttore_sicuro(crea_sessione) -> Traduttore:
    """Come `traduttore`, ma se il database non risponde restano i testi originali: anche la
    pagina di errore passa da qui."""
    try:
        with crea_sessione() as db:
            return traduttore(db)
    except SQLAlchemyError:
        logging.getLogger(__name__).exception("Etichette non lette: uso i testi originali")
        return Traduttore()


# ------------------------------------------------------------------- template
ATTRIBUTI = {"placeholder", "title", "aria-label", "alt", "data-conferma"}
_ATTRIBUTO = re.compile(r"""([^\s"'=<>/]+)\s*=\s*$""")


class _Html:
    """Divide i pezzi di HTML di un template in testo visibile e resto.

    Lo stato passa da un pezzo al successivo, perché tag e attributi possono contenere
    istruzioni Jinja."""

    def __init__(self):
        self.in_tag, self.virgolette, self.attributo = False, "", ""

    def dividi(self, sorgente: str):
        """[(visibile, pezzo)]: la concatenazione dei pezzi è la sorgente."""
        pezzi, inizio, i = [], 0, 0

        def chiudi(fine, visibile):
            nonlocal inizio
            if fine > inizio:
                pezzi.append((visibile, sorgente[inizio:fine]))
            inizio = fine

        while i < len(sorgente):
            c = sorgente[i]
            if self.virgolette:
                if c == self.virgolette:
                    chiudi(i, self.attributo in ATTRIBUTI)
                    self.virgolette = ""
            elif self.in_tag:
                if c in "\"'":
                    nome = _ATTRIBUTO.search(sorgente[max(0, i - 80):i])
                    self.attributo = nome[1].lower() if nome else ""
                    self.virgolette = c
                    chiudi(i + 1, False)
                elif c == ">":
                    self.in_tag = False
                    chiudi(i + 1, False)
            elif c == "<":
                chiudi(i, True)
                self.in_tag = True
            i += 1
        chiudi(len(sorgente), self.attributo in ATTRIBUTI if self.virgolette else not self.in_tag)
        return pezzi


@pass_context
def _etichetta(contesto, sorgente: str) -> Markup:
    """Testo (HTML) di un template, con l'eventuale modifica dell'amministratore."""
    et = contesto.get("et_corrente")
    if et is None or not et.modificate:
        return Markup(sorgente)
    originale = html.unescape(sorgente)
    nuovo = et(originale)
    return Markup(sorgente) if nuovo == originale else escape(nuovo)


@pass_context
def _filtro_et(contesto, valore):
    et = contesto.get("et_corrente")
    return et(valore) if et else valore


class EstensioneEtichette(Extension):
    """Rende modificabile ogni testo visibile dei template."""

    def __init__(self, environment):
        super().__init__(environment)
        environment.globals["_etichetta"] = _etichetta
        environment.filters["et"] = _filtro_et

    def filter_stream(self, stream):
        stato = _Html()
        for token in stream:
            if token.type != "data":
                yield token
                continue
            for visibile, pezzo in stato.dividi(token.value):
                if not visibile or not scomponi(html.unescape(pezzo))[1]:
                    yield Token(token.lineno, "data", pezzo)
                    continue
                for tipo, valore in (("variable_begin", "{{"), ("name", "_etichetta"),
                                     ("lparen", "("), ("string", pezzo), ("rparen", ")"),
                                     ("variable_end", "}}")):
                    yield Token(token.lineno, tipo, valore)


# ------------------------------------------------------------------- catalogo
@dataclass
class Voce:
    originale: str
    esempio: str = ""       # frase completa, se l'etichetta ne è solo una parte
    sezioni: dict[str, int] = field(default_factory=dict)      # sezione: posizione nella pagina

    @property
    def codice(self) -> str:
        return codice(self.originale)


_TAG_IN_LINEA = re.compile(r"</?(?:strong|em|a|b|i)\b", re.IGNORECASE)


def _testi_template(env, nome: str):
    """[(etichetta, esempio)] di un template, nell'ordine della pagina."""
    sorgente = env.loader.get_source(env, nome)[0]
    stato = _Html()
    frase, chiavi, trovati = "", [], []

    def fine_frase():
        nonlocal frase, chiavi
        intera = re.sub(r"(…\s*)+", "… ", " ".join(frase.split())).strip()
        trovati.extend((k, intera if len(chiavi) > 1 or "…" in intera else "") for k in chiavi)
        frase, chiavi = "", []

    for _, tipo, valore in env.lex(sorgente):
        if tipo != "data":
            if tipo in ("variable_begin", "block_begin"):
                frase += "…"
            continue
        for visibile, pezzo in stato.dividi(valore):
            if visibile:
                testo = html.unescape(pezzo)
                frase += testo
                chiave = scomponi(testo)[1]
                if chiave:
                    chiavi.append(chiave)
            elif not _TAG_IN_LINEA.match(pezzo) and pezzo != ">":
                fine_frase()
    fine_frase()
    return trovati


def crea_catalogo(env) -> dict[str, Voce]:
    """Tutte le etichette modificabili: {testo originale: Voce}."""
    voci: dict[str, Voce] = {}
    posizioni = count()

    def aggiungi(sezione, chiave, esempio=""):
        voce = voci.setdefault(chiave, Voce(chiave, esempio))
        voce.sezioni.setdefault(sezione, next(posizioni))

    for sezione, _, file in SEZIONI_PAGINE:
        for nome in file:
            for chiave, esempio in _testi_template(env, nome):
                aggiungi(sezione, chiave, esempio)
    for sezione, _, testi in TESTI_PYTHON:
        for testo in testi:
            aggiungi(sezione, scomponi(testo)[1])
    return voci


SEZIONI = {c: titolo for c, titolo, _ in SEZIONI_PAGINE + TESTI_PYTHON}
