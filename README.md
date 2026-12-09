# Wine Cellar

A local app with two views, Cellar and Favorites. It stores your wines in cellar.sqlite3.

## Start

Extract the ZIP into the wine app folder. Preserve cellar.sqlite3 when upgrading. Double-click Start Wine Cellar.cmd.

If the Excel template, imports, or exports need dependencies, run this once from PowerShell in the app folder:

    & '.\Start Wine Cellar.cmd' --install-exports

For a fresh Python setup, install requirements.txt and run python -m streamlit run app.py --server.address 127.0.0.1 from the app folder.

## Use

- Favorites is your wine list. Select a row to edit it, including Taste palate and Goes well with.
- Cellar shows bottles in stock. Select a row to edit its tasting profile. Add bottles from Favorites or open and remove bottles through the stock controls. Movement history is below the table.
- Upload and compare Excel is at the bottom of both views and opens automatically when the cellar is empty. Download the template for the view you want, start on row 6, and keep the headers. Wine is required. In Cellar, rows with no match are marked Add as new wine automatically and use the quantity in the Bottles column. Use Select all and Apply selected rows to import in bulk. To set quantities on existing wines too, enable Also set bottle counts for existing wines.
- Export downloads PDF or Excel for the filtered list or the full list. Excel includes the tasting profile fields. PDF is a print summary.
