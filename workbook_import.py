"""Read spreadsheet snapshots and compare them with the local wine catalog."""
from datetime import date, datetime
from io import BytesIO
import re
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

import cellar
from duplicates import MatchIndex, full_name, identity_key, normalize

WINE_FIELDS = (
    "producer", "name", "vintage", "region", "grapes", "style", "tags",
    "vivino_score", "vivino_url", "vivino_checked",
)
FIELDS = {
    "producer": ("Producer", "Winery", "Producent", "Wijnhuis", "Domaine"),
    "name": ("Wine", "Wine name", "Name", "Wijn", "Wijnnaam", "Wine / vintage", "Wine name / vintage"),
    "vintage": ("Vintage", "Year", "Jaargang", "Oogstjaar"),
    "style": ("Style", "Type", "Wine style", "Stijl", "Kleur"),
    "region": ("Region", "Appellation", "Regio", "Gebied"),
    "country": ("Country", "Land"),
    "grapes": ("Grapes", "Grape", "Variety", "Grape varieties", "Druif", "Druiven"),
    "tags": ("Taste tags", "Taste", "Taste profile", "Smaak", "Smaakprofiel"),
    "quantity": ("Bottles", "Amount", "Quantity", "Qty", "Stock", "Bottle count", "Aantal", "Flessen", "Voorraad"),
    "asking_cents": ("Asking price (EUR)", "Asking price", "Asking (EUR)", "Asking (€)", "Vraagprijs"),
    "generic_price": ("Price", "Price (EUR)", "Prijs", "Prijs (EUR)", "Prijs (€)"),
    "paid_cents": ("Average paid (EUR)", "Avg. paid (€)", "Average paid", "Avg paid", "Avg. paid (EUR)"),
    "purchase_cents": ("Paid per bottle", "Paid per bottle (EUR)", "Paid per bottle (€)", "Aankoopprijs"),
    "personal_score": ("Personal / 5", "Personal score", "Eigen score"),
    "vivino_score": ("Vivino / 5", "Vivino score", "Vivino rating", "Vivino", "Vivino /5"),
    "pdf_rating": ("PDF rating", "PDF score"),
    "vivino_url": ("Vivino link", "Vivino URL", "Vivino wine URL"),
    "vivino_checked": ("Vivino checked", "Vivino date checked", "Rating checked on"),
    "drink_from": ("Drink from", "Best drink from", "Drinking from", "Drink year from",
                   "Drink from (year)", "Start drinking", "Drink vanaf"),
    "drink_to": ("Drink to", "Best drink to", "Drinking to", "Drink year to",
                 "Drink to (year)", "Drink by", "Drink tot"),
    "drink_window": ("Drinking window", "Drink window", "Best drinking window", "Drink from / to",
                     "Drink from/to", "Drinkvenster"),
    "reason": ("Notes and sources", "Notes", "Source notes", "Why", "Opmerkingen", "Notities"),
    "favorite_notes": ("Favorite notes", "Personal notes", "Eigen notities"),
    "taste_palate": ("Taste palate", "Taste palette", "Smaakpalet"),
    "goes_well_with": ("Goes well with", "Food pairings", "Wijn-spijs"),
    "drank": ("Drank", "Tasted", "Gedronken", "Geproefd"),
    "reference": ("Reference", "Source URL", "Bron"),
    "rating_scope": ("Vivino rating scope", "Rating scope"),
}
ALIASES = {normalize(label): key for key, names in FIELDS.items() for label in names}
STYLES = {normalize(style): style for style in cellar.STYLES} | {
    "rood": "Red", "wit": "White", "mousserend": "Sparkling", "red wine": "Red",
    "white wine": "White", "sparkling wine": "Sparkling", "champagne": "Sparkling",
}
PRICES = {"asking_cents", "generic_price", "paid_cents", "purchase_cents"}
SOURCE_LINE = re.compile(r"^Source:\s*(.+?),\s*page\s+\d+\s*$", re.I)


def text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def web_url(value, *, vivino=False):
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    if parsed.scheme not in ("https", "http") or not host or parsed.username:
        raise ValueError("use an HTTP or HTTPS link")
    if vivino and not (host == "vivino.com" or host.endswith(".vivino.com")):
        raise ValueError("use a Vivino link")
    return value


def typed_value(field, value):
    raw = text(value)
    if not raw:
        return None
    if field == "drank":
        if raw.casefold() in ("true", "yes", "1", "ja"):
            return True
        if raw.casefold() in ("false", "no", "0", "nee"):
            return False
        raise ValueError("use Yes or No")
    if field in PRICES:
        raw = re.sub(r"(?i)\bEUR\b|€|\s", "", raw)
        if "," in raw and "." in raw:
            raw = raw.replace(".", "") if raw.rfind(",") > raw.rfind(".") else raw.replace(",", "")
        return cellar.cents(raw)
    if field == "quantity":
        if not re.fullmatch(r"\d+", raw) or int(raw) > 10000:
            raise ValueError("enter a whole bottle count from 0 to 10,000")
        return int(raw)
    if field in ("vivino_score", "personal_score"):
        return cellar.optional_number(raw.removesuffix("/5").strip(), 1, 5, "Score")
    if field == "style":
        if normalize(raw) not in STYLES:
            raise ValueError("unrecognized wine style")
        return STYLES[normalize(raw)]
    if field in ("drink_from", "drink_to"):
        if isinstance(value, date):
            raw = str(value.year)
        return cellar.drinking_years(raw, "")[0]
    if field == "drink_window":
        match = re.fullmatch(r"(\d{4})\s*(?:[-–—/]|to|tot)\s*(\d{4})", raw, re.I)
        if not match:
            raise ValueError("use a year range such as 2026–2031")
        return cellar.drinking_years(*match.groups())
    if field == "vintage":
        if raw.upper() in ("NV", "N.V.", "NON-VINTAGE"):
            return "NV"
        if not re.fullmatch(r"\d{4}", raw):
            raise ValueError("enter a four-digit vintage or NV")
    if field == "vivino_checked":
        return value.date().isoformat() if isinstance(value, datetime) else date.fromisoformat(raw[:10]).isoformat()
    if field in ("vivino_url", "reference"):
        return web_url(raw, vivino=field == "vivino_url")
    return raw


def check_package(data):
    if len(data) > 15 * 1024 * 1024:
        raise ValueError("Choose an Excel workbook under 15 MB.")
    try:
        with ZipFile(BytesIO(data)) as package:
            parts = package.infolist()
            if len(parts) > 1500 or sum(part.file_size for part in parts) > 64 * 1024 * 1024:
                raise ValueError("This workbook is too large to load. Export a smaller sheet.")
    except BadZipFile:
        raise ValueError("Choose a valid .xlsx workbook.") from None


def read_workbook(data, *, cellar_page):
    """Return recognized sheet rows with typed values and optional field warnings."""
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException
    from xml.etree.ElementTree import ParseError

    check_package(data)
    try:
        book = load_workbook(BytesIO(data), data_only=True, keep_links=False)
    except (InvalidFileException, BadZipFile, ParseError, KeyError, ValueError):
        raise ValueError("Excel could not read this workbook. Save it as a new .xlsx and retry.") from None
    sheets = {}
    try:
        for sheet in book.worksheets:
            if sheet.max_column > 150 or sheet.max_row > 20000:
                continue
            records = iter(sheet.iter_rows())
            columns = {}
            for _ in range(25):
                row = next(records, ())
                columns = {}
                for index, cell in enumerate(row):
                    field = ALIASES.get(normalize(text(cell.value)))
                    if field:
                        columns.setdefault(field, index)
                if "name" in columns:
                    break
            if "name" not in columns:
                continue
            entries = []
            for row in records:
                name_cell = row[columns["name"]]
                if not text(name_cell.value) or name_cell.data_type == "e":
                    continue
                values = {}
                warnings = []
                for field, column in columns.items():
                    cell = row[column]
                    value = cell.value
                    link = getattr(cell, "hyperlink", None)
                    if field in ("vivino_url", "reference") and link and link.target:
                        value = link.target
                    if cell.data_type == "e":
                        warnings.append(f"{FIELDS[field][0]}: spreadsheet error")
                        continue
                    try:
                        parsed = typed_value(field, value)
                        if parsed is not None:
                            values[field] = parsed
                    except ValueError as error:
                        warnings.append(f"{FIELDS[field][0]}: {error}")
                if not values.get("name"):
                    continue
                window = values.pop("drink_window", None)
                if window:
                    values.setdefault("drink_from", window[0])
                    values.setdefault("drink_to", window[1])
                generic = values.pop("generic_price", None)
                if generic is not None:
                    values.setdefault("paid_cents" if cellar_page else "asking_cents", generic)
                country = values.pop("country", "")
                if country:
                    if not values.get("region"):
                        values["region"] = country
                    elif normalize(country) not in normalize(values["region"]):
                        values["region"] += f", {country}"
                reference = values.pop("reference", "")
                if reference and reference not in values.get("reason", ""):
                    values["reason"] = "\n".join(filter(None, (values.get("reason"), f"Workbook reference: {reference}")))
                entries.append({"row": name_cell.row, "values": values, "warnings": warnings})
            sheets[sheet.title] = entries
    finally:
        book.close()
    if not sheets:
        raise ValueError("No sheet has a recognizable wine-name column. Use a header like Wine, Wine name, or Wijn.")
    return sheets


def source_anchors(notes):
    lines = (notes or "").splitlines()
    return {
        (normalize(line), normalize(evidence))
        for line, evidence in zip(lines, lines[1:])
        if SOURCE_LINE.match(line.strip()) and len(normalize(evidence)) >= 15
    }


def name_key(wine):
    value = full_name(wine)
    value = re.sub(r"\b(?:[a-z] ){2,}", lambda match: match.group().replace(" ", "") + " ", value)
    return re.sub(r"\s+(?:red|white|rood|wit|sparkling|rose)$", "", value)


def identity(values):
    return {field: values.get(field) or "" for field in ("producer", "name", "vintage", "style", "region", "grapes")}


def compare_catalog(entries, wines):
    index = MatchIndex(wines)
    names = {}
    sources = {}
    for position, wine in enumerate(wines):
        names.setdefault(name_key(wine), set()).add(position)
        for anchor in source_anchors(wine.get("reason")):
            sources.setdefault(anchor, set()).add(position)
    for entry in entries:
        values = entry["values"]
        incoming = identity(values)
        candidates = {}
        for position in names.get(name_key(incoming), ()):
            candidates[position] = (3, "Matching name")
        for anchor in source_anchors(values.get("reason")):
            for position in sources.get(anchor, ()):
                candidates[position] = (4, "Matching source notes")
        for position, reason in index.matches(incoming):
            candidates.setdefault(position, (1, reason))
        compatible = []
        for position, (score, reason) in candidates.items():
            existing = wines[position]
            if incoming["vintage"] and existing["vintage"] and incoming["vintage"] != existing["vintage"]:
                continue
            has_same_vintage = incoming["vintage"] == existing["vintage"]
            compatible.append((score, has_same_vintage, existing["id"], reason))
        compatible.sort(key=lambda item: (-item[0], not item[1], item[2]))
        best = compatible[0] if compatible else None
        ambiguous = bool(best and len(compatible) > 1 and best[:2] == compatible[1][:2])
        yield {
            "entry": entry, "candidates": compatible, "best": None if ambiguous else best,
            "status": "Ambiguous" if ambiguous else best[3] if best else "New wine",
        }


def catalog(connection=None):
    known = {row["wine_id"]: row for row in cellar.rows("SELECT * FROM shortlist", connection=connection)}
    return [{**wine, **known.get(wine["id"], {"asking_cents": None, "reason": ""}),
             "is_favorite": wine["id"] in known}
            for wine in cellar.inventory(connection=connection)]


def blank(field, value):
    return value is None or value == "" or (field == "style" and value == "Other")


def planned_values(incoming, stored, replace, include_counts):
    changes = {}
    for field in (*WINE_FIELDS, "asking_cents", "pdf_rating", "drink_from", "drink_to", "reason",
                  "favorite_notes", "drank", "taste_palate", "goes_well_with"):
        value = incoming.get(field)
        if blank(field, value):
            continue
        old = stored.get(field)
        if field in ("vivino_score", "vivino_checked") and incoming.get("rating_scope"):
            scope = normalize(incoming["rating_scope"])
            target_vintage = stored.get("vintage") or incoming.get("vintage")
            if target_vintage and scope in ("all vintages", "overall", "all years"):
                continue
        if field == "vivino_checked" and "vivino_score" not in incoming and "vivino_url" not in incoming:
            continue
        if value != old and (replace or blank(field, old)):
            changes[field] = value
    if "vivino_score" in changes and incoming.get("rating_scope"):
        reason = changes.get("reason", stored.get("reason", "")) or ""
        note = f"Workbook Vivino rating scope: {incoming['rating_scope']}"
        if note not in reason:
            changes["reason"] = "\n".join(filter(None, (reason, note)))
    if stored.get("vivino_score") is None and "vivino_score" not in changes and "pdf_rating" in changes:
        if (pdf_score := cellar.vivino_from_pdf(changes["pdf_rating"])) is not None:
            changes["vivino_score"] = pdf_score
    if include_counts and "quantity" in incoming and incoming["quantity"] != stored.get("quantity", 0):
        changes["quantity"] = incoming["quantity"]
    return changes


def apply_changes(selected, *, cellar_page, apply_counts, distinct_rows=()):
    """Apply the reviewed rows and any stock adjustments in one transaction."""
    with cellar.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        current = {wine["id"]: wine for wine in catalog(db)}
        new_rows = {index: {"values": incoming} for index, (incoming, target, _) in enumerate(selected)
                    if target is None and index not in distinct_rows}
        possible_duplicates = {
            index for index, match in zip(new_rows, compare_catalog(new_rows.values(), list(current.values())))
            if match["candidates"]
        }
        used = set()
        for index, (incoming, target, replace) in enumerate(selected):
            name = incoming["name"]
            old = {}
            if target is not None:
                wine_id = target["id"]
                if wine_id in used:
                    raise ValueError(f"{name}: more than one selected row targets the same wine.")
                if current.get(wine_id) != target:
                    raise ValueError(f"{name}: the catalog changed. Review the current match before applying.")
                old = target
                old_vintage, new_vintage = old["vintage"], incoming.get("vintage")
                if old_vintage and new_vintage and old_vintage != new_vintage:
                    raise ValueError(f"{name}: the selected wine has a different vintage.")
            changes = planned_values(incoming, old, replace, cellar_page and (apply_counts or target is None))
            merged = {**old, **changes}
            values = tuple(merged.get(field, "Other" if field == "style" else None if field == "vivino_score" else "")
                           for field in WINE_FIELDS)
            years = cellar.drinking_years(merged.get("drink_from"), merged.get("drink_to"))
            before = db.total_changes
            if target is None:
                cellar.validate_new_wine(db, values, distinct=index in distinct_rows)
                if index in possible_duplicates:
                    raise ValueError(f"{name}: a possible workbook match exists. Choose the existing wine "
                                     "or confirm it is a different wine.")
                wine_id = cellar.save_wine(values, connection=db, allow_partial=True)
                if db.total_changes == before or wine_id in used:
                    raise ValueError(f"{name}: this wine already exists. Select the matching record.")
            elif any(field in changes for field in WINE_FIELDS):
                if identity_key(identity(merged)) != identity_key(identity(old)):
                    cellar.validate_new_wine(db, values, exclude_id=wine_id)
                cellar.save_wine(values, wine_id, connection=db, allow_partial=True)
            used.add(wine_id)
            cellar.save_window(db, wine_id, years)
            cellar.save_favorite_details(db, wine_id, changes.get("favorite_notes"), changes.get("drank"))
            cellar.save_profile(db, wine_id, changes.get("taste_palate"), changes.get("goes_well_with"))
            if not cellar_page or not old or "quantity" in changes or "asking_cents" in changes or "reason" in changes:
                db.execute("""
                    INSERT INTO shortlist VALUES (?, ?, ?)
                    ON CONFLICT (wine_id) DO UPDATE SET asking_cents = excluded.asking_cents,
                        reason = excluded.reason
                """, (wine_id, merged.get("asking_cents"), merged.get("reason", "")))
            if "pdf_rating" in changes:
                db.execute("""
                    INSERT INTO pdf_rating VALUES (?, ?)
                    ON CONFLICT (wine_id) DO UPDATE SET rating = excluded.rating
                """, (wine_id, changes["pdf_rating"]))
            new_quantity = changes.get("quantity", old.get("quantity", 0))
            difference = new_quantity - old.get("quantity", 0)
            if difference > 0:
                cellar.receive(wine_id, difference, incoming.get("purchase_cents"), connection=db,
                               action="Workbook added")
            elif difference < 0:
                remaining = -difference
                lots = cellar.rows("SELECT id, quantity FROM lot WHERE wine_id = ? AND quantity > 0 ORDER BY id",
                                   (wine_id,), connection=db)
                for lot in lots:
                    count = min(remaining, lot["quantity"])
                    cellar.remove_bottles(lot["id"], count, connection=db, action="Workbook removed")
                    remaining -= count
                    if remaining == 0:
                        break

