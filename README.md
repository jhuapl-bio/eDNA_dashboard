# eDNA_processing

Tools for turning marine eDNA taxonomic results into **interactive, map-based HTML
reports** and a queryable Postgres database — built for the Marine Biodiversity
Observation Network (MBON).

| Component | What it does |
|---|---|
| [`build_mbon_html.py`](build_mbon_html.py) | Reads Wilderlab ASV workbooks, Kraken2 reports, Ocean DNA Explorer (Tourmaline) feature tables and FAIRe station metadata (`.xlsx` / `.csv` / `.tsv` / `.json`) and writes a single self-contained HTML report: station map, cross-sample analysis, explorer, data table, metadata. |
| [`ode_client.py`](ode_client.py) | Pulls projects (or sets of samples) from the [Ocean DNA Explorer](https://www.oceandnaexplorer.org): CLI, Python API, and a local bridge (`serve`) that the report's **Import from Ocean DNA Explorer** dialog uses for live search and import jobs with status. See [docs/ODE_IMPORT.md](docs/ODE_IMPORT.md). |
| [`wilder_client.py`](wilder_client.py) | Pulls jobs from the [Wilderlab API](https://wilderlab.co/api-instructions) (signed requests with your keys) and public samples from [wilderlab.co/explore](https://wilderlab.co/explore) (no key), writes a report workbook plus **FAIRe sample / experimentRun / project sheets synthesized from the Wilderlab fields** (the API has no FAIRe checklist), and runs a token-protected local bridge for the report's **Import from Wilderlab** dialog. `--demo` uses a synthetic account. See [docs/WILDER_IMPORT.md](docs/WILDER_IMPORT.md). |
| [`ingest.py`](ingest.py) | Loads the same inputs into the MBON Postgres schema ([`sql/create_tables.sql`](sql/create_tables.sql)) and writes report↔sample concordance files. |
| [`api/`](api) + [`frontend/`](frontend) | Flask API + static dashboard (Vue/D3/Leaflet) for browsing the database, spreadsheets or Google Sheets. |
| [`make_example_data.py`](make_example_data.py) | Regenerates the bundled **synthetic** example dataset in [`data/example/`](data/example). |
| [`edna_common.py`](edna_common.py) | Shared logging, path and input-validation helpers. |

Every report and the dashboard ship with example data, so you can see what they
do before pointing them at your own files. Open
[`examples/example_report.html`](examples/example_report.html) in a browser.

---

## Quick start

```bash
git clone https://github.com/jhuapl-bio/eDNA_processing.git
cd eDNA_processing
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 1. Demo: build a report from the bundled synthetic data
python build_mbon_html.py --example            # -> examples/example_report.html

# 2. Your data: lay it out under data/projects/ (see below), then
python build_mbon_html.py --validate           # check every input, write nothing
python build_mbon_html.py                      # -> reports/station_top10_species_map.html
```

Python 3.9+ is required. The HTML reports load their JavaScript libraries
(Leaflet, D3, SheetJS, …) from public CDNs, so viewing them needs an internet
connection.

## Folder layout

All paths are **relative to the repository**; nothing is tied to a particular
machine. Real data under `data/` is git-ignored; only `data/example/` is committed.

```
eDNA_processing/
├── build_mbon_html.py   ingest.py   make_example_data.py   edna_common.py
├── templates/station_top10_species_map_template.html   # report template (opens as a demo)
├── examples/            # example_report.html + example_payload.json (built from data/example)
├── data/
│   ├── example/projects/…   # synthetic demo data (committed)
│   └── projects/            # YOUR data (git-ignored)
│       ├── report_manifest.xlsx
│       └── <project>/{faire,kraken2,wilder,tourmaline,meta}/
├── reports/             # generated HTML, default output (git-ignored)
├── outputs/             # your per-project reports, e.g. outputs/mbon.html (git-ignored)
├── logs/                # run logs (git-ignored)
├── sql/create_tables.sql
├── api/  frontend/  deploy/  docs/  tests/
```

The input formats and the manifest columns are documented in
[docs/DATA_FORMATS.md](docs/DATA_FORMATS.md).

## Building reports — `build_mbon_html.py`

```bash
python build_mbon_html.py                                  # everything in the manifest
python build_mbon_html.py --projects OceanX --split        # one project, + one HTML per project
python build_mbon_html.py --runs 20260524_MV1_test02       # selected runs only
python build_mbon_html.py --skip-runs run_a,run_b          # leave runs out without editing the manifest
python build_mbon_html.py --projects-dir /mnt/share/projects -o reports/latest.html
python build_mbon_html.py --projects-dir data/projects/MBON -o outputs/mbon.html
                                                           # one project folder -> builds just that project
python build_mbon_html.py --json-out reports/latest.json   # also save the data payload
python build_mbon_html.py --from-json reports/latest.json  # re-render a saved payload
python build_mbon_html.py --help                           # all options
```

`--projects-dir` may point at the projects root (`data/projects`), at a single
project folder (`data/projects/MBON`) or at the shorthand `data/MBON`; the last two
resolve to the root and restrict the build to that project. `outputs/` and
`reports/` are both git-ignored, so per-project builds never get committed.

The report has Cross-Sample, Map, Explore, **Comparison**, **Contrast**, **Depth & Environment**, **Metadata & Plots** and Data Table tabs:

- **Map** — a *Map options* panel offers keyless basemaps (Esri Ocean bathymetry — the default — / Light Gray /
  Satellite / Topographic, GEBCO bathymetry, vector coastlines,
  none) with automatic failover, overlays (place labels, OpenSeaMap sea marks, lat/long
  grid, scale bar, station labels, cursor coordinates), marker size/colour by reads,
  samples, richness, dominant group or one taxon, cluster behaviour, dimming of
  stations that don't match the Filters, and *Export PNG*. Drawn regions can be shown
  on their own (*Regions only*), tiling the region windows to fill the pane.
- **Filters → Samples** is collapsed to a per-cruise summary (e.g. *Cruise 925 28/29*); *Choose samples* opens a search box and a list grouped by cruise (tick a cruise to show/hide all of it, click its name to expand; each row shows station · depth).
- **Station charts** — clicking a station opens its panel on the left of the Map and a
  floating *Station charts* window beside it (Sample Distribution, Cross-Station, Sample
  Depth), which plots only when you click an underlined species or group name in the
  station table. Drag it by its header, resize from the corner, minimize or close it (the
  panel's *Charts* button or picking a taxon brings it back). Each tab has a *Sort*
  menu (High → low, Low → high, A → Z; Cross-Station also North → south / West → east;
  Sample Depth also Surface → bottom) and *Swap axes* turns the bars vertical.
  Two more tabs work from the sample metadata: **Depth Profile** draws the taxon at this
  station like a CTD cast (depth in m increasing downward = midpoint of
  `minimumDepthInMeters`/`maximumDepthInMeters`; points labelled *Shallow (1.47 m)*, *Mid*,
  *Deep*; dotted seafloor at `tot_depth_water_col`; hollow = not detected), with the X axis
  as reads / % of sample, temperature or salinity (marker size = abundance), a cruise
  filter and faded other stations. **Environment** plots the taxon against salinity,
  temperature, water column depth or numeric sample depth, either binned like Sample
  Depth (selected station vs the rest) or one point per sample.
- **Station table** — *View: Species / Group / Per sample*; *Per sample* is long format
  (one row per organism × sample, with reads and % of that sample's reads; Top X counts
  organisms). *Search* matches species, group, sample ID or sample name.
- **Show an organism on the map** — the map pin in the Cross-Sample frequency table (and
  organism clicks in Explore) opens the Map showing only the stations where that organism
  was detected, with a list of those stations. Untick *Only show stations with it* in that
  list, or click *Show all* on the chip at the bottom-right of the map, to bring every
  station back.
- **Comparison** — pick taxa (all taxa by default, or narrow the *Taxa* menu to Fish or any
  other group) and compare them across stations,
  cruises, depths, months or drawn regions as a matrix, mini maps, trends,
  head-to-head, co-occurrence or location cards; controls/blanks excluded by default.
  Co-occurrence shows the top 10 × top 10 taxa by default (set each axis's count, or tick
  *All*), and can cross one group against another (*Compare with*, e.g. Fish × Crustaceans),
  coloured by Jaccard overlap or *Beyond chance* (z-score of co-detections vs random
  placement); *Only samples with both groups* guards against a marker not being run.
  The *Taxa* and *Compare with* menus, and the *By guild / group of interest* preset, also
  offer groups of interest a taxon can belong to alongside its fish guild: migratory
  species, marine mammals (baleen whales, dolphins/porpoises, seals), sea turtles,
  seabirds, highly migratory fish, gelatinous zooplankton, copepods/krill, harmful algae,
  commercial shellfish, invasive and ESA/MMPA-protected species, and corals/sponges. These
  are genus-level, Mid-Atlantic approximations (`TAG_RX` / `ESA_RX` in the template).
  Small ⓘ icons explain the harder metrics (metric choices, Jaccard, beyond-chance z,
  Shannon H′, richness, “only here”…): hover to read, click to pin.
- **Depth & Environment** — prevalence of each organism (share of samples where it was
  detected; or mean % of sample reads, or total reads) along *depth class* (Shallow / Mid /
  Deep), *numeric sample depth* (m), *salinity*, *temperature* or *water column depth*, in
  automatic bins. *Heatmap* shows organisms × bins (bin headers carry the sample count and,
  for numeric depth, which depth classes fall in the bin); *Depth profile* draws one line per
  organism with depth increasing downward and shaded Shallow / Mid / Deep bands (salinity
  and temperature become *Response curves* with a samples-per-bin histogram). *Show top N*
  keeps the N most prevalent; *Sort* can then order them by depth centre (shallow → deep) or
  where they peak. Hover any cell or point for counts; click a row, cell or line to open
  that organism's overview: detection KPIs, depth centre and the temperature / salinity
  ranges where it was found, a by-depth-class table, every sample plotted by depth, and a
  sortable sample table. On *Depth profile*, the **Organisms on chart** dropdown is a searchable multi-select: it starts with the top N (by the current sort), and you can search any organism and tick it to add it (Enter adds the first match), untick to remove, *Reset* to the top N or *Clear all* (up to 10 lines). *Add to depth profile* in an organism's overview does the same. Samples without
  the chosen value are left out (and counted in a note); controls are excluded by default.
  Large selections collapse to a few chips plus *Manage selection*, a searchable
  tick-list filtered to all / selected / not selected.
- **Import check** — every file you load (Data panel, *Filters → Add data*, a drop anywhere on
  the page, or the Wilderlab dialog) first opens a preview. Each file shows what it was
  **detected as and why** (Kraken2 report, Bracken table, Wilderlab workbook / API tables / public
  report, ASV feature table or taxonomy, FAIRe sample / experimentRun / project metadata, or
  *Extra columns* for Metadata & Plots); pick another type under *Import as*, or *Skip* it.
  Table files show the sheet and the **row the column names are on** (found automatically,
  e.g. under a title block on row 10; click any row number to use it), checks with one-click
  fixes, a **Key columns** panel and an editable grid (rename a header, ✕ a column, click a
  cell to edit, *Find & replace*, *⤓ Fixed copy* as TSV / CSV / Excel with FAIRe comment rows
  kept). Checks include misspelt or wrongly-cased FAIRe terms (`decimalLatitde`,
  `eventdate` → `eventDate`), blank / duplicate column names, missing sample-ID columns,
  coordinates out of range, swapped, in degrees-minutes-seconds or with a lost minus sign,
  Excel serial or unreadable dates, duplicate IDs, values outside the FAIRe drop-down lists,
  how many rows match the samples already loaded, a missing partner file (e.g. a feature
  table without its taxonomy) and Kraken2 per-read output dropped instead of a report.
  Untouched files load exactly as before; fixed ones are rebuilt and loaded as the chosen
  type. *Show this check: only when something needs a look* skips it for clean files.
- **Column name rules** (⚙ in the check dialog, or under *Filters → Add data*) — which column
  names are read as each standard column: `lat` / `latitude` / `lat_dd` → `decimalLatitude`,
  `long` / `lng` → `decimalLongitude`, `date` → `eventDate`, `depth` → min & max depth,
  `station` / `site`, `cruise`, `temperature`, `sal`, `lib_id`, feature IDs, Wilderlab
  UID / TaxID / Count… Add or remove names per field; picking a column by hand in *Key
  columns* offers to remember it. Rules are saved in the browser and apply to every report.
- **Metadata & Plots** — every sample's metadata as an editable table plus a dashboard of
  linked plots (*Table*, *Table + Plots* — stacked or side by side — or *Plots*).
  *Import metadata…* adds your own columns from CSV / TSV / Excel / JSON or a pasted table
  (CTD casts, weather, lab results, field notes…). Rows are matched to samples by sample ID
  (any identifier column; *Loose matching* ignores case and punctuation), station, cruise,
  collection date or station + date. For date series pick *the nearest row within ± N days*,
  *rows in the N days up to sampling* (e.g. 3-day rainfall) or *rows within ± N days*, and
  per column how several rows combine (mean / median / sum / min / max / first). The table
  edits like a spreadsheet (double-click or just type; Enter / Tab / arrows; Delete clears;
  paste a block from Excel; Ctrl/⌘+Z undoes), and columns can be added (blank, one value,
  a formula such as `[temp] * 1.8 + 32` or `if([salinity] < 30, "brackish", "marine")`, or
  *Bin into classes*), renamed, retyped, hidden, deleted and dragged into a new order (also
  in *☰ Columns*). Each header shows the column's distribution and how full it is — click it
  to plot that column. Plot types: scatter (trend line with Pearson r / Spearman ρ), line,
  bar (grouped / stacked / 100 %, error bars), histogram, box / violin (Kruskal–Wallis),
  radar, heatmap and correlation matrix (click a cell for that pair's scatter). Axes can be
  any column, a built-in (cruise, date, month, season, depth class, sample depth…) or an eDNA
  measure (richness, Shannon, Simpson, evenness, total reads, % reads of one organism or one
  taxonomic group). Brush a scatter or click a bar / box / cell to select samples: the
  selection lights up in the table and every plot and can be tagged as a column, given a
  value, hidden in all tabs, kept alone or sent to **Contrast** as set A vs the rest. Plots
  download as SVG / PNG / CSV; the table as CSV / TSV / XLSX or as an upload template. Your
  columns and edits are written into the samples' metadata — so *Sample grouping*, Depth &
  Environment and the map popups see them — and are saved in the browser per report file;
  *Export → Save workspace* carries them to another browser or a colleague.
- **Data coverage** — the Filters panel (open whenever a report is launched; » or the
  edge tab collapses it) flags samples missing **ASV** reads, and — when the Kraken2 view
  is selected — samples missing **Kraken2** reads, by comparing each project's ASV and
  Kraken2 runs and summarising by cruise and sequencing run (expand *Show samples* for
  the list). *Not sequenced* lists manifest rows whose reports were missing and
  metadata-sheet samples with no reads yet (`noData` in the payload). An amber dot on
  the collapsed tab means something is missing.
- **Values: Reads / % of sample** — a report-wide toggle (Filters panel, mirrored on
  Cross-Sample, Explore, Data Table, the station panel and Map options). “% of sample”
  shows each organism's share of all reads in its sample — or in the pooled samples /
  group a view aggregates — while raw reads stay in tooltips and cells.
- **Sample grouping** — *Filters → Sample grouping → Group samples…* opens a dialog to
  group samples by one or more metadata columns (station, cruise, depth, month,
  category, drawn map region or any categorical column; several columns combine).
  Each group can be shown, highlighted or hidden, and grouping can be switched off.
  Groups drive map pies + legend, Data Table “Per sample group”, Explore group panels,
  Comparison “Sample groups”, Cross-Sample group dots and a Metadata group column;
  hidden groups (and hidden samples) drop out of every tab and the map.
- **Cross-Sample → Occupancy bar → Stacked by group** — hover a legend item to
  highlight that group; Ctrl/⌘+click legend items or bar segments, then *Compare*
  to open them side by side (dialog, new window or CSV).

You can
switch between ASV, Kraken2 and Ocean DNA Explorer results (the *Report method*
dropdown; Ocean DNA Explorer appears only when such a run is loaded), filter by run, database, group or sample,
draw map regions to compare areas, and export any chart or table (PNG/SVG/PDF/CSV/XLSX).
Files dropped into the report's **Data** panel overwrite samples that are already
loaded (matched on sample ID) instead of duplicating them — a FAIRe `sampleMetadata`
sheet (`.xlsx`, or a FAIRe `.tsv` with `#` comment rows) replaces their metadata, an ASV
workbook or Kraken2 report their reads; an Ocean DNA Explorer `table_*.tsv` +
`asvTaxaFeatures_*.tsv` pair (drop it together with the FAIRe `sampleMetadata` and
`experimentRunMetadata` `.tsv` files) becomes a new Ocean DNA Explorer run — and
**Reset to original** drops every upload and manual edit.
More files can be dropped into the report's **Data Sources** panel in the browser.

### Ocean DNA Explorer projects — live import and project switching

*🌊 Import from Ocean DNA Explorer* (📁 project menu in the header, Filters → *Add data*,
or the Data panel) finds any ODE project by name, id, sample name or pasted link,
previews its samples on a map (filter / pick samples, pick analyses), then imports with
per-file status, success and failure states, retry and a background status pill. Each
analysis becomes an Ocean DNA Explorer layer; imports are kept in this browser and reopen
with the report. The 📁 menu (and Filters → *Project*) switches every tab and the map
between the projects in the report, with ‹ › to step through them.

```bash
python3 ode_client.py serve       # optional local bridge: live project list, caching (sample search also works without it)
python3 ode_client.py catalog     # refresh data/ode_catalog.json (embedded in built reports)
python3 ode_client.py pull noaa-aoml-mire --analysis MiFish --manifest --build
python3 ode_client.py pull-all --build   # every ODE project -> data/projects + manifest + reports
```

Without the bridge the dialog uses the catalog embedded at build time and downloads the
files directly (the ODE API can't be called from a report file; its file store can).
The GitHub Pages report can import too: it embeds a freshly fetched catalog, keeps
imports in memory only, and uses a bridge on the visitor's own computer if they start
`python3 ode_client.py serve --no-store` (nothing is written to disk).
Details, the HTTP routes and job JSON: [docs/ODE_IMPORT.md](docs/ODE_IMPORT.md).

### Wilderlab jobs — live import with FAIRe metadata

*🧬 Import from Wilderlab* (same places as the ODE import) lists your Wilderlab jobs,
previews their samples on a map, shows which FAIRe terms the API can't supply, and
imports the selection as an ASV layer. Wilderlab data is private, so the API keys stay
in a local bridge on your computer; the report sends it a token instead.

```bash
python3 wilder_client.py login                 # store key / secret / X-API-Key (~/.wilderlab, mode 600)
python3 wilder_client.py serve                 # bridge on :5052 — paste the printed token into the dialog once
python3 wilder_client.py pull 601833 --project MyBay --manifest --build   # workbook + FAIRe TSVs + manifest rows
python3 wilder_client.py faire-defaults > my_defaults.json                # fill FAIRe gaps once per project
python3 wilder_client.py demo                  # synthetic account -> examples/wilderlab_demo_report.html
```

**Public samples (no key):** the same dialog's *🌏 Public samples (Explore)* tab maps
every sample shared on [wilderlab.co/explore](https://wilderlab.co/explore) (~6,800,
from a catalog snapshot embedded in the report) and imports a selection from their public
reports (CC BY-NC 4.0) through the same bridge — no key or token needed:

```bash
python3 wilder_client.py public search --near=-41.29,174.78 --km 5
python3 wilder_client.py public pull 532224 B74766 --project nz-streams --manifest --build
python3 wilder_client.py public snippet        # refresh the catalog from explore.wilderlab.co (see docs)
```

The API tables saved as CSV (e.g. from R's `get_wilderdata()`), or public reports saved as
`.html` / `<number>_taxon_results.csv`, can also be dropped on a report. Details, FAIRe
field mapping and the HTTP routes: [docs/WILDER_IMPORT.md](docs/WILDER_IMPORT.md).

## Loading the database — `ingest.py`

```bash
cp .env.example .env                        # set PGHOST / PGPASSWORD …
docker compose -f deploy/compose.yml up -d  # optional local Postgres (needs POSTGRES_PASSWORD)

python ingest.py validate                   # no DB needed
python ingest.py concordance --all          # no DB needed
python ingest.py recreate-all               # asks for confirmation (or --yes)
python ingest.py import --project MBON
```

See [docs/INGEST.md](docs/INGEST.md) for the schema and every command.

## Dashboard — `api/` + `frontend/`

```bash
bash api/run.sh                                     # API on http://127.0.0.1:5050
bash frontend/make-config.sh && python3 -m http.server 8280 -d frontend
```

With no database configured the dashboard starts on the bundled example workbook
(**Sources → Example data**). See [docs/DASHBOARD.md](docs/DASHBOARD.md).

## Failsafes and logging

* Every input is checked before use: missing or empty files, Office lock files
  (`~$…`), wrong extensions, unreadable or password-protected workbooks, missing
  sheets/columns, non-numeric or impossible coordinates (swapped lat/lon are repaired,
  `(0, 0)` and out-of-range values are dropped), duplicate sample IDs, and Kraken2
  files that aren't really Kraken2 reports.
* A bad file is **logged and skipped**; it never aborts the whole run. Reports are
  written atomically, so a failed build never leaves a half-written HTML.
* `--validate` (builder) and `validate` (ingest) list *every* problem in one pass
  without writing anything.
* Destructive database commands (`recreate-all`, `delete`) need confirmation or `--yes`;
  each project is ingested in its own transaction and rolled back on failure.
* Logs go to the console and to rotating files in `logs/` (`build_mbon_html.log`,
  `ingest.log`, `api.log`). Use `--log-level DEBUG` for detail, `--log-file -` to
  disable the file, `-q` for warnings only. Exit codes: `0` ok, `1` errors were
  logged, `2` bad arguments / no usable input.

## Development

```bash
pip install -r requirements-dev.txt
pytest                                   # pipeline + API tests
python make_example_data.py              # regenerate data/example/
python build_mbon_html.py --example      # rebuild examples/example_report.html
python build_mbon_html.py --example -o templates/station_top10_species_map_template.html
                                         # refresh the demo payload embedded in the template
```

CI (`.github/workflows/ci.yml`) runs lint, the tests, input validation and an
example build on every push and pull request.

GitHub Pages (`.github/workflows/pages.yml`) runs on every push to `main` (or
manually from the Actions tab): it runs the tests, rebuilds
`example_report.html` from `data/example`, copies anything committed under
`pages/` into the site, writes an `index.html` linking every report, and
deploys. Only committed files are published; `data/projects/` and `reports/`
are git-ignored, so real data never reaches the site unless you deliberately
commit a report under `pages/`. One-time setup: repo **Settings → Pages →
Build and deployment → Source: GitHub Actions**.

## About the example data

Everything in `data/example/` is **synthetic**: stations, coordinates, sample IDs, read
counts and sequences are generated from a fixed seed by `make_example_data.py`.
Species names are real Atlantic coastal taxa, but the detections are invented and
TaxIDs are illustrative only. It contains no personal information.

Organism silhouettes for the example come from `examples/icons/`, a small committed
subset of the PhyloPic icons folder (`../icons`) so that CI and GitHub Pages builds
show them too; `--example` uses it automatically. After changing the example
organisms or `../icons/overrides.tsv`, refresh it with
`python examples/make_example_icons.py` (it checks the subset gives the same icons
as the full folder). Image credits and licences are in the report under
**Filters → Organism icons → credits**.
