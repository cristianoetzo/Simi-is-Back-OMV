"""Report importi/costi con export Excel e PDF."""
import io
from datetime import date
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select

from .. import calcolo, config, etichette, excel
from ..confronto import ORE_E_COSTO, SOLO_ORE, Archivio, copertura
from ..models import Gruppo
from ..web import MESI_IT, allegato, euro, get_db, render, solo_admin

router = APIRouter()


def _dati_report(db, anno: int, mese: int | None = None, gruppo_id: int | None = None) -> dict:
    """Dati del report; con `gruppo_id` solo i lavoratori di quel gruppo (0 o None = tutti)."""
    if mese is not None and not 1 <= mese <= 12:
        raise HTTPException(400, "Mese non valido.")
    gruppo = db.get(Gruppo, gruppo_id) if gruppo_id else None
    if gruppo_id and gruppo is None:
        raise HTTPException(404, "Gruppo non trovato.")
    membri = {x.collaboratore_norm for x in gruppo.membri} if gruppo else set()

    def incluso(nome):
        return gruppo is None or calcolo.chiave_nome(nome) in membri

    archivio = Archivio(db)
    dip, mensili, anomalie, dipendenti_senza_ore = {}, [], [], []

    def dipendente(nome):
        return dip.setdefault(calcolo.norm_comune(nome), dict(
            nome=nome, sede=0.0, trasferte=0.0, importo=0.0, costo=0.0,
            ha_costo=False))

    for n in archivio.periodi(anno, mese):
        m, cm = archivio.mese(anno, n), archivio.costo(anno, n)
        imp, costo, costo_senza_ore = 0.0, 0.0, 0.0
        if m:
            df = archivio.riepilogo(m)
            df = df.loc[[incluso(x) for x in df["Collaboratore"]]]
            imp = float(calcolo.totali(df).get("totale", 0) or 0)
            for r in df.to_dict("records"):
                nome = str(r.get("Collaboratore", "")).strip()
                if calcolo.norm_comune(nome):
                    v = dipendente(nome)
                    v["sede"] += float(r.get("Importo sede", 0) or 0)
                    v["trasferte"] += float(r.get("Importo trasferta", 0) or 0)
                    v["importo"] += float(r.get("Importo totale", 0) or 0)
        if cm:
            confronto = archivio.confronto(anno, n)
            righe = [r for r in confronto["righe"] if incluso(r["nome"])]
            senza_ore = [r for r in archivio.senza_ore(anno, n) if incluso(r["nome"])]
            costo = round(sum(r["costo"] for r in righe), 2)
            costo_senza_ore = round(sum(r["costo"] for r in senza_ore), 2)
            dipendenti_senza_ore.extend(senza_ore)
            for r in righe:
                if r["stato"] == ORE_E_COSTO and calcolo.norm_comune(r["nome"]):
                    v = dipendente(r["nome"])
                    v["costo"] += r["costo"]
                    v["ha_costo"] = True
        mensili.append(dict(nome=MESI_IT[n], importi=round(imp, 2),
            costi=round(costo, 2), differenza=round(imp-costo, 2),
            costi_senza_ore=costo_senza_ore, copertura=copertura(bool(m), bool(cm))))
        # Gli archivi mancanti non riguardano un dipendente: restano anche nel report di gruppo.
        anomalie.extend(a for a in archivio.anomalie(anno, n)
                        if not a["dipendente"] or incluso(a["dipendente"]))

    dipendenti = []
    for v in dip.values():
        imp, cos = round(v["importo"], 2), round(v["costo"], 2)
        dipendenti.append(dict(nome=v["nome"], sede=round(v["sede"], 2),
            trasferte=round(v["trasferte"], 2), importo=imp, costo=cos,
            differenza=round(imp-cos, 2),
            stato=ORE_E_COSTO if v["ha_costo"] else SOLO_ORE))
    dipendenti.sort(key=lambda x: x["nome"].casefold())
    ti, tc = round(sum(x["importi"] for x in mensili), 2), round(sum(x["costi"] for x in mensili), 2)
    et = etichette.traduttore(db)
    titolo = f"{MESI_IT[mese]} {anno}" if mese else f"{et('Anno')} {anno}"
    if gruppo:
        titolo += f" · {et('Gruppo')} {gruppo.nome}"
    return dict(anno=anno, mese=mese, gruppo=gruppo, mensili=mensili, dipendenti=dipendenti,
        dipendenti_senza_ore=dipendenti_senza_ore,
        tot_senza_ore=round(sum(x["costo"] for x in dipendenti_senza_ore), 2),
        anomalie=anomalie, tot_importi=ti, tot_costi=tc, differenza=round(ti-tc, 2),
        titolo=titolo)


def _nome_file(dati: dict, estensione: str) -> str:
    nome = f"Report_Simi_{dati['anno']}" + (f"_{dati['mese']:02d}" if dati["mese"] else "")
    if dati["gruppo"]:
        # Solo lettere e cifre: il nome del gruppo è scritto a mano e finisce in un'intestazione.
        gruppo = calcolo.norm_comune(dati["gruppo"].nome).replace(" ", "_")
        nome += f"_{gruppo or dati['gruppo'].id}"
    return f"{nome}.{estensione}"


def _excel_report(dati, et):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = excel.nome_foglio(et("Sintesi"), [])
    ws.append([et("Report Simi-is-Back"), dati["titolo"]])
    ws.append([et("Importi calcolati (€)"), dati["tot_importi"]])
    ws.append([et("Costi dipendenti con ore SIMI (€)"), dati["tot_costi"]])
    ws.append([et("Margine operativo: importi meno costi con ore SIMI (€)"), dati["differenza"]])
    ws.append([et("Costi dipendenti senza ore SIMI, esclusi dal margine operativo (€)"),
               dati["tot_senza_ore"]])
    ws.append([])
    ws.append([et(x) for x in ("Mese", "Importi calcolati (€)", "Costi con ore SIMI (€)", "Margine operativo (€)",
               "Costi senza ore SIMI (€)", "Dati caricati")])
    for r in dati["mensili"]:
        ws.append([r["nome"], r["importi"], r["costi"], r["differenza"],
                   r["costi_senza_ore"], et(r["copertura"])])
    ws.freeze_panes = "A8"
    dip = wb.create_sheet(excel.nome_foglio(et("Con ore SIMI"), wb.sheetnames))
    dip.append([et(x) for x in ("Dipendente", "Sede (€)", "Trasferte (€)", "Importo calcolato (€)",
                "Costo con ore SIMI (€)", "Margine operativo (€)", "Dati presenti")])
    for r in dati["dipendenti"]:
        dip.append([r["nome"], r["sede"], r["trasferte"], r["importo"],
                    r["costo"], r["differenza"], et(r["stato"])])
    senza_ore = wb.create_sheet(excel.nome_foglio(et("Senza ore SIMI"), wb.sheetnames))
    senza_ore.append([et(x) for x in ("Periodo", "Dipendente", "Costo senza ore SIMI (€)", "Motivo")])
    for r in dati["dipendenti_senza_ore"]:
        senza_ore.append([r["periodo"], r["nome"], r["costo"], et(r["motivo"])])
    an = wb.create_sheet(excel.nome_foglio(et("Anomalie"), wb.sheetnames))
    an.append([et(x) for x in ("Tipo", "Periodo", "Dipendente", "Dettaglio")])
    for r in dati["anomalie"]:
        an.append([et(r["tipo"]), r["periodo"], r["dipendente"], et(r["dettaglio"])])
    for sh in wb.worksheets:
        # Nomi e testi vengono dai file importati: niente formule eseguibili in Excel.
        for row in sh.iter_rows():
            for c in row:
                if isinstance(c.value, str):
                    c.value = excel.sicuro(c.value)
        sh.auto_filter.ref = sh.dimensions if sh.max_row > 1 else "A1"
        for c in sh[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="16324F")
        excel.adatta_colonne(sh, margine=2, minimo=12, massimo=42)
        for row in sh.iter_rows(min_row=2):
            for c in row:
                if isinstance(c.value, (int, float)) and c.column > 1:
                    c.number_format = excel.FORMATO_EURO
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()

def _pdf_report(dati, et):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image as RLImage
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=10*mm,
        rightMargin=10*mm, topMargin=10*mm, bottomMargin=10*mm)
    styles, story = getSampleStyleSheet(), []
    normale = ParagraphStyle("cella", fontName="Helvetica", fontSize=7, leading=8.4)
    intestazione = ParagraphStyle("intestazione", parent=normale, textColor=colors.white)

    def testo(originale):
        return escape(et(originale))

    def cella(originale, stile=normale):
        """Le etichette modificate vanno a capo: possono essere più lunghe della colonna."""
        nuovo = et(originale)
        return originale if nuovo == originale else Paragraph(escape(nuovo), stile)

    def titoli(*colonne):
        return [cella(c, intestazione) for c in colonne]

    logo = config.logo_aziendale()
    if logo:
        try:
            story.append(RLImage(str(logo), width=38*mm, height=15*mm, kind="proportional"))
        except Exception:
            pass
    story += [Paragraph(f"<b>{testo('Report Nt Sardegna')} · {escape(dati['titolo'])}</b>", styles["Title"]),
        Spacer(1, 4*mm),
        Paragraph(f"{testo('Importi calcolati')}: <b>€ {euro(dati['tot_importi'])}</b> · "
            f"{testo('Costi con ore SIMI')}: <b>€ {euro(dati['tot_costi'])}</b> · "
            f"{testo('Margine operativo')}: <b>€ {euro(dati['differenza'])}</b><br/>"
            f"{testo('Costi senza ore SIMI (esclusi dal margine operativo)')}: "
            f"<b>€ {euro(dati['tot_senza_ore'])}</b>", styles["BodyText"]),
        Spacer(1, 5*mm), Paragraph(f"<b>{testo('Riepilogo mensile')}</b>", styles["Heading2"])]

    def tabella(rows, widths):
        t = Table(rows, repeatRows=1, colWidths=widths)
        t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#16324f")),
            ("TEXTCOLOR",(0,0),(-1,0),colors.white),
            ("GRID",(0,0),(-1,-1),.3,colors.HexColor("#d9dfe6")),
            ("FONTSIZE",(0,0),(-1,-1),7),("PADDING",(0,0),(-1,-1),4)]))
        return t

    rows = [titoli("Mese","Importi calcolati (€)","Costi con ore SIMI (€)","Margine operativo (€)",
             "Costi senza ore SIMI (€)","Dati caricati")]
    rows += [[r["nome"],euro(r["importi"]),euro(r["costi"]),euro(r["differenza"]),
              euro(r["costi_senza_ore"]),cella(r["copertura"])]
             for r in dati["mensili"]]
    if len(rows) > 1:
        story += [tabella(rows,[36*mm,40*mm,42*mm,38*mm,44*mm,60*mm]),Spacer(1,5*mm)]
    story.append(Paragraph(f"<b>{testo('Dipendenti con ore SIMI')}</b>",styles["Heading2"]))
    rows = [titoli("Dipendente","Sede (€)","Trasferte (€)","Importo calcolato (€)","Costo (€)","Margine operativo (€)","Dati presenti")]
    rows += [[r["nome"],euro(r["sede"]),euro(r["trasferte"]),euro(r["importo"]),
              euro(r["costo"]),euro(r["differenza"]),cella(r["stato"])] for r in dati["dipendenti"]]
    if len(rows) > 1:
        story += [tabella(rows,[54*mm,30*mm,30*mm,32*mm,30*mm,30*mm,35*mm]),Spacer(1,5*mm)]
    story.append(Paragraph(f"<b>{testo('Dipendenti senza ore SIMI · costi esclusi dal margine operativo')}</b>",styles["Heading2"]))
    rows = [titoli("Periodo", "Dipendente", "Costo senza ore SIMI (€)", "Motivo")]
    rows += [[r["periodo"], r["nome"], euro(r["costo"]), cella(r["motivo"])]
             for r in dati["dipendenti_senza_ore"]]
    if len(rows) > 1:
        story += [tabella(rows,[40*mm,85*mm,45*mm,65*mm]),Spacer(1,5*mm)]
    else:
        story.append(Paragraph(testo("Nessun costo di dipendenti senza ore SIMI."),styles["BodyText"]))
    story.append(Paragraph(f"<b>{testo('Anomalie rilevate')}</b>",styles["Heading2"]))
    rows = [titoli("Tipo","Periodo","Dipendente","Dettaglio")]
    rows += [[cella(r["tipo"]),r["periodo"],r["dipendente"],cella(r["dettaglio"])] for r in dati["anomalie"]]
    if len(rows) > 1:
        story.append(tabella(rows,[42*mm,35*mm,48*mm,116*mm]))
    else:
        story.append(Paragraph(testo("Nessuna anomalia rilevata."),styles["BodyText"]))
    doc.build(story)
    return out.getvalue()

@router.get("/report")
def pagina_report(request: Request, anno: int | None = None, mese: int | None = None,
                  gruppo: int | None = None, u=Depends(solo_admin), db=Depends(get_db)):
    anni = Archivio(db).anni() or [date.today().year]
    if anno not in anni:
        anno = anni[-1]
    if mese == 0:
        mese = None
    dati = _dati_report(db, anno, mese, gruppo)
    gruppi = db.scalars(select(Gruppo).order_by(Gruppo.nome)).all()
    return render(request, "report.html", u, dati=dati, anni=anni, mesi_it=MESI_IT, gruppi=gruppi)

@router.get("/report/esporta.xlsx")
def esporta_report_excel(anno: int, mese: int | None = None, gruppo: int | None = None,
                         u=Depends(solo_admin), db=Depends(get_db)):
    dati = _dati_report(db, anno, mese, gruppo)
    return allegato(_excel_report(dati, etichette.traduttore(db)), _nome_file(dati, "xlsx"), excel.TIPO_XLSX)

@router.get("/report/esporta.pdf")
def esporta_report_pdf(anno: int, mese: int | None = None, gruppo: int | None = None,
                       u=Depends(solo_admin), db=Depends(get_db)):
    dati = _dati_report(db, anno, mese, gruppo)
    return allegato(_pdf_report(dati, etichette.traduttore(db)), _nome_file(dati, "pdf"), "application/pdf")
