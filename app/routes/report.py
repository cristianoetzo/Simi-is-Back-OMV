"""Report importi/costi con export Excel e PDF."""
import io
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select

from .. import calcolo, config
from ..models import CostoMese, Mese
from ..servizi import calcola_mese, confronto_costi, nomi_simi
from ..web import MESI_IT, euro, get_db, render, solo_admin

router = APIRouter()


def _dati_report(db, anno: int, mese: int | None = None) -> dict:
    mesi_db = db.scalars(select(Mese).where(Mese.anno == anno).order_by(Mese.mese)).all()
    costi_db = db.scalars(select(CostoMese).where(CostoMese.anno == anno)
                          .order_by(CostoMese.mese)).all()
    if mese is not None:
        mesi_db = [m for m in mesi_db if m.mese == mese]
        costi_db = [c for c in costi_db if c.mese == mese]
    mm, cc = {m.mese: m for m in mesi_db}, {c.mese: c for c in costi_db}
    dip, mensili, anomalie = {}, [], []
    dipendenti_non_simi = []

    def anomalia(tipo, periodo, nome="", dettaglio="", url=""):
        anomalie.append(dict(tipo=tipo, periodo=periodo, dipendente=nome,
                             dettaglio=dettaglio, url=url))

    for n in sorted(set(mm) | set(cc)):
        m, cm = mm.get(n), cc.get(n)
        periodo = f"{MESI_IT[n]} {anno}"
        records, imp, costo = [], 0.0, 0.0
        if m:
            df = calcola_mese(db, m)[0]
            records = df.to_dict("records")
            imp = float(calcolo.totali(df).get("totale", 0) or 0)
            for r in records:
                nome = str(r.get("Collaboratore", "")).strip()
                key = calcolo.norm_comune(nome)
                if key:
                    v = dip.setdefault(key, dict(nome=nome, sede=0.0, trasferte=0.0,
                        importo=0.0, costo=0.0, ha_importo=False, ha_costo=False))
                    v["sede"] += float(r.get("Importo sede", 0) or 0)
                    v["trasferte"] += float(r.get("Importo trasferta", 0) or 0)
                    v["importo"] += float(r.get("Importo totale", 0) or 0)
                    v["ha_importo"] = True
        if cm:
            confronto_periodo = confronto_costi(records if m else [], cm.voci, nomi_simi(db, m) if m else [])
            costo = confronto_periodo["tot_costo"]
            for voce in confronto_periodo["non_simi"]:
                dipendenti_non_simi.append(dict(
                    periodo=periodo, nome=voce["nome"], costo=voce["costo"]))
            for r_confronto in confronto_periodo["righe"]:
                if r_confronto["stato"] != "OK":
                    continue
                key = calcolo.norm_comune(r_confronto["nome"])
                if key:
                    v = dip.setdefault(key, dict(nome=r_confronto["nome"], sede=0.0,
                        trasferte=0.0, importo=0.0, costo=0.0,
                        ha_importo=False, ha_costo=False))
                    v["costo"] += r_confronto["costo"]
                    v["ha_costo"] = True
        mensili.append(dict(nome=MESI_IT[n], importi=round(imp, 2),
            costi=round(costo, 2), differenza=round(imp-costo, 2),
            copertura="Completa" if m and cm else "Solo importi" if m else "Solo costi non SIMI"))
        if m and not cm:
            anomalia("PDF costi mancante", periodo, dettaglio="Manca il PDF dei costi.",
                     url=f"/mesi/{m.id}")
        elif cm and not m:
            anomalia("Riepilogo ore mancante", periodo, dettaglio="Manca il riepilogo ore.",
                     url=f"/costi/{cm.id}")
        elif m and cm:
            for r in confronto_costi(records, cm.voci, nomi_simi(db, m))["righe"]:
                if r["stato"] != "OK":
                    anomalia(r["stato"], periodo, r["nome"],
                        "Dipendente presente solo in uno dei due archivi.", f"/mesi/{m.id}")
                elif abs(r["differenza"]) > 0.01:
                    anomalia("Differenza importi", periodo, r["nome"],
                        f"Scostamento: € {euro(r['differenza'])}.", f"/mesi/{m.id}")

    dipendenti = []
    for v in dip.values():
        imp, cos = round(v["importo"], 2), round(v["costo"], 2)
        dipendenti.append(dict(nome=v["nome"], sede=round(v["sede"], 2),
            trasferte=round(v["trasferte"], 2), importo=imp, costo=cos,
            differenza=round(imp-cos, 2),
            stato="OK" if v["ha_importo"] and v["ha_costo"] else
                  "Solo importo" if v["ha_importo"] else "SIMI senza importi" if v["ha_costo"] else "Solo costo"))
    dipendenti.sort(key=lambda x: x["nome"].casefold())
    dipendenti_non_simi.sort(key=lambda x: (x["periodo"], x["nome"].casefold()))
    ti, tc = round(sum(x["importi"] for x in mensili), 2), round(sum(x["costi"] for x in mensili), 2)
    return dict(anno=anno, mese=mese, mensili=mensili, dipendenti=dipendenti,
        dipendenti_non_simi=dipendenti_non_simi,
        anomalie=anomalie, tot_importi=ti, tot_costi=tc, differenza=round(ti-tc, 2),
        titolo=f"{MESI_IT[mese]} {anno}" if mese else f"Anno {anno}")

def _excel_report(dati):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = "Sintesi"
    ws.append(["Report Simi-is-Back", dati["titolo"]])
    ws.append(["Importi calcolati (€)", dati["tot_importi"]])
    ws.append(["Costi SIMI conteggiati (€)", dati["tot_costi"]])
    ws.append(["Differenza (€)", dati["differenza"]])
    ws.append([])
    ws.append(["Mese", "Importi calcolati (€)", "Costi (€)", "Differenza (€)", "Copertura"])
    for r in dati["mensili"]:
        ws.append([r["nome"], r["importi"], r["costi"], r["differenza"], r["copertura"]])
    ws.freeze_panes = "A7"
    dip = wb.create_sheet("Dipendenti")
    dip.append(["Dipendente", "Sede (€)", "Trasferte (€)", "Importo calcolato (€)",
                "Costo (€)", "Differenza (€)", "Stato"])
    for r in dati["dipendenti"]:
        dip.append([r["nome"], r["sede"], r["trasferte"], r["importo"],
                    r["costo"], r["differenza"], r["stato"]])
    non_simi = wb.create_sheet("Dipendenti non SIMI")
    non_simi.append(["Periodo", "Dipendente", "Costo escluso (€)"])
    for r in dati["dipendenti_non_simi"]:
        non_simi.append([r["periodo"], r["nome"], r["costo"]])
    an = wb.create_sheet("Anomalie")
    an.append(["Tipo", "Periodo", "Dipendente", "Dettaglio"])
    for r in dati["anomalie"]:
        an.append([r["tipo"], r["periodo"], r["dipendente"], r["dettaglio"]])
    for sh in wb.worksheets:
        # Nomi e testi vengono dai file importati: niente formule eseguibili in Excel.
        for row in sh.iter_rows():
            for c in row:
                if isinstance(c.value, str):
                    c.value = calcolo._sicuro(c.value)
        sh.auto_filter.ref = sh.dimensions if sh.max_row > 1 else "A1"
        for c in sh[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="16324F")
        for col in sh.columns:
            letter = get_column_letter(col[0].column)
            sh.column_dimensions[letter].width = min(42, max(12,
                max(len(str(c.value or "")) for c in col) + 2))
        for row in sh.iter_rows(min_row=2):
            for c in row:
                if isinstance(c.value, (int, float)) and c.column > 1:
                    c.number_format = '#,##0.00'
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()

def _pdf_report(dati):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image as RLImage
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=10*mm,
        rightMargin=10*mm, topMargin=10*mm, bottomMargin=10*mm)
    styles, story = getSampleStyleSheet(), []
    logo = next((config.data_dir() / f"logo_aziendale{e}" for e in
        (".png", ".jpg", ".jpeg", ".webp")
        if (config.data_dir() / f"logo_aziendale{e}").is_file()), None)
    if logo:
        try:
            story.append(RLImage(str(logo), width=38*mm, height=15*mm, kind="proportional"))
        except Exception:
            pass
    story += [Paragraph(f"<b>Report Nt Sardegna · {dati['titolo']}</b>", styles["Title"]),
        Spacer(1, 4*mm),
        Paragraph(f"Importi calcolati: <b>€ {euro(dati['tot_importi'])}</b> · "
            f"Costi: <b>€ {euro(dati['tot_costi'])}</b> · "
            f"Differenza: <b>€ {euro(dati['differenza'])}</b>", styles["BodyText"]),
        Spacer(1, 5*mm), Paragraph("<b>Riepilogo mensile</b>", styles["Heading2"])]

    def tabella(rows, widths):
        t = Table(rows, repeatRows=1, colWidths=widths)
        t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#16324f")),
            ("TEXTCOLOR",(0,0),(-1,0),colors.white),
            ("GRID",(0,0),(-1,-1),.3,colors.HexColor("#d9dfe6")),
            ("FONTSIZE",(0,0),(-1,-1),7),("PADDING",(0,0),(-1,-1),4)]))
        return t

    rows = [["Mese","Importi (€)","Costi (€)","Differenza (€)","Copertura"]]
    rows += [[r["nome"],euro(r["importi"]),euro(r["costi"]),euro(r["differenza"]),r["copertura"]]
             for r in dati["mensili"]]
    if len(rows) > 1:
        story += [tabella(rows,[48*mm,42*mm,42*mm,42*mm,55*mm]),Spacer(1,5*mm)]
    story.append(Paragraph("<b>Dettaglio dipendenti</b>",styles["Heading2"]))
    rows = [["Dipendente","Sede (€)","Trasferte (€)","Calcolato (€)","Costo (€)","Differenza (€)","Stato"]]
    rows += [[r["nome"],euro(r["sede"]),euro(r["trasferte"]),euro(r["importo"]),
              euro(r["costo"]),euro(r["differenza"]),r["stato"]] for r in dati["dipendenti"]]
    if len(rows) > 1:
        story += [tabella(rows,[54*mm,30*mm,30*mm,32*mm,30*mm,30*mm,35*mm]),Spacer(1,5*mm)]
    story.append(Paragraph("<b>Dipendenti non SIMI · costi esclusi dal totale</b>",styles["Heading2"]))
    rows = [["Periodo", "Dipendente", "Costo escluso (€)"]]
    rows += [[r["periodo"], r["nome"], euro(r["costo"])]
             for r in dati["dipendenti_non_simi"]]
    if len(rows) > 1:
        story += [tabella(rows,[45*mm,95*mm,45*mm]),Spacer(1,5*mm)]
    else:
        story.append(Paragraph("Nessun dipendente non SIMI.",styles["BodyText"]))
    story.append(Paragraph("<b>Anomalie rilevate</b>",styles["Heading2"]))
    rows = [["Tipo","Periodo","Dipendente","Dettaglio"]]
    rows += [[r["tipo"],r["periodo"],r["dipendente"],r["dettaglio"]] for r in dati["anomalie"]]
    if len(rows) > 1:
        story.append(tabella(rows,[42*mm,35*mm,48*mm,116*mm]))
    else:
        story.append(Paragraph("Nessuna anomalia rilevata.",styles["BodyText"]))
    doc.build(story)
    return out.getvalue()

@router.get("/report")
def pagina_report(request: Request, anno: int | None = None, mese: int | None = None,
                  u=Depends(solo_admin), db=Depends(get_db)):
    anni = sorted({m.anno for m in db.scalars(select(Mese)).all()} |
                  {c.anno for c in db.scalars(select(CostoMese)).all()})
    if not anni:
        anni = [date.today().year]
    if anno not in anni:
        anno = anni[-1]
    if mese == 0:
        mese = None
    if mese is not None and not 1 <= mese <= 12:
        raise HTTPException(400, "Mese non valido.")
    dati = _dati_report(db, anno, mese)
    return render(request, "report.html", u, dati=dati, anni=anni, mesi_it=MESI_IT)

@router.get("/report/esporta.xlsx")
def esporta_report_excel(anno: int, mese: int | None = None,
                         u=Depends(solo_admin), db=Depends(get_db)):
    if mese is not None and not 1 <= mese <= 12:
        raise HTTPException(400, "Mese non valido.")
    dati = _dati_report(db, anno, mese)
    nome = f"Report_Simi_{anno}" + (f"_{mese:02d}" if mese else "") + ".xlsx"
    return Response(_excel_report(dati),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{nome}"'})

@router.get("/report/esporta.pdf")
def esporta_report_pdf(anno: int, mese: int | None = None,
                       u=Depends(solo_admin), db=Depends(get_db)):
    if mese is not None and not 1 <= mese <= 12:
        raise HTTPException(400, "Mese non valido.")
    dati = _dati_report(db, anno, mese)
    nome = f"Report_Simi_{anno}" + (f"_{mese:02d}" if mese else "") + ".pdf"
    return Response(_pdf_report(dati), media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{nome}"'})
