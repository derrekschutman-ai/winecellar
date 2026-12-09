"""Streamlit workflow for comparing and applying Excel imports."""
import sqlite3
from hashlib import sha256

import streamlit as st

import cellar
import workbook_import as importer
from wine_exports import excel_report

ADD_NEW = "Add as new wine"
ADD_DISTINCT = "Confirm as a different wine"
NEW_TARGETS = (ADD_NEW, ADD_DISTINCT)
YEAR_COLUMNS = ("Drink from", "Drink to")


def wine_label(wine):
    if not wine:
        return ""
    return " · ".join(str(wine.get(field) or "") for field in ("producer", "name", "vintage")
                      if wine.get(field))


def label_for(field):
    return importer.FIELDS.get(field, (field,))[0]


def display(field, value):
    if field in importer.PRICES and value is not None:
        return f"€{value / 100:.1f}"
    if field in ("vivino_score", "personal_score") and value is not None:
        return f"{value:.1f}"
    if field == "drank" and value is not None:
        return "Yes" if value else "No"
    return "" if value is None else str(value)


def changes_table(incoming, stored, replace, include_counts):
    changes = importer.planned_values(incoming, stored, replace, include_counts)
    fields = (*incoming.keys(), *(field for field in ("drink_from", "drink_to") if field not in incoming))
    return [
        {"Field": label_for(field), "Current": display(field, stored.get(field)),
         "Workbook / review": display(field, incoming.get(field)),
         "After import": display(field, changes.get(field, stored.get(field)))}
        for field in fields
        if field in ("drink_from", "drink_to") or field in changes or not stored
        or incoming.get(field) != stored.get(field)
    ]


def reviewed_values(entry, item):
    values = entry["values"].copy()
    years = cellar.drinking_years(*(item[column] for column in YEAR_COLUMNS))
    for field, year in zip(("drink_from", "drink_to"), years):
        if year is None:
            values.pop(field, None)
        else:
            values[field] = year
    return values


def render(*, cellar_page, expanded=False):
    scope = "cellar" if cellar_page else "favorites"
    with st.expander("Upload and compare Excel", expanded=expanded):
        try:
            st.download_button("Download Excel upload template", excel_report([], cellar=cellar_page, template=True),
                               file_name=f"{scope}-upload-template.xlsx",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               key=f"xlsx-template-{scope}")
        except ImportError:
            st.info(r"Install Excel support with `& '.\Start Wine Cellar.cmd' --install-exports` in PowerShell.")
        attachment = st.file_uploader("Excel workbook", type=["xlsx"], key=f"xlsx-{scope}")
        if attachment is None:
            return
        data = attachment.getvalue()
        fingerprint = sha256(data).hexdigest()
        parsed_key = f"xlsx-parsed-{scope}"
        parsed = st.session_state.get(parsed_key)
        if not parsed or parsed[0] != fingerprint:
            try:
                sheets = importer.read_workbook(data, cellar_page=cellar_page)
            except ImportError:
                st.error(r"Install support in PowerShell with `& '.\Start Wine Cellar.cmd' --install-exports`.")
                return
            except (ValueError, OSError) as error:
                st.error(str(error))
                return
            st.session_state[parsed_key] = (fingerprint, sheets)
        else:
            sheets = parsed[1]
        sheet = st.selectbox("Worksheet", list(sheets), key=f"xlsx-sheet-{scope}-{fingerprint}")
        entries = sheets[sheet]
        if not entries:
            st.info("This worksheet contains no wine rows.")
            return
        revision = st.session_state.get(f"xlsx-version-{scope}", 0)
        prefix = f"xlsx-{scope}-{fingerprint[:10]}-{sheet}-{revision}"
        mode = st.radio("Update rule", ["Fill blanks only", "Use workbook values"],
                        horizontal=True, key=f"{prefix}-rule")
        replace = mode == "Use workbook values"
        include_counts = cellar_page and st.checkbox("Also set bottle counts for existing wines", key=f"{prefix}-counts")
        if cellar_page:
            st.caption("New wines use the workbook’s Bottles column. Select all, then apply the rows to import them together.")
        if include_counts:
            st.warning("Counts are target totals. A zero can remove all stock for a selected wine. "
                       "New bottles use a paid-per-bottle column when supplied.")
        wines = importer.catalog()
        labels = {wine["id"]: f"#{wine['id']} · {wine_label(wine)}" for wine in wines}
        by_label = {labels[wine["id"]]: wine for wine in wines}
        review = list(importer.compare_catalog(entries, wines))
        matched = sum(item["best"] is not None for item in review)
        unmatched = sum(not item["candidates"] for item in review)
        ambiguous = len(review) - matched - unmatched
        st.caption(f"{matched} suggested matches · {ambiguous} ambiguous · {unmatched} without a match")
        target_counts = {}
        for match in review:
            if match["best"]:
                target_id = match["best"][2]
                target_counts[target_id] = target_counts.get(target_id, 0) + 1
        table = []
        safe_rows = set()
        for match in review:
            entry = match["entry"]
            values = entry["values"]
            best = match["best"]
            label = labels[best[2]] if best else ""
            if cellar_page and not match["candidates"]:
                label = ADD_NEW
            if best and best[0] >= 3 and target_counts[best[2]] == 1 and not entry["warnings"]:
                safe_rows.add(entry["row"])
            table.append({
                "Apply": False, "Excel row": entry["row"], "Workbook wine": wine_label(values),
                "Match": match["status"], "Target": label,
                **({"Bottles": values.get("quantity")} if cellar_page else {}),
                "Drink from": display("drink_from", values.get("drink_from")),
                "Drink to": display("drink_to", values.get("drink_to")),
                "Workbook notes": " · ".join(entry["warnings"]),
            })
        st.caption("Exact names and matching source notes suggest a target. Choose a target for ambiguous rows "
                   "or select Add as new wine. Unchecked rows stay as they are.")
        picks_key = f"{prefix}-picks"
        picks = st.session_state.get(picks_key, {})
        for item in table:
            if item["Excel row"] in picks:
                item.update(picks[item["Excel row"]])
        editor_version = st.session_state.get(f"{prefix}-editor-version", 0)
        select_all, check, set_new, clear = st.columns(4)
        edited = st.data_editor(
            table, hide_index=True, disabled=["Excel row", "Workbook wine", "Match", "Workbook notes",
                                              *(["Bottles"] if cellar_page else [])],
            column_config={
                "Target": st.column_config.SelectboxColumn(options=["", *NEW_TARGETS, *by_label]),
                **{column: st.column_config.TextColumn(help="Enter a four-digit year or leave blank.")
                   for column in YEAR_COLUMNS},
            },
            key=f"{prefix}-editor-{editor_version}",
        )
        for column, action, mode in ((select_all, "Select all", "all"),
                                     (check, "Select confident matches", "confident"),
                                     (set_new, "Set unmatched to new", "new"),
                                     (clear, "Clear selection", "none")):
            if column.button(action, key=f"{prefix}-select-{mode}"):
                new_rows = {match["entry"]["row"] for match in review if not match["candidates"]}
                st.session_state[picks_key] = {
                    item["Excel row"]: {
                        "Apply": (mode == "new" and item["Apply"]) or mode == "all" or (
                            mode == "confident" and item["Excel row"] in safe_rows and item["Target"] in by_label
                        ),
                        "Target": (ADD_NEW if mode == "new" and item["Excel row"] in new_rows
                                   and not item["Target"] else item["Target"]),
                        **{column: item[column] for column in YEAR_COLUMNS},
                    }
                    for item in edited
                }
                st.session_state[f"{prefix}-editor-version"] = editor_version + 1
                st.rerun()
        by_row = {entry["row"]: entry for entry in entries}
        match_by_row = {item["entry"]["row"]: item for item in review}
        index_by_row = {i["Excel row"]: i for i in edited}
        chosen = st.selectbox("Compare a workbook row", list(by_row), index=None, key=f"{prefix}-compare",
                              format_func=lambda i: f"Row {i} · {wine_label(by_row[i]['values'])}")
        if chosen is not None:
            item = index_by_row[chosen]
            entry = by_row[chosen]
            candidates = match_by_row[chosen]["candidates"]
            if candidates:
                st.caption("Matching catalog records: " + ", ".join(labels[match[2]] for match in candidates[:4]))
            old = by_label.get(item["Target"], {})
            try:
                changes = changes_table(reviewed_values(entry, item), old, replace,
                                        cellar_page and (include_counts or item["Target"] in NEW_TARGETS))
                st.dataframe(changes, hide_index=True)
            except ValueError as error:
                st.warning(f"Workbook row {chosen}: {error}")
        selected = [item for item in edited if item["Apply"]]
        unresolved = [item for item in selected if item["Target"] not in NEW_TARGETS and item["Target"] not in by_label]
        possible_new_duplicates = [
            item for item in selected if item["Target"] == ADD_NEW
            and match_by_row[item["Excel row"]]["candidates"]
        ]
        st.caption(f"{len(selected)} of {len(edited)} rows selected")
        if unresolved:
            st.warning(f"{len(unresolved)} selected row(s) need a target. Choose an existing wine, "
                       "choose Add as new wine, or clear their Apply checkbox.")
        if possible_new_duplicates:
            st.warning("Some selected rows marked Add as new wine have a possible match. "
                       "Select an existing record or confirm a different wine.")
        if message := st.session_state.pop(f"xlsx-notice-{scope}", None):
            st.success(message)
        if st.button("Apply selected rows", type="primary", key=f"{prefix}-apply",
                     disabled=not selected or bool(unresolved) or bool(possible_new_duplicates)):
            try:
                chosen_rows = []
                distinct_rows = set()
                for item in selected:
                    target = item["Target"]
                    if target not in NEW_TARGETS and target not in by_label:
                        raise ValueError(f"Choose a target for workbook row {item['Excel row']}.")
                    try:
                        values = reviewed_values(by_row[item["Excel row"]], item)
                    except ValueError as error:
                        raise ValueError(f"Workbook row {item['Excel row']}: {error}") from None
                    if target == ADD_DISTINCT:
                        distinct_rows.add(len(chosen_rows))
                    chosen_rows.append((values, by_label.get(target), replace))
                importer.apply_changes(chosen_rows, cellar_page=cellar_page, apply_counts=include_counts,
                                       distinct_rows=distinct_rows)
            except sqlite3.IntegrityError:
                st.error("The import would create a duplicate record or an invalid value. Review the selected rows.")
            except ValueError as error:
                st.error(str(error))
            else:
                st.session_state[f"xlsx-version-{scope}"] = revision + 1
                st.session_state[f"xlsx-notice-{scope}"] = f"Applied {len(selected)} reviewed workbook rows."
                st.rerun()

