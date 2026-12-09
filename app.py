"""Run with python -m streamlit run app.py --server.address 127.0.0.1."""
import json
import sqlite3
from datetime import date
from hashlib import sha256
from urllib.parse import urlsplit

import streamlit as st
from packaging.version import Version

import cellar as store
from duplicates import bulk_groups, duplicate_pairs
import wine_exports
import workbook_review

st.set_page_config(page_title="Wine Cellar", page_icon="🍷", layout="wide")
store.initialize()

TABLE_SELECTION = "single-cell" if Version(st.__version__) >= Version("1.50") else "single-row"




def label(wine):
    return " · ".join(wine[field] for field in ("producer", "name", "vintage") if wine[field])


def done(message):
    st.session_state["notice"] = message
    st.rerun()


def wine_picker(wines, title, key):
    if not wines:
        st.caption("No wines available.")
        return None
    return st.selectbox(title, wines, format_func=label, key=key, index=None)


def price(value):
    return None if value is None else round(value / 100, 2)


def table(wines, selection_key):
    result = []
    for wine in wines:
        favorite = shortlist.get(wine["id"], {})
        result.append({
            "Wine": label(wine),
            "In Cellar": wine["quantity"] > 0,
            "Bottles": wine["quantity"],
            "Drank": bool(wine["drank"]),
            "Vivino / 5": wine["vivino_score"],
            "Personal / 5": wine["personal_score"],
            "Drink from": wine["drink_from"],
            "Drink to": wine["drink_to"],
            "Drink status": drinking_status(wine),
            "Asking (€)": price(favorite.get("asking_cents")),
            "Avg. paid (€)": price(wine["paid_cents"]),
            "Producer": wine["producer"],
            "Vintage": wine["vintage"],
            "Style": wine["style"],
            "Region": wine["region"],
            "Grapes": wine["grapes"],
            "Taste": wine["tags"],
            "PDF rating": wine["pdf_rating"],
            "Vivino": wine["vivino_url"],
            "Checked": wine["vivino_checked"],
            "Tastings": wine["tastings"],
            "Favorite notes": wine["favorite_notes"],
            "Notes and sources": favorite.get("reason", ""),
        })
    if not result:
        st.info("No wines match this view.")
        return None
    options = {
        "hide_index": True,
        "column_config": {"Vivino": st.column_config.LinkColumn("Vivino", display_text="Open"),
                          "Drink from": st.column_config.NumberColumn(format="%d"),
                          "Drink to": st.column_config.NumberColumn(format="%d"),
                          **decimal_columns("Vivino / 5", "Personal / 5", "Asking (€)", "Avg. paid (€)")},
    }
    event = st.dataframe(result, **options, key=selection_key, on_select="rerun",
                         selection_mode=TABLE_SELECTION, column_order=[
                             "Wine", "Bottles", "Style", "Region", "Vivino / 5", "Drink from",
                             "Drink to", "Drank",
                             "Avg. paid (€)" if selection_key.startswith("cellar-") else "Asking (€)",
                         ])
    cells = getattr(event.selection, "cells", [])
    if cells:
        return wines[cells[0][0]]
    return wines[event.selection.rows[0]] if event.selection.rows else None


def decimal_columns(*columns):
    return {name: st.column_config.NumberColumn(format="%.1f") for name in columns}


def wine_details(wine, *, editable=False):
    st.subheader(label(wine))
    style = " · ".join(filter(None, (wine["style"], wine["region"], wine["grapes"])))
    st.caption(style)
    bottles, vivino, amount = st.columns(3)
    bottles.metric("In Cellar", wine["quantity"])
    score = wine["vivino_score"]
    vivino.metric("Vivino / 5", "—" if score is None else f"{score:.1f}")
    favorite = shortlist.get(wine["id"], {})
    cost = price(favorite.get("asking_cents") if editable else wine["paid_cents"])
    amount.metric("Asking per bottle" if editable else "Average paid per bottle",
                  "—" if cost is None else f"€{cost:.1f}")
    first, last = wine["drink_from"], wine["drink_to"]
    if first is not None or last is not None:
        st.caption(f"Drink from {first or '—'} to {last or '—'} · {drinking_status(wine)}")
    if wine["tags"]:
        st.caption(wine["tags"])
    if wine["favorite_notes"]:
        st.write(wine["favorite_notes"])
    if editable:
        with st.expander("Edit wine details", expanded=True):
            wine_form(wine)
    elif favorite.get("reason"):
        with st.expander("Notes and sources"):
            st.write(favorite["reason"])
    if not editable:
        with st.form(f"cellar-profile-{wine['id']}"):
            taste_palate, goes_well_with = profile_fields(wine)
            if st.form_submit_button("Save tasting profile"):
                with store.connect() as db:
                    store.save_profile(db, wine["id"], taste_palate, goes_well_with)
                done("Tasting profile saved.")
    tasting_rows = [note for note in notes if note["wine_id"] == wine["id"]]
    if tasting_rows:
        with st.expander("Tasting history"):
            st.dataframe(
                [{"Date": note["tasted_on"], "Score": note["score"], "Feedback": note["note"]}
                 for note in tasting_rows], hide_index=True, column_config=decimal_columns("Score"),
            )


def cellar_table(wines, scope):
    key = f"cellar-table-{scope}-" + "-".join(str(wine["id"]) for wine in wines)
    selected = table(wines, selection_key=key)
    if selected:
        wine_details(selected)


def drinking_status(wine):
    year = date.today().year
    first, last = wine["drink_from"], wine["drink_to"]
    if first is None and last is None:
        return "Window unknown"
    if first is not None and year < first:
        return "Hold"
    if last is not None and year > last:
        return "Past window"
    return "Drink now"


def filtered(wines, key, *, owned):
    def clear_filters():
        for field in ("query", "styles", "regions", "min", "max", "unknown",
                      "vivino-min", "vivino-max", "drink-from", "drink-to", "drank"):
            st.session_state.pop(f"{key}-{field}", None)

    search, toolbar = st.columns([3, 2], vertical_alignment="bottom")
    query = search.text_input("Search wines", key=f"{key}-query",
                              placeholder="Name, producer, region, or grape").strip().casefold()
    regions = sorted({wine["region"] for wine in wines if wine["region"]}, key=str.casefold)
    with toolbar.popover("Table filters", use_container_width=True):
        styles = st.multiselect("Styles", store.STYLES, key=f"{key}-styles")
        places = st.multiselect("Regions", regions, key=f"{key}-regions")
        st.caption("Average paid per bottle" if owned else "Asking price per bottle")
        first, last = st.columns(2)
        minimum = first.number_input("Min price (€)", min_value=0.0, value=None, step=1.0,
                                     format="%.2f", key=f"{key}-min")
        maximum = last.number_input("Max price (€)", min_value=0.0, value=None, step=1.0,
                                    format="%.2f", key=f"{key}-max")
        include_unknown = st.checkbox("Include wines without a price", key=f"{key}-unknown")
        score_left, score_right = st.columns(2)
        vivino_min = score_left.number_input("Min Vivino score", min_value=1.0, max_value=5.0,
                                            value=None, step=0.1, key=f"{key}-vivino-min")
        vivino_max = score_right.number_input("Max Vivino score", min_value=1.0, max_value=5.0,
                                             value=None, step=0.1, key=f"{key}-vivino-max")
        st.caption("Show wines whose drinking window overlaps these years")
        year_left, year_right = st.columns(2)
        drink_from = year_left.number_input("Drink from year", min_value=1900, max_value=2200,
                                            value=None, step=1, key=f"{key}-drink-from")
        drink_to = year_right.number_input("Drink to year", min_value=1900, max_value=2200,
                                           value=None, step=1, key=f"{key}-drink-to")
        drank_filter = "All wines" if owned else st.selectbox(
            "Drank status", ("All wines", "Drank", "Not yet"), key=f"{key}-drank",
        )
        st.button("Clear filters", key=f"{key}-clear", on_click=clear_filters)
    if minimum is not None and maximum is not None and minimum > maximum:
        st.error("Minimum price must be on or below maximum price.")
        return []
    if vivino_min is not None and vivino_max is not None and vivino_min > vivino_max:
        st.error("Minimum Vivino score must be on or below maximum Vivino score.")
        return []
    if drink_from is not None and drink_to is not None and drink_from > drink_to:
        st.error("Drink from year must be on or before Drink to year.")
        return []
    price_field = "paid_cents" if owned else "asking_cents"
    has_range = minimum is not None or maximum is not None
    result = []
    for wine in wines:
        if (styles and wine["style"] not in styles) or (places and wine["region"] not in places):
            continue
        if query not in " ".join((label(wine), wine["tags"], wine["grapes"], wine["region"],
                                  wine["favorite_notes"])).casefold():
            continue
        if drank_filter != "All wines" and bool(wine["drank"]) != (drank_filter == "Drank"):
            continue
        score = wine["vivino_score"]
        if vivino_min is not None and (score is None or score < vivino_min):
            continue
        if vivino_max is not None and (score is None or score > vivino_max):
            continue
        start, end = wine["drink_from"], wine["drink_to"]
        if (drink_from is not None or drink_to is not None) and start is None and end is None:
            continue
        if drink_from is not None and end is not None and end < drink_from:
            continue
        if drink_to is not None and start is not None and start > drink_to:
            continue
        cost = price(wine[price_field])
        if has_range:
            if cost is None and not include_unknown:
                continue
            if cost is not None and ((minimum is not None and cost < minimum)
                                     or (maximum is not None and cost > maximum)):
                continue
        result.append(wine)
    st.caption(f"{len(result)} of {len(wines)} wines")
    return result


def profile_fields(wine):
    palate = st.text_area("Taste palate", value=wine.get("taste_palate", ""), height=140)
    pairings = st.text_area("Goes well with", value=wine.get("goes_well_with", ""), height=140)
    return palate.strip(), pairings.strip()


def wine_form(wine=None):
    wine = wine or {}
    key = f"favorite-{wine.get('id', 'new')}"
    pending_key = f"{key}-duplicate-review"
    with st.form(key):
        left, middle, right = st.columns(3)
        producer = left.text_input("Producer", value=wine.get("producer", ""))
        name = middle.text_input("Wine name", value=wine.get("name", ""))
        vintage = right.text_input("Vintage", value=wine.get("vintage", ""),
                                   placeholder="e.g. 2022 or NV")
        region = left.text_input("Region", value=wine.get("region", ""))
        grapes = middle.text_input("Grapes", value=wine.get("grapes", ""))
        style_default = wine.get("style", "Other")
        style = right.selectbox("Style", store.STYLES, index=store.STYLES.index(
            style_default if style_default in store.STYLES else "Other"
        ))
        tags = st.text_input("Taste tags", value=wine.get("tags", ""),
                             placeholder="e.g. dry, high acidity, citrus")
        score = left.text_input("Vivino score (1–5)", value=str(wine.get("vivino_score") or ""))
        url = middle.text_input("Vivino link", value=wine.get("vivino_url", ""))
        checked = right.date_input("Vivino date checked", value=wine.get("vivino_checked") or None)
        current = price(wine.get("asking_cents"))
        amount = st.text_input("Asking per bottle (€)",
                               value=str(current) if current is not None else "")
        window_left, window_right = st.columns(2)
        first = window_left.text_input("Drink from", value=str(wine.get("drink_from") or ""),
                                       placeholder="Year")
        last = window_right.text_input("Drink to", value=str(wine.get("drink_to") or ""),
                                       placeholder="Year")
        reason = st.text_area("Notes and sources", value=wine.get("reason", ""))
        favorite_notes = st.text_area("Favorite notes", value=wine.get("favorite_notes", ""))
        taste_palate, goes_well_with = profile_fields(wine)
        drank = st.checkbox("Drank", value=bool(wine.get("drank")))
        if st.form_submit_button("Save wine", type="primary"):
            try:
                money = store.cents(amount)
                years = store.drinking_years(first, last)
                if url and not url.strip().startswith(("https://", "http://")):
                    raise ValueError("Start the link with https:// or http://.")
                fields = (producer, name, vintage, region.strip(), grapes.strip(), style, tags.strip(),
                          store.optional_number(score, 1, 5, "Vivino score"),
                          url.strip(), checked.isoformat() if checked else "")
                pending = {
                    "fields": fields, "amount": money, "reason": reason.strip(), "years": years,
                    "wine_id": wine.get("id"),
                    "allow_partial": bool(wine) and (not wine["producer"] or not wine["vintage"]),
                    "notes": favorite_notes.strip(), "drank": drank,
                    "taste_palate": taste_palate, "goes_well_with": goes_well_with,
                }
                store.save_favorite(**pending)
            except store.PossibleDuplicate as error:
                st.session_state[pending_key] = (pending, error.matches, error.exact)
            except (ValueError, sqlite3.IntegrityError) as error:
                st.session_state.pop(pending_key, None)
                st.error(str(error))
            else:
                st.session_state.pop(pending_key, None)
                done("Wine saved.")
    if pending_review := st.session_state.get(pending_key):
        review_favorite_input(key, pending_key, *pending_review)


def review_favorite_input(key, pending_key, pending, matches, exact):
    proposed = " · ".join(value for value in pending["fields"][:3] if value)
    if exact:
        st.warning(f"{proposed} already has a catalog record. This entry has not been saved.")
    else:
        st.warning(f"{proposed} may be a duplicate. This entry has not been saved.")
    st.dataframe(
        [{"Existing wine": label(match), "Region": match["region"], "Style": match["style"],
          "Match": match["match_reason"]} for match in matches],
        hide_index=True,
    )
    existing = None
    if pending["wine_id"] is None:
        existing = wine_picker(matches, "Existing record to use", f"{key}-reuse")
        if st.button("Use existing wine", key=f"{key}-use-existing", disabled=existing is None):
            try:
                store.use_existing_favorite(
                    pending["fields"], pending["amount"], pending["reason"], pending["years"],
                    existing["id"], notes=pending["notes"], drank=pending["drank"],
                    taste_palate=pending["taste_palate"], goes_well_with=pending["goes_well_with"],
                )
            except (ValueError, sqlite3.IntegrityError) as error:
                st.error(str(error))
            else:
                st.session_state.pop(pending_key, None)
                done("Used the existing wine in Favorites.")
    if not exact and st.button("Confirm as a different wine", key=f"{key}-confirm-distinct"):
        try:
            store.save_favorite(**pending, distinct=True)
        except (ValueError, sqlite3.IntegrityError) as error:
            st.error(str(error))
        else:
            st.session_state.pop(pending_key, None)
            done("Wine saved as a separate record.")
    if st.button("Cancel duplicate review", key=f"{key}-cancel-duplicate"):
        st.session_state.pop(pending_key, None)
        st.rerun()


def save_shortlist(wine_id, money, reason):
    store.execute("""
        INSERT INTO shortlist VALUES (?, ?, ?)
        ON CONFLICT (wine_id) DO UPDATE SET asking_cents = excluded.asking_cents,
                                            reason = excluded.reason
    """, (wine_id, money, reason.strip()))


def receive_form(wine, key):
    st.dataframe([{
        "Style": wine["style"], "Region": wine["region"], "Grapes": wine["grapes"],
        "Asking (€)": price(wine["asking_cents"]), "Avg. paid (€)": price(wine["paid_cents"]),
        "Vivino / 5": wine["vivino_score"], "PDF rating": wine["pdf_rating"],
        "Personal / 5": wine["personal_score"], "In stock": wine["quantity"],
        "Drink from": wine["drink_from"], "Drink to": wine["drink_to"],
    }], hide_index=True, column_config=decimal_columns("Asking (€)", "Avg. paid (€)",
                                                       "Vivino / 5", "Personal / 5"))
    with st.form(key):
        quantity = st.number_input("Bottles to add", min_value=1, value=1)
        asking = price(wine.get("asking_cents"))
        amount = st.text_input("Paid per bottle (€)", value=str(asking) if asking is not None else "")
        if st.form_submit_button("Add bottles"):
            try:
                store.receive(wine["id"], quantity, store.cents(amount))
            except ValueError as error:
                st.error(str(error))
            else:
                done(f"Added {quantity} bottle(s).")


def manage_stock(owned):
    wine = wine_picker(owned, "Wine to open or remove", "manage-stock")
    if not wine:
        return
    lots = store.rows(
        "SELECT * FROM lot WHERE wine_id = ? AND quantity > 0 ORDER BY id", (wine["id"],)
    )
    lots_by_id = {lot["id"]: lot for lot in lots}

    def lot_label(lot_id):
        lot = lots_by_id[lot_id]
        paid = price(lot["paid_cents"])
        cost = f"€{paid:.2f} each" if paid is not None else "Price unknown"
        return f"Purchase {lot_id} · {lot['quantity']} available · {cost}"

    lot_id = st.selectbox("Purchase", list(lots_by_id), format_func=lot_label)
    action = st.radio("Action", ["Open a bottle", "Remove bottles"], horizontal=True)
    with st.form(f"stock-{lot_id}-{action}"):
        if action == "Open a bottle":
            score = st.text_input("Your score (1–5, optional)")
            note = st.text_area("Tasting notes")
            quantity = 1
        else:
            quantity = st.number_input("Bottles to remove", min_value=1,
                                       max_value=lots_by_id[lot_id]["quantity"])
        if st.form_submit_button(action):
            try:
                tasting = None
                if action == "Open a bottle" and (score.strip() or note.strip()):
                    tasting = (store.optional_number(score, 1, 5, "Personal score"), note.strip())
                store.remove_bottles(lot_id, quantity, tasting, opened=action == "Open a bottle")
            except ValueError as error:
                st.error(str(error))
            else:
                done("Cellar updated.")


def favorite_duplicates(favorites):
    with st.expander("Review possible duplicates"):
        pairs = duplicate_pairs(favorites)
        if not pairs:
            st.caption("No likely duplicate Favorites found.")
            return
        groups = dict(bulk_groups(favorites, pairs))
        catalog = {wine["id"]: wine for wine in favorites}
        if groups:
            st.subheader("Bulk merge")
            st.caption("The app keeps the best-documented wine in each group and combines their bottles, "
                       "tastings, and notes. Groups with conflicting matches are excluded.")
            key = "bulk-merge-" + sha256(json.dumps(groups, sort_keys=True).encode()).hexdigest()[:12]
            select, clear = st.columns(2)
            select.button("Select all suggested groups", on_click=st.session_state.update, args=({key: list(groups)},))
            clear.button("Clear group selection", on_click=st.session_state.update, args=({key: []},))
            selected = st.multiselect(
                "Duplicate groups to merge", list(groups), key=key,
                format_func=lambda wine_id: f"Keep #{wine_id} · {label(catalog[wine_id])} "
                                            f"({len(groups[wine_id]) + 1} records)",
            )
            if st.button("Merge selected groups", type="primary", disabled=not selected):
                try:
                    store.merge_favorite_groups([(wine_id, groups[wine_id]) for wine_id in selected])
                except (ValueError, sqlite3.IntegrityError) as error:
                    st.error(str(error))
                else:
                    count = sum(len(groups[wine_id]) for wine_id in selected)
                    done(f"Merged {count} duplicate records across {len(selected)} groups.")
            st.divider()
        else:
            st.caption("No clear groups available for bulk merge.")
        st.caption("Compare the style, region and vintage before merging. Stock and tasting history move to the record you keep.")
        st.dataframe([
            {"Wine": label(first), "Possible duplicate": label(second), "Match": reason}
            for first, second, reason in pairs
        ], hide_index=True)
        choice = st.selectbox("Pair to review", range(len(pairs)), index=None,
                              format_func=lambda i: f"{label(pairs[i][0])} / {label(pairs[i][1])}")
        if choice is None:
            return
        first, second, _ = pairs[choice]
        st.dataframe([
            {"Record #": wine["id"], "Wine": label(wine), "Style": wine["style"], "Region": wine["region"],
             "Grapes": wine["grapes"], "Bottles": wine["quantity"], "Asking (€)": price(wine["asking_cents"]),
             "Vivino / 5": wine["vivino_score"], "PDF rating": wine["pdf_rating"],
             "Drink from": wine["drink_from"], "Drink to": wine["drink_to"]}
            for wine in (first, second)
        ], hide_index=True)
        by_id = {wine["id"]: wine for wine in (first, second)}
        with st.form(f"merge-{first['id']}-{second['id']}"):
            keep = st.radio("Record to keep", list(by_id), index=None,
                            format_func=lambda wine_id: f"#{wine_id} · {label(by_id[wine_id])}")
            confirmed = st.checkbox("Merge this pair and keep the selected record’s values where they differ")
            if st.form_submit_button("Merge pair"):
                if keep is None or not confirmed:
                    st.error("Choose the record to keep and confirm the merge.")
                else:
                    other = next(wine_id for wine_id in by_id if wine_id != keep)
                    try:
                        store.merge_favorites(keep, other)
                    except (ValueError, sqlite3.IntegrityError) as error:
                        st.error(str(error))
                    else:
                        done("Favorites merged. Their bottles and tasting history are on the retained wine.")


def movement_history(stocked):
    st.caption("Movements are recorded from this version onward. Opening balances represent stock present at upgrade.")
    wine = wine_picker(stocked, "Filter by wine", "movement-wine")
    actions = st.multiselect("Movement types", ("Added", "Opened", "Removed", "Opening balance",
                                                "Workbook added", "Workbook removed"))
    entries = [entry for entry in store.movements()
               if (wine is None or entry["wine_id"] == wine["id"])
               and (not actions or entry["action"] in actions)]
    if entries:
        st.dataframe([
            {"Time (UTC)": entry["occurred_utc"], "Wine": label(entry), "Movement": entry["action"],
             "Bottles +/-": entry["change"], "Purchase": entry["lot_id"],
             "Paid per bottle (€)": price(entry["paid_cents"])}
            for entry in entries
        ], hide_index=True)
    else:
        st.info("No matching stock movements.")


def export_controls(current, full_list, *, cellar):
    section = "cellar" if cellar else "favorites"
    with st.popover("Export"):
        scope = st.radio("Rows to export", ["Current filters", "Full list"], key=f"export-scope-{section}")
        source = current if scope == "Current filters" else full_list
        st.caption(f"{len(source)} wines")
        if not source:
            st.info("Choose Full list or adjust the table filters to export wines.")
            return
        fingerprint = sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()
        for label, extension, mime, generate in (
            ("PDF", "pdf", "application/pdf", wine_exports.pdf_report),
            ("Excel", "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
             wine_exports.excel_report),
        ):
            key = f"export-{section}-{extension}"
            if st.button(f"Prepare {label}", key=f"{key}-prepare"):
                st.session_state.pop(key, None)
                try:
                    st.session_state[key] = (fingerprint, generate(source, cellar=cellar))
                except ImportError:
                    st.error("In PowerShell in the app folder, run "
                             r"`& '.\Start Wine Cellar.cmd' --install-exports`, then restart.")
            prepared = st.session_state.get(key)
            if prepared and prepared[0] == fingerprint:
                st.download_button(
                    f"Download {label}", prepared[1],
                    file_name=f"{section}-{date.today().isoformat()}.{extension}",
                    mime=mime, key=f"{key}-download",
                )


wines = store.inventory()
owned = [wine for wine in wines if wine["quantity"] > 0]
stocked = [wine for wine in wines if wine["ever_stocked"]]
shortlist = {row["wine_id"]: row for row in store.rows("SELECT * FROM shortlist")}
wanted = [{**wine, **shortlist[wine["id"]]} for wine in wines if wine["id"] in shortlist]
notes = store.rows("""
    SELECT t.*, w.producer, w.name, w.vintage
    FROM tasting AS t JOIN wine AS w ON w.id = t.wine_id
    ORDER BY t.tasted_on DESC, t.id DESC
""")
capacity = int(store.setting("capacity", "60"))

with st.sidebar.expander("Cellar settings"):
    with st.form("cellar-capacity"):
        new_capacity = st.number_input("Cooler capacity", min_value=1, value=capacity)
        if st.form_submit_button("Save capacity"):
            store.set_setting("capacity", new_capacity)
            done("Cooler capacity saved.")


st.title("Wine Cellar")
page = st.radio("View", ["Cellar", "Favorites"],
                horizontal=True, label_visibility="collapsed")
notice = st.session_state.pop("notice", None)
if notice:
    st.success(notice)

if page == "Cellar":
    total = sum(wine["quantity"] for wine in owned)
    first, second = st.columns(2)
    first.metric("Bottles in cooler", f"{total} / {capacity}")
    second.metric("Wines in stock", len(owned))
    if total > capacity:
        st.warning(f"{total - capacity} bottles above your cooler capacity.")
    st.progress(min(total / capacity, 1.0), text=f"{max(0, capacity - total)} spaces available")
    show_depleted = st.checkbox("Include wines with zero bottles")
    stock_list = stocked if show_depleted else owned
    visible = filtered(stock_list, "cellar", owned=True)
    cellar_table(visible, "all")
    export_controls(visible, stock_list, cellar=True)
    with st.expander("Add bottles from Favorites"):
        selected = wine_picker(wanted, "Favorite to stock", "receive-favorite")
        if selected:
            receive_form(selected, f"receive-favorite-{selected['id']}")
    with st.expander("Open a bottle or adjust stock"):
        manage_stock(owned)
    with st.expander("Movement history"):
        movement_history(stocked)
    workbook_review.render(cellar_page=True, expanded=not owned)

elif page == "Favorites":
    visible = filtered(wanted, "shortlist", owned=False)
    st.caption("Click a wine row to view and edit its details.")
    selection_key = "favorite-table-" + "-".join(str(wine["id"]) for wine in visible)
    selected = table(visible, selection_key=selection_key)
    if selected:
        wine_details(selected, editable=True)
    export_controls(visible, wanted, cellar=False)
    if selected:
        if st.button("Remove from Favorites", key=f"favorite-remove-{selected['id']}"):
            store.execute("DELETE FROM shortlist WHERE wine_id = ?", (selected["id"],))
            done("Removed from Favorites.")
    favorite_duplicates(wanted)
    with st.expander("Add to Favorites"):
        mode = st.radio("Wine entry", ["New wine", "Existing wine"], horizontal=True, key="short-mode")
        if mode == "New wine":
            wine_form()
        else:
            available = [wine for wine in wines if wine["id"] not in shortlist]
            selected = wine_picker(available, "Wine", "shortlist-existing")
            if selected:
                with st.form("shortlist-existing-form"):
                    asking = st.text_input("Asking per bottle (€)")
                    reason = st.text_area("Notes and sources")
                    if st.form_submit_button("Add to Favorites"):
                        try:
                            save_shortlist(selected["id"], store.cents(asking), reason)
                        except ValueError as error:
                            st.error(str(error))
                        else:
                            done("Added to Favorites.")
    workbook_review.render(cellar_page=False)
