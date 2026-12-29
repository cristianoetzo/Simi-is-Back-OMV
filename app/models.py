"""Modello dati (SQLAlchemy 2.0)."""
from datetime import date, datetime

from sqlalchemy import (Boolean, Date, DateTime, Float, ForeignKey, Integer, String,
                        UniqueConstraint)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _euro_in_centesimi(colonna: str) -> property:
    """Espone in euro (float) un importo salvato in centesimi interi."""
    def leggi(self):
        valore = getattr(self, colonna)
        return None if valore is None else valore / 100

    def scrivi(self, euro):
        setattr(self, colonna, None if euro is None else int(round(float(euro) * 100)))
    return property(leggi, scrivi)


class Base(DeclarativeBase):
    pass


class Utente(Base):
    __tablename__ = "utenti"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    attivo: Mapped[bool] = mapped_column(Boolean, default=True)
    creato_il: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    email: Mapped[str | None] = mapped_column(String(254), unique=True, index=True, nullable=True)


class TokenRecupero(Base):
    __tablename__ = "token_recupero"
    id: Mapped[int] = mapped_column(primary_key=True)
    utente_id: Mapped[int] = mapped_column(ForeignKey("utenti.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    creato_il: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    scade_il: Mapped[datetime] = mapped_column(DateTime)
    usato_il: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Impostazioni(Base):
    """Tariffe e opzioni predefinite (una sola riga, id=1).

    Servono come valori iniziali di ogni nuovo mese; i mesi già caricati
    conservano la propria copia, così lo storico non cambia se le tariffe cambiano.
    """
    __tablename__ = "impostazioni"
    id: Mapped[int] = mapped_column(primary_key=True)
    sede: Mapped[str] = mapped_column(String(100), default="Cagliari")
    includi_viaggio: Mapped[bool] = mapped_column(Boolean, default=False)
    # «Formazione ricevuta» dell'export contata come ore lavorate e retribuite
    includi_formazione: Mapped[bool] = mapped_column(Boolean, default=True)
    # Tariffe in centesimi interi; le proprietà senza _cent le espongono in euro.
    tariffa_giornaliera_cent: Mapped[int] = mapped_column(Integer, default=18000)
    tariffa_ca_or_cent: Mapped[int] = mapped_column(Integer, default=28000)
    tariffa_ss_nu_cent: Mapped[int] = mapped_column(Integer, default=33000)
    tariffa_giornaliera = _euro_in_centesimi("tariffa_giornaliera_cent")
    tariffa_ca_or = _euro_in_centesimi("tariffa_ca_or_cent")
    tariffa_ss_nu = _euro_in_centesimi("tariffa_ss_nu_cent")
    tariffa_predefinita: Mapped[str] = mapped_column(String(10), default="CA-OR")
    smtp_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    smtp_port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    smtp_security: Mapped[str] = mapped_column(String(20), default="ssl")
    smtp_username: Mapped[str | None] = mapped_column(String(254), nullable=True)
    smtp_from: Mapped[str | None] = mapped_column(String(254), nullable=True)
    smtp_password_encrypted: Mapped[str | None] = mapped_column(String(1000), nullable=True)


class Mese(Base):
    __tablename__ = "mesi"
    __table_args__ = (UniqueConstraint("anno", "mese"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    anno: Mapped[int] = mapped_column(Integer)
    mese: Mapped[int] = mapped_column(Integer)
    nome_file: Mapped[str] = mapped_column(String(255), default="")
    caricato_da: Mapped[str] = mapped_column(String(64), default="")
    caricato_il: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    # parametri di calcolo propri del mese
    sede: Mapped[str] = mapped_column(String(100))
    includi_viaggio: Mapped[bool] = mapped_column(Boolean, default=False)
    # «Formazione ricevuta» dell'export contata come ore lavorate e retribuite
    includi_formazione: Mapped[bool] = mapped_column(Boolean, default=True)
    tariffa_giornaliera_cent: Mapped[int] = mapped_column(Integer)
    tariffa_ca_or_cent: Mapped[int] = mapped_column(Integer)
    tariffa_ss_nu_cent: Mapped[int] = mapped_column(Integer)
    tariffa_giornaliera = _euro_in_centesimi("tariffa_giornaliera_cent")
    tariffa_ca_or = _euro_in_centesimi("tariffa_ca_or_cent")
    tariffa_ss_nu = _euro_in_centesimi("tariffa_ss_nu_cent")
    tariffa_predefinita: Mapped[str] = mapped_column(String(10), default="CA-OR")

    righe: Mapped[list["Riga"]] = relationship(
        back_populates="mese_rel", cascade="all, delete-orphan", passive_deletes=False)
    scelte: Mapped[list["SceltaTrasferta"]] = relationship(
        back_populates="mese_rel", cascade="all, delete-orphan")


class Riga(Base):
    """Una riga dell'export (un appuntamento / un intervallo orario)."""
    __tablename__ = "righe"
    id: Mapped[int] = mapped_column(primary_key=True)
    mese_id: Mapped[int] = mapped_column(ForeignKey("mesi.id"), index=True)
    collaboratore: Mapped[str] = mapped_column(String(200))
    data: Mapped[date] = mapped_column(Date)
    citta: Mapped[str] = mapped_column(String(200))
    dalle: Mapped[str] = mapped_column(String(5), default="")
    alle: Mapped[str] = mapped_column(String(5), default="")
    viaggio: Mapped[bool] = mapped_column(Boolean, default=False)
    # «Tipologia Attività» dell'export (es. Formazione, Formazione Ricevuta)
    tipologia_attivita: Mapped[str] = mapped_column(String(100), default="", server_default="")
    ore: Mapped[float] = mapped_column(Float)
    mese_rel: Mapped["Mese"] = relationship(back_populates="righe")


class Gruppo(Base):
    """Gruppo di lavoratori (i membri sono identificati dal nome, come nell'export)."""
    __tablename__ = "gruppi"
    id: Mapped[int] = mapped_column(primary_key=True)
    nome: Mapped[str] = mapped_column(String(100), unique=True)
    creato_il: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    membri: Mapped[list["GruppoMembro"]] = relationship(
        back_populates="gruppo", cascade="all, delete-orphan", order_by="GruppoMembro.collaboratore")


class GruppoMembro(Base):
    """Membro di un gruppo. Il collegamento ai dati SIMI usa `collaboratore_norm`
    (nome senza maiuscole, accenti e punteggiatura), così «ROSSI Mario» e «Rossi Mario»
    restano lo stesso lavoratore anche se l'export cambia la grafia."""
    __tablename__ = "gruppi_membri"
    __table_args__ = (UniqueConstraint("gruppo_id", "collaboratore_norm"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    gruppo_id: Mapped[int] = mapped_column(ForeignKey("gruppi.id", ondelete="CASCADE"), index=True)
    collaboratore: Mapped[str] = mapped_column(String(200))
    collaboratore_norm: Mapped[str] = mapped_column(String(200), index=True)
    gruppo: Mapped["Gruppo"] = relationship(back_populates="membri")

    def __init__(self, **kw):
        if "collaboratore" in kw and "collaboratore_norm" not in kw:
            from .calcolo import norm_comune
            kw["collaboratore_norm"] = norm_comune(kw["collaboratore"])
        super().__init__(**kw)


class Comune(Base):
    """Zona tariffaria di un comune (CA-OR o SS-NU), usata per assegnare in automatico
    la tariffa di trasferta. `nome_norm` è il nome senza accenti né punteggiatura."""
    __tablename__ = "comuni"
    id: Mapped[int] = mapped_column(primary_key=True)
    nome: Mapped[str] = mapped_column(String(200))
    nome_norm: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    provincia: Mapped[str] = mapped_column(String(100), default="")
    tariffa: Mapped[str] = mapped_column(String(10))


class CostoMese(Base):
    """Costo dipendenti di un mese, letto da un tabulato PDF. Non si conserva il PDF."""
    __tablename__ = "costi_mesi"
    __table_args__ = (UniqueConstraint("anno", "mese"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    anno: Mapped[int] = mapped_column(Integer)
    mese: Mapped[int] = mapped_column(Integer)
    ditta: Mapped[str] = mapped_column(String(200), default="")
    nome_file: Mapped[str] = mapped_column(String(255), default="")
    caricato_da: Mapped[str] = mapped_column(String(64), default="")
    caricato_il: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    voci: Mapped[list["CostoDipendente"]] = relationship(
        back_populates="mese_rel", cascade="all, delete-orphan",
        order_by="CostoDipendente.nome")


class CostoDipendente(Base):
    """Per un dipendente: solo il costo totale del mese letto dal PDF (vedi costi.py), in centesimi."""
    __tablename__ = "costi_dipendenti"
    __table_args__ = (UniqueConstraint("costo_mese_id", "codice"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    costo_mese_id: Mapped[int] = mapped_column(ForeignKey("costi_mesi.id"), index=True)
    codice: Mapped[str] = mapped_column(String(30))
    nome: Mapped[str] = mapped_column(String(200))
    totale_cent: Mapped[int] = mapped_column(Integer)
    mese_rel: Mapped["CostoMese"] = relationship(back_populates="voci")


class SceltaTrasferta(Base):
    """Tariffa scelta a mano per una singola trasferta (collaboratore, giorno, città)."""
    __tablename__ = "scelte_trasferta"
    __table_args__ = (UniqueConstraint("mese_id", "collaboratore", "data", "citta"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    mese_id: Mapped[int] = mapped_column(ForeignKey("mesi.id"), index=True)
    collaboratore: Mapped[str] = mapped_column(String(200))
    data: Mapped[date] = mapped_column(Date)
    citta: Mapped[str] = mapped_column(String(200))
    tariffa: Mapped[str] = mapped_column(String(10))
    mese_rel: Mapped["Mese"] = relationship(back_populates="scelte")


class AuditEvento(Base):
    """Registro essenziale delle operazioni eseguite dagli utenti autenticati."""
    __tablename__ = "audit_eventi"
    id: Mapped[int] = mapped_column(primary_key=True)
    utente: Mapped[str] = mapped_column(String(64), default="")
    azione: Mapped[str] = mapped_column(String(20), default="")
    dettagli: Mapped[str] = mapped_column(String(300), default="")
    creato_il: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)


class Etichetta(Base):
    """Testo dell'interfaccia modificato da un amministratore (vedi app/etichette.py)."""
    __tablename__ = "etichette"
    id: Mapped[int] = mapped_column(primary_key=True)
    originale: Mapped[str] = mapped_column(String(1000), unique=True)
    testo: Mapped[str] = mapped_column(String(1000))


class SpeseMese(Base):
    """Note spese di un mese, lette dall'export Excel (un foglio per dipendente)."""
    __tablename__ = "spese_mesi"
    __table_args__ = (UniqueConstraint("anno", "mese"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    anno: Mapped[int] = mapped_column(Integer)
    mese: Mapped[int] = mapped_column(Integer)
    ditta: Mapped[str] = mapped_column(String(200), default="")
    nome_file: Mapped[str] = mapped_column(String(255), default="")
    caricato_da: Mapped[str] = mapped_column(String(64), default="")
    caricato_il: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    voci: Mapped[list["SpesaVoce"]] = relationship(
        back_populates="mese_rel", cascade="all, delete-orphan",
        order_by="(SpesaVoce.dipendente, SpesaVoce.data, SpesaVoce.id)")


class SpesaVoce(Base):
    """Una spesa. `rimborsabile_cent` = 0: pagata dall'azienda; altrimenti anticipata dal
    dipendente e rimborsata in busta paga. IBAN e codice fiscale non vengono salvati."""
    __tablename__ = "spese_voci"
    id: Mapped[int] = mapped_column(primary_key=True)
    spese_mese_id: Mapped[int] = mapped_column(
        ForeignKey("spese_mesi.id", ondelete="CASCADE"), index=True)
    dipendente: Mapped[str] = mapped_column(String(200))
    dipendente_norm: Mapped[str] = mapped_column(String(200), index=True)
    matricola: Mapped[str] = mapped_column(String(30), default="")
    tipo: Mapped[str] = mapped_column(String(20), default="spesa")   # spesa | chilometrico
    categoria: Mapped[str] = mapped_column(String(100))
    descrizione: Mapped[str] = mapped_column(String(300), default="")
    viaggio: Mapped[str] = mapped_column(String(300), default="")
    data: Mapped[date] = mapped_column(Date)
    km: Mapped[float | None] = mapped_column(Float, nullable=True)
    costo_cent: Mapped[int] = mapped_column(Integer)
    rimborsabile_cent: Mapped[int] = mapped_column(Integer, default=0)
    mese_rel: Mapped["SpeseMese"] = relationship(back_populates="voci")

    @property
    def costo(self) -> float:
        return self.costo_cent / 100

    @property
    def rimborsabile(self) -> float:
        return self.rimborsabile_cent / 100

    @property
    def pagata_da(self) -> str:
        return "Dipendente (rimborso in busta paga)" if self.rimborsabile_cent else "Azienda"
