import io
from datetime import date, datetime
from decimal import Decimal

from django.template.loader import render_to_string
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from xhtml2pdf import pisa


def fmt(value, kind):
    if value is None or value == "":
        return ""
    if isinstance(value, datetime):
        return timezone.localtime(value).strftime("%d-%m-%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d-%m-%Y")
    if kind == "money":
        return f"{Decimal(value):,.2f}"
    if kind == "num":
        d = Decimal(value)
        return f"{d:,.2f}".rstrip("0").rstrip(".") if d != d.to_integral() else f"{d:,.0f}"
    return str(value)


def display_rows(columns, rows):
    return [[fmt(v, columns[i][1]) for i, v in enumerate(r)] for r in rows]


def to_pdf(report, res, filters_text, biz):
    html = render_to_string("reports/report_pdf.html", {"report": report, "columns": res["columns"], "rows": display_rows(res["columns"], res["rows"]),
                            "totals": [fmt(v, res["columns"][i][1]) if i else v for i, v in enumerate(res["totals"])] if res["totals"] else None, "note": res["note"],
                            "filters": filters_text, "biz": biz, "now": timezone.localtime(), "numeric": [k in ("money", "num", "int") for _, k in res["columns"]]})
    buf = io.BytesIO()
    if pisa.CreatePDF(html, dest=buf, encoding="utf-8").err:
        raise RuntimeError("PDF generation failed")
    return buf.getvalue()


def to_xlsx(report, res, filters_text, biz):
    wb = Workbook()
    ws = wb.active
    ws.title = report.title[:31]
    ws["A1"], ws["A1"].font = f"{biz.business_name} - {report.title}", Font(bold=True, size=14)
    ws["A2"] = f"Generated {timezone.localtime():%d-%m-%Y %H:%M} | Filters: {filters_text}"
    head = 4
    fill = PatternFill("solid", fgColor="0B3C6D")
    for i, (label, kind) in enumerate(res["columns"], start=1):
        c = ws.cell(row=head, column=i, value=label)
        c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF"), fill, Alignment(horizontal="center", vertical="center", wrap_text=True)
    def write(r, values, bold=False):
        for i, v in enumerate(values, start=1):
            kind = res["columns"][i - 1][1]
            if isinstance(v, Decimal):
                v = float(v)
            if isinstance(v, datetime):
                v = timezone.localtime(v).replace(tzinfo=None)
            c = ws.cell(row=r, column=i, value=v)
            if isinstance(v, date) and not isinstance(v, datetime):
                c.number_format = "DD-MM-YYYY"
            elif kind == "money":
                c.number_format = "#,##0.00"
            elif kind == "num":
                c.number_format = "#,##0.##"
            if bold:
                c.font = Font(bold=True)
    r = head
    for row in res["rows"]:
        r += 1
        write(r, row)
    if res["totals"]:
        write(r + 1, res["totals"], bold=True)
    for i, (label, _) in enumerate(res["columns"], start=1):
        width = max([len(str(label))] + [len(fmt(row[i - 1], res["columns"][i - 1][1])) for row in res["rows"][:200]])
        ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 10), 50)
    ws.freeze_panes = ws.cell(row=head + 1, column=1)
    if res["note"]:
        ws.cell(row=r + 3, column=1, value=res["note"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
