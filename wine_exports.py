"""Generate local, in-memory exports for Favorites and Cellar."""
from datetime import date
from io import BytesIO
from math import ceil
from xml.sax.saxutils import escape


def euros(cents):
    return round(cents / 100, 2) if cents is not None else None


def excel_report(wines, *, cellar, template=False):
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Cellar" if cellar else "Favorites"
    price_label = ("Paid per bottle (EUR)" if template else "Average paid (EUR)") if cellar else "Asking price (EUR)"
    price_field = ("purchase_cents" if template else "paid_cents") if cellar else "asking_cents"
    columns = [
        ("Producer", "producer", 25), ("Wine", "name", 34), ("Vintage", "vintage", 13),
        ("Style", "style", 15), ("Region", "region", 23), ("Grapes", "grapes", 27),
        ("Taste tags", "tags", 32), ("Bottles", "quantity", 10), (price_label, price_field, 21),
        ("Personal / 5", "personal_score", 15), ("Vivino / 5", "vivino_score", 14),
        ("PDF rating", "pdf_rating", 24), ("Vivino link", "vivino_url", 35),
        ("Vivino checked", "vivino_checked", 17), ("Drink from", "drink_from", 13),
        ("Drink to", "drink_to", 13),
    ]
    if not cellar:
        columns.extend((("Notes and sources", "reason", 60), ("Favorite notes", "favorite_notes", 48),
                        ("Drank", "drank", 10)))
    columns.extend((("Taste palate", "taste_palate", 48), ("Goes well with", "goes_well_with", 48)))

    sheet.sheet_view.showGridLines = False
    sheet.column_dimensions["A"].width = 2
    sheet["B2"] = f"Wine Cellar | {sheet.title}"
    sheet["B2"].font = Font(name="Arial", size=14, bold=True, color="781F38")
    sheet["B3"] = ("Start on row 6. Wine is required. Leave optional fields blank."
                   if template else f"{date.today().isoformat()} | {len(wines)} wines")
    sheet["B3"].font = Font(name="Arial", size=10, color="66545B")
    final_column = get_column_letter(len(columns) + 1)
    sheet.auto_filter.ref = f"B5:{final_column}{len(wines) + 5}"
    sheet.freeze_panes = "D6"
    for column, (heading, field, width) in enumerate(columns, 2):
        sheet.column_dimensions[get_column_letter(column)].width = width
        sheet.cell(2, column).border = Border(bottom=Side(style="thin", color="B98F9B"))
        cell = sheet.cell(5, column, heading)
        cell.font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="781F38")
        for index, wine in enumerate(wines, 6):
            value = wine.get(field)
            if field == price_field:
                value = euros(value)
            elif field == "drank" and value is not None:
                value = bool(value)
            cell = sheet.cell(index, column)
            if isinstance(value, str) and value:
                cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
                cell.data_type = "s"
            elif value is not None and value != "":
                cell.value = value
            cell.font = Font(name="Arial", size=10, color="2D2026")
            cell.alignment = Alignment(vertical="top", wrap_text=isinstance(value, str))
            if index % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="FBF3EE")
            if field == price_field:
                cell.number_format = '"€"#,##0.0'
            elif field in ("personal_score", "vivino_score"):
                cell.number_format = "0.0"
            if isinstance(value, str):
                lines = sum(max(1, ceil(len(line) / max(1, width - 3))) for line in value.splitlines())
                height = min(280, max(14, lines * 14))
                dimension = sheet.row_dimensions[index]
                dimension.height = max(dimension.height or 14, height)
    sheet.row_dimensions[5].height = 19
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def pdf_report(wines, *, cellar):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

    output = BytesIO()
    title = "Cellar inventory" if cellar else "Favorites"
    page_size = landscape(A4)
    burgundy = colors.HexColor("#781F38")
    ink = colors.HexColor("#2D2026")
    document = SimpleDocTemplate(
        output, pagesize=page_size, leftMargin=30, rightMargin=30, topMargin=30,
        bottomMargin=38, title=f"Wine Cellar | {title}",
    )
    heading = ParagraphStyle("Wine title", fontName="Times-Bold", fontSize=26, leading=29,
                             textColor=burgundy)
    body = ParagraphStyle("Wine row", fontName="Helvetica", fontSize=8.5, leading=11,
                          textColor=ink, splitLongWords=True)
    label = ParagraphStyle("Wine header", parent=body, fontName="Helvetica-Bold",
                           textColor=colors.white)
    meta = ParagraphStyle("Wine metadata", parent=body, fontSize=10,
                          textColor=colors.HexColor("#66545B"))

    def cell(value, style=body):
        return Paragraph(escape(str(value if value is not None and value != "" else "-")), style)

    def number(value):
        return f"{value:.1f}" if value is not None else "-"

    prices = "Avg. paid (EUR)" if cellar else "Asking (EUR)"
    price_field = "paid_cents" if cellar else "asking_cents"
    headers = ("Wine / vintage", "Style", "Region / grapes", "Bottles", prices,
               "Vivino / personal", "PDF rating", "Drink from / to")
    data = [[cell(item, label) for item in headers]]
    for wine in wines:
        name = " / ".join(wine[field] for field in ("producer", "name", "vintage") if wine[field])
        location = " / ".join(wine[field] for field in ("region", "grapes") if wine[field])
        first, last = wine["drink_from"], wine["drink_to"]
        years = f"{first or '-'} / {last or '-'}" if first or last else "-"
        values = (name, wine["style"], location, wine["quantity"], number(euros(wine[price_field])),
                  f"{number(wine['vivino_score'])} / {number(wine['personal_score'])}",
                  wine["pdf_rating"], years)
        data.append([cell(value) for value in values])
    table = LongTable(data, colWidths=[165, 61, 143, 43, 76, 96, 93, 88],
                      repeatRows=1, splitInRow=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), burgundy),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#FBF3EE")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    count = f"{len(wines)} wines"
    if cellar:
        count += f" / {sum(wine['quantity'] for wine in wines)} bottles"
    story = [Paragraph(title, heading), Spacer(1, 6),
             Paragraph(f"{date.today().isoformat()} | {count}", meta), Spacer(1, 15), table]

    def footer(canvas, doc):
        width, _ = page_size
        canvas.setStrokeColor(colors.HexColor("#D9C5C1"))
        canvas.line(30, 30, width - 30, 30)
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(ink)
        canvas.drawString(30, 18, f"Wine Cellar | {title}")
        canvas.drawRightString(width - 30, 18, f"Page {doc.page}")

    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return output.getvalue()

