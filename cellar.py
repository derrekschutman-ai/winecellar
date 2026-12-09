"""SQLite storage and validation for the local wine cellar."""
import math
import re
import sqlite3
from contextlib import contextmanager, nullcontext
from pathlib import Path

DB = Path(__file__).with_name("cellar.sqlite3")

SCHEMA = """
CREATE TABLE IF NOT EXISTS wine (
    id INTEGER PRIMARY KEY,
    producer TEXT NOT NULL COLLATE NOCASE,
    name TEXT NOT NULL COLLATE NOCASE,
    vintage TEXT NOT NULL,
    region TEXT NOT NULL DEFAULT '',
    grapes TEXT NOT NULL DEFAULT '',
    style TEXT NOT NULL DEFAULT 'Other',
    tags TEXT NOT NULL DEFAULT '',
    vivino_score REAL CHECK (vivino_score BETWEEN 1 AND 5),
    vivino_url TEXT NOT NULL DEFAULT '',
    vivino_checked TEXT NOT NULL DEFAULT '',
    UNIQUE (producer, name, vintage)
);
CREATE TABLE IF NOT EXISTS lot (
    id INTEGER PRIMARY KEY,
    wine_id INTEGER NOT NULL REFERENCES wine(id),
    quantity INTEGER NOT NULL CHECK (quantity >= 0),
    paid_cents INTEGER CHECK (paid_cents >= 0)
);
CREATE INDEX IF NOT EXISTS lot_wine ON lot(wine_id);
CREATE TABLE IF NOT EXISTS stock_movement (
    id INTEGER PRIMARY KEY,
    lot_id INTEGER NOT NULL REFERENCES lot(id),
    occurred_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    action TEXT NOT NULL,
    change INTEGER NOT NULL CHECK (change != 0)
);
CREATE INDEX IF NOT EXISTS movement_lot ON stock_movement(lot_id);
CREATE TABLE IF NOT EXISTS shortlist (
    wine_id INTEGER PRIMARY KEY REFERENCES wine(id),
    asking_cents INTEGER CHECK (asking_cents >= 0),
    reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS favorite_detail (
    wine_id INTEGER PRIMARY KEY REFERENCES wine(id),
    notes TEXT NOT NULL DEFAULT '',
    drank INTEGER CHECK (drank IN (0, 1))
);
CREATE TABLE IF NOT EXISTS wine_profile (
    wine_id INTEGER PRIMARY KEY REFERENCES wine(id),
    taste_palate TEXT NOT NULL DEFAULT '',
    goes_well_with TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS tasting (
    id INTEGER PRIMARY KEY,
    wine_id INTEGER NOT NULL REFERENCES wine(id),
    tasted_on TEXT NOT NULL DEFAULT CURRENT_DATE,
    score REAL CHECK (score BETWEEN 1 AND 5),
    note TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS setting (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS research_source (
    wine_id INTEGER NOT NULL REFERENCES wine(id),
    field TEXT NOT NULL,
    value TEXT NOT NULL,
    url TEXT NOT NULL,
    checked TEXT NOT NULL,
    PRIMARY KEY (wine_id, field)
);
CREATE TABLE IF NOT EXISTS pdf_rating (
    wine_id INTEGER PRIMARY KEY REFERENCES wine(id),
    rating TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS drinking_window (
    wine_id INTEGER PRIMARY KEY REFERENCES wine(id),
    drink_from INTEGER CHECK (drink_from BETWEEN 1900 AND 2200),
    drink_to INTEGER CHECK (drink_to BETWEEN 1900 AND 2200),
    CHECK (drink_from IS NULL OR drink_to IS NULL OR drink_from <= drink_to)
);
"""

STYLES = ("Red", "White", "Rosé", "Sparkling", "Dessert", "Fortified", "Other")


@contextmanager
def connect():
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize():
    with connect() as db:
        db.executescript(SCHEMA)
        db.execute("""
            INSERT INTO stock_movement (lot_id, action, change)
            SELECT l.id, 'Opening balance', l.quantity
            FROM lot AS l WHERE l.quantity > 0 AND NOT EXISTS (
                SELECT 1 FROM stock_movement AS m WHERE m.lot_id = l.id
            )
        """)
        for row in db.execute("""
            SELECT w.id, p.rating FROM wine AS w JOIN pdf_rating AS p ON p.wine_id = w.id
            WHERE w.vivino_score IS NULL AND p.rating LIKE 'Vivino%'
        """).fetchall():
            fill_vivino_from_pdf(db, row["id"], row["rating"])


def vivino_from_pdf(rating):
    match = re.fullmatch(r"Vivino(?:\s+(?:rating|score))?\s*[:=]?\s*(\d(?:[.,]\d+)?)\s*(?:/\s*5)?",
                         (rating or "").strip(), re.I)
    if match:
        score = float(match.group(1).replace(",", "."))
        if 1 <= score <= 5:
            return score
    return None


def fill_vivino_from_pdf(db, wine_id, pdf_rating):
    score = vivino_from_pdf(pdf_rating)
    if score is not None:
        db.execute("UPDATE wine SET vivino_score = ? WHERE id = ? AND vivino_score IS NULL", (score, wine_id))


def rows(sql, params=(), connection=None):
    with (connect() if connection is None else nullcontext(connection)) as db:
        return [dict(row) for row in db.execute(sql, params)]


def execute(sql, params=()):
    with connect() as db:
        db.execute(sql, params)


def save_wine(fields, wine_id=None, connection=None, allow_partial=False):
    producer, name, vintage, *details = fields
    producer, name = " ".join(producer.split()), " ".join(name.split())
    vintage = vintage.strip().upper()
    if not name:
        raise ValueError("Wine name is required.")
    if not producer and not allow_partial:
        raise ValueError("Producer and wine name are required.")
    if not vintage and not allow_partial:
        vintage = "NV"
    if vintage and vintage != "NV" and (len(vintage) != 4 or not vintage.isascii() or not vintage.isdigit()):
        raise ValueError("Use a four-digit vintage or NV.")
    fields = (producer, name, vintage, *details)
    with (connect() if connection is None else nullcontext(connection)) as db:
        if wine_id is None:
            db.execute("""
                INSERT INTO wine (producer, name, vintage, region, grapes, style, tags,
                                  vivino_score, vivino_url, vivino_checked)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (producer, name, vintage) DO NOTHING
            """, fields)
            return db.execute("""
                SELECT id FROM wine WHERE producer = ? AND name = ? AND vintage = ?
            """, fields[:3]).fetchone()["id"]
        db.execute("""
            UPDATE wine SET producer = ?, name = ?, vintage = ?, region = ?, grapes = ?,
                style = ?, tags = ?, vivino_score = ?, vivino_url = ?, vivino_checked = ?
            WHERE id = ?
        """, (*fields, wine_id))
        return wine_id


def receive(wine_id, quantity, paid_cents, remove_from_shortlist=False, *, connection=None, action="Added"):
    if quantity < 1:
        raise ValueError("Enter at least one bottle.")
    with (connect() if connection is None else nullcontext(connection)) as db:
        lot = db.execute("INSERT INTO lot (wine_id, quantity, paid_cents) VALUES (?, ?, ?)",
                         (wine_id, quantity, paid_cents))
        db.execute("INSERT INTO stock_movement (lot_id, action, change) VALUES (?, ?, ?)",
                   (lot.lastrowid, action, quantity))
        if remove_from_shortlist:
            db.execute("DELETE FROM shortlist WHERE wine_id = ?", (wine_id,))


def remove_bottles(lot_id, quantity, tasting=None, *, opened=False, connection=None, action=None):
    opened = opened or tasting is not None
    if quantity < 1 or (opened and quantity != 1):
        raise ValueError("Enter a positive quantity. Open one bottle per tasting.")
    with (connect() if connection is None else nullcontext(connection)) as db:
        updated = db.execute("""
            UPDATE lot SET quantity = quantity - ?
            WHERE id = ? AND quantity >= ?
        """, (quantity, lot_id, quantity))
        if updated.rowcount != 1:
            raise ValueError("That purchase has fewer bottles available.")
        db.execute("INSERT INTO stock_movement (lot_id, action, change) VALUES (?, ?, ?)",
                   (lot_id, action or ("Opened" if opened else "Removed"), -quantity))
        if opened:
            wine_id = db.execute("SELECT wine_id FROM lot WHERE id = ?", (lot_id,)).fetchone()["wine_id"]
            save_favorite_details(db, wine_id, drank=True)
        if tasting is not None:
            score, note = tasting
            db.execute("""
                INSERT INTO tasting (wine_id, score, note)
                SELECT wine_id, ?, ? FROM lot WHERE id = ?
            """, (score, note, lot_id))


def inventory(connection=None):
    return rows("""
        SELECT w.*, COALESCE(l.quantity, 0) AS quantity, l.paid_cents,
               l.wine_id IS NOT NULL AS ever_stocked,
               COALESCE(p.rating, '') AS pdf_rating,
               COALESCE(f.notes, '') AS favorite_notes,
               COALESCE(profile.taste_palate, '') AS taste_palate,
               COALESCE(profile.goes_well_with, '') AS goes_well_with,
               COALESCE(f.drank, t.tastings > 0 OR EXISTS (
                   SELECT 1 FROM lot AS wine_lot JOIN stock_movement AS m ON m.lot_id = wine_lot.id
                   WHERE wine_lot.wine_id = w.id AND m.action = 'Opened'
               ), 0) AS drank,
               d.drink_from, d.drink_to,
               t.personal_score, COALESCE(t.tastings, 0) AS tastings
        FROM wine AS w
        LEFT JOIN pdf_rating AS p ON p.wine_id = w.id
        LEFT JOIN favorite_detail AS f ON f.wine_id = w.id
        LEFT JOIN wine_profile AS profile ON profile.wine_id = w.id
        LEFT JOIN drinking_window AS d ON d.wine_id = w.id
        LEFT JOIN (
            SELECT wine_id, SUM(quantity) AS quantity,
                   1.0 * SUM(quantity * paid_cents) /
                       NULLIF(SUM(CASE WHEN paid_cents IS NOT NULL THEN quantity END), 0)
                       AS paid_cents
            FROM lot GROUP BY wine_id
        ) AS l ON l.wine_id = w.id
        LEFT JOIN (
            SELECT wine_id, AVG(score) AS personal_score, COUNT(*) AS tastings
            FROM tasting GROUP BY wine_id
        ) AS t ON t.wine_id = w.id
        ORDER BY w.producer, w.name, w.vintage
    """, connection=connection)


def movements():
    return rows("""
        SELECT m.*, l.paid_cents, w.id AS wine_id, w.producer, w.name, w.vintage
        FROM stock_movement AS m
        JOIN lot AS l ON l.id = m.lot_id JOIN wine AS w ON w.id = l.wine_id
        ORDER BY m.id DESC
    """)


def setting(name, default=""):
    result = rows("SELECT value FROM setting WHERE name = ?", (name,))
    return result[0]["value"] if result else default


def set_setting(name, value):
    execute("""
        INSERT INTO setting VALUES (?, ?)
        ON CONFLICT (name) DO UPDATE SET value = excluded.value
    """, (name, str(value)))


def optional_number(value, minimum, maximum, label):
    if not value.strip():
        return None
    try:
        number = float(value.strip().replace(",", "."))
    except ValueError:
        raise ValueError(f"{label} must be a number.") from None
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}.")
    return number


def cents(value):
    from decimal import Decimal, InvalidOperation
    if not value.strip():
        return None
    try:
        amount = Decimal(value.strip().replace(",", "."))
        if amount.is_finite() and 0 <= amount <= 1_000_000 and amount * 100 == (amount * 100).to_integral_value():
            return int(amount * 100)
    except InvalidOperation:
        pass
    raise ValueError("Enter a nonnegative EUR price with up to two decimal places.")


def drinking_years(first, last):
    years = []
    for value in (first, last):
        value = str(value or "").strip()
        if not value:
            years.append(None)
        elif len(value) == 4 and value.isascii() and value.isdigit() and 1900 <= int(value) <= 2200:
            years.append(int(value))
        else:
            raise ValueError("Enter a four-digit drinking year from 1900 to 2200, or leave it blank.")
    if all(years) and years[0] > years[1]:
        raise ValueError("Drink from must be on or before Drink to.")
    return tuple(years)


def save_window(db, wine_id, years, fill_blanks=False):
    first, last = years
    if fill_blanks:
        existing = db.execute("SELECT drink_from, drink_to FROM drinking_window WHERE wine_id = ?",
                              (wine_id,)).fetchone()
        if existing:
            first = existing["drink_from"] or first
            last = existing["drink_to"] or last
            if first and last and first > last:
                return
    if first is None and last is None:
        db.execute("DELETE FROM drinking_window WHERE wine_id = ?", (wine_id,))
        return
    db.execute("""
        INSERT INTO drinking_window VALUES (?, ?, ?)
        ON CONFLICT (wine_id) DO UPDATE SET drink_from = excluded.drink_from,
            drink_to = excluded.drink_to
    """, (wine_id, first, last))


def save_favorite_details(db, wine_id, notes=None, drank=None):
    if notes is None and drank is None:
        return
    db.execute("""
        INSERT INTO favorite_detail (wine_id, notes, drank) VALUES (?, COALESCE(?, ''), ?)
        ON CONFLICT (wine_id) DO UPDATE SET notes = COALESCE(?, favorite_detail.notes),
            drank = COALESCE(excluded.drank, favorite_detail.drank)
    """, (wine_id, notes, drank, notes))


class PossibleDuplicate(ValueError):
    def __init__(self, matches, exact):
        message = ("This wine is already in your catalog. Choose the existing record."
                   if exact else "A similar wine is already in your catalog. Review the match before saving.")
        super().__init__(message)
        self.matches = matches
        self.exact = exact


def input_matches(db, fields, exclude_id=None):
    from duplicates import MatchIndex, identity_key

    candidate = dict(zip(("producer", "name", "vintage", "region", "grapes", "style"), fields))
    catalog = [dict(row) for row in db.execute(
        "SELECT id, producer, name, vintage, region, grapes, style FROM wine ORDER BY id"
    ) if row["id"] != exclude_id]
    matches = [{**catalog[index], "match_reason": reason,
                "exact": identity_key(candidate) == identity_key(catalog[index])}
               for index, reason in MatchIndex(catalog).matches(candidate)]
    return matches


def validate_new_wine(db, fields, *, distinct=False, exclude_id=None):
    matches = input_matches(db, fields, exclude_id=exclude_id)
    exact = any(match["exact"] for match in matches)
    if exact or (matches and not distinct):
        raise PossibleDuplicate(matches, exact)


def save_profile(db, wine_id, taste_palate=None, goes_well_with=None):
    if taste_palate is None and goes_well_with is None:
        return
    db.execute("""
        INSERT INTO wine_profile VALUES (?, COALESCE(?, ''), COALESCE(?, ''))
        ON CONFLICT (wine_id) DO UPDATE SET taste_palate = COALESCE(?, wine_profile.taste_palate),
            goes_well_with = COALESCE(?, wine_profile.goes_well_with)
    """, (wine_id, taste_palate, goes_well_with, taste_palate, goes_well_with))


def save_favorite(fields, amount, reason, years, wine_id=None, allow_partial=False, *,
                  notes=None, drank=None, distinct=False, taste_palate=None, goes_well_with=None):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        # Match the normalized vintage that save_wine will actually store.
        identity = (*fields[:2], fields[2].strip().upper() or ("" if allow_partial else "NV"), *fields[3:])
        if wine_id is None:
            validate_new_wine(db, identity, distinct=distinct)
        else:
            current = db.execute("SELECT producer, name, vintage FROM wine WHERE id = ?", (wine_id,)).fetchone()
            if not current:
                raise ValueError("This wine is no longer in the catalog.")
            if tuple(current) != identity[:3]:
                validate_new_wine(db, identity, distinct=distinct, exclude_id=wine_id)
        changes = db.total_changes
        saved_id = save_wine(fields, wine_id, connection=db, allow_partial=allow_partial)
        if wine_id is None and db.total_changes == changes:
            raise ValueError("This wine already exists. Select it in Favorites or use Existing wine.")
        wine_id = saved_id
        save_window(db, wine_id, years)
        save_favorite_details(db, wine_id, notes, drank)
        save_profile(db, wine_id, taste_palate, goes_well_with)
        db.execute("""
            INSERT INTO shortlist VALUES (?, ?, ?)
            ON CONFLICT (wine_id) DO UPDATE SET asking_cents = excluded.asking_cents,
                reason = excluded.reason
        """, (wine_id, amount, reason))


def fill_catalog(db, wine_id, fields, amount, reason, pdf_rating, years):
    db.execute("""
                UPDATE wine SET
                    region = COALESCE(NULLIF(region, ''), ?),
                    grapes = COALESCE(NULLIF(grapes, ''), ?),
                    style = CASE WHEN style = 'Other' THEN ? ELSE style END,
                    tags = COALESCE(NULLIF(tags, ''), ?),
                    vivino_url = CASE WHEN vivino_score IS NULL
                        THEN COALESCE(NULLIF(?, ''), vivino_url) ELSE vivino_url END,
                    vivino_checked = CASE WHEN vivino_score IS NULL
                        THEN COALESCE(NULLIF(?, ''), vivino_checked) ELSE vivino_checked END,
                    vivino_score = COALESCE(vivino_score, ?)
                WHERE id = ?
    """, (*fields[3:7], fields[8], fields[9], fields[7], wine_id))
    db.execute("""
                INSERT INTO shortlist VALUES (?, ?, ?)
                ON CONFLICT (wine_id) DO UPDATE SET
                    asking_cents = COALESCE(shortlist.asking_cents, excluded.asking_cents),
                    reason = CASE WHEN shortlist.reason = '' THEN excluded.reason
                        WHEN excluded.reason = '' OR instr(shortlist.reason, excluded.reason) > 0
                            THEN shortlist.reason
                        ELSE shortlist.reason || char(10) || char(10) || excluded.reason END
    """, (wine_id, amount, reason))
    save_window(db, wine_id, years, fill_blanks=True)
    if pdf_rating.strip():
        db.execute("""
            INSERT INTO pdf_rating VALUES (?, ?)
            ON CONFLICT (wine_id) DO NOTHING
        """, (wine_id, pdf_rating.strip()))
        rating = db.execute("SELECT rating FROM pdf_rating WHERE wine_id = ?", (wine_id,)).fetchone()["rating"]
        fill_vivino_from_pdf(db, wine_id, rating)


def use_existing_favorite(fields, amount, reason, years, wine_id, *, notes=None, drank=None,
                          taste_palate=None, goes_well_with=None):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if wine_id not in {match["id"] for match in input_matches(db, fields)}:
            raise ValueError("The chosen wine is no longer a match. Review the entry again.")
        fill_catalog(db, wine_id, fields, amount, reason, "", years)
        old = db.execute("SELECT notes FROM favorite_detail WHERE wine_id = ?", (wine_id,)).fetchone()
        save_favorite_details(db, wine_id, notes if notes and (not old or not old["notes"]) else None,
                              True if drank else None)
        profile = db.execute("SELECT * FROM wine_profile WHERE wine_id = ?", (wine_id,)).fetchone()
        save_profile(db, wine_id, taste_palate if not profile or not profile["taste_palate"] else None,
                     goes_well_with if not profile or not profile["goes_well_with"] else None)


def merge_favorites(keep_id, duplicate_id, *, connection=None):
    """Keep the selected identity while consolidating both records' history."""
    from duplicates import match_reason
    with (connect() if connection is None else nullcontext(connection)) as db:
        if connection is None:
            db.execute("BEGIN IMMEDIATE")
        query = """
            SELECT w.*, s.asking_cents, s.reason, d.drink_from, d.drink_to,
                   COALESCE(p.rating, '') AS pdf_rating, f.notes AS favorite_notes, f.drank
            FROM wine AS w JOIN shortlist AS s ON s.wine_id = w.id
            LEFT JOIN drinking_window AS d ON d.wine_id = w.id
            LEFT JOIN favorite_detail AS f ON f.wine_id = w.id
            LEFT JOIN pdf_rating AS p ON p.wine_id = w.id WHERE w.id = ?
        """
        keep = db.execute(query, (keep_id,)).fetchone()
        other = db.execute(query, (duplicate_id,)).fetchone()
        if keep_id == duplicate_id or not keep or not other or not match_reason(dict(keep), dict(other)):
            raise ValueError("These wines are no longer a matching pair. Review the suggestions again.")
        fields = tuple(other[field] for field in (
            "producer", "name", "vintage", "region", "grapes", "style", "tags",
            "vivino_score", "vivino_url", "vivino_checked",
        ))
        fill_catalog(db, keep_id, fields, other["asking_cents"], other["reason"],
                     other["pdf_rating"], (other["drink_from"], other["drink_to"]))
        notes = "\n\n".join(dict.fromkeys(filter(None, (keep["favorite_notes"], other["favorite_notes"]))))
        drank = True if keep["drank"] or other["drank"] else None
        save_favorite_details(db, keep_id, notes or None, drank)
        profiles = {row["wine_id"]: row for row in db.execute(
            "SELECT * FROM wine_profile WHERE wine_id IN (?, ?)", (keep_id, duplicate_id)
        )}
        merged_profile = ["\n\n".join(dict.fromkeys(
            profiles[wine_id][field] for wine_id in (keep_id, duplicate_id)
            if wine_id in profiles and profiles[wine_id][field]
        )) for field in ("taste_palate", "goes_well_with")]
        save_profile(db, keep_id, *merged_profile)
        db.execute("UPDATE lot SET wine_id = ? WHERE wine_id = ?", (keep_id, duplicate_id))
        db.execute("UPDATE tasting SET wine_id = ? WHERE wine_id = ?", (keep_id, duplicate_id))
        db.execute("""
            INSERT OR IGNORE INTO research_source
            SELECT ?, field, value, url, checked FROM research_source WHERE wine_id = ?
        """, (keep_id, duplicate_id))
        for table in ("research_source", "favorite_detail", "wine_profile", "shortlist", "pdf_rating", "drinking_window"):
            db.execute(f"DELETE FROM {table} WHERE wine_id = ?", (duplicate_id,))
        db.execute("DELETE FROM wine WHERE id = ?", (duplicate_id,))


def merge_favorite_groups(groups):
    """Revalidate the selected recommendations and merge them atomically."""
    from duplicates import bulk_groups

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        favorite_by_id = {row["wine_id"]: row for row in rows("SELECT * FROM shortlist", connection=db)}
        favorites = [{**wine, **favorite_by_id[wine["id"]]} for wine in inventory(db)
                     if wine["id"] in favorite_by_id]
        current = set(bulk_groups(favorites))
        if len(set(groups)) != len(groups) or any(group not in current for group in groups):
            raise ValueError("The suggested groups changed. Refresh the selection before merging.")
        for keep, others in groups:
            for duplicate in others:
                merge_favorites(keep, duplicate, connection=db)
