# Importing from Wilderlab (API jobs and public samples)

[Wilderlab](https://wilderlab.co) results reach this repo two ways:

* **Your own jobs, through the API** (needs an API key). The API
  ([instructions](https://wilderlab.co/api-instructions)) serves four tables per
  account — `jobs`, `samples`, `taxa` and `records` (one call per JobID) — the same
  data the R package's `get_wilderdata()` reads.
* **Public samples from the [Explore map](https://wilderlab.co/explore)** (no key).
  Wilderlab customers can share samples publicly; each has a public report with its
  sample information and full taxon table. See [Public samples](#public-samples-wilderlabcoexplore--no-key).

| Way | Use it for |
|---|---|
| **Report dialog** — *🧬 Import from Wilderlab* | Interactive. *My jobs (API key)*: list your jobs, preview samples on a map, pick samples, see which FAIRe terms are missing, import as a new layer. *Public samples (Explore)*: browse all public samples on a map and import a selection. |
| **`wilder_client.py` CLI** | Scripted pulls into `data/projects/<project>/` (workbook + FAIRe sheets + manifest rows) for built reports — `pull` for API jobs, `public pull` for public samples. |
| **Dropped files** | The API tables saved as CSV (e.g. from R), or public reports saved from the Explore map (`.html` or their `<number>_taxon_results.csv`), dropped on a report — no bridge, no keys in the browser. |

`wilder_client.py` uses only the Python standard library (plus `openpyxl` to write
the report workbook / manifest). Try everything without keys first:

```bash
python3 examples/make_wilderlab_demo.py        # (re)writes the synthetic demo account
python3 wilder_client.py demo                  # pulls it, writes FAIRe sheets, builds examples/wilderlab_demo_report.html
python3 wilder_client.py --demo serve          # local bridge serving the demo account
```

## What the API gives you — and what it doesn't

| Table | Fields | Used for |
|---|---|---|
| `jobs` | JobID, SubmissionDate, ContactName, ContactEmail, JobReference, JobNotes, NumberOfSamples, AssayPanel, MakeDataPublic, JobStatus (+ PassCode, ResultsLink, InvoiceNo, PurchaseOrder) | job list, assay panel, FAIRe project sheet |
| `samples` | SID, JobID, UID, CollectionDate, CollectedBy, ClientSampleID, Latitude, Longitude, VolumeFilteredML, DeploymentDuration, EnvironmentType, TICI…, ClientNotes, AccountName | sample IDs, coordinates (step 5 of the instructions), FAIRe sample sheet |
| `records` | HID, UID, TaxID, Rank, Name, CommonName, Group, Count | read counts per taxon per sample |
| `taxa` | TaxID, ParentTaxID, Rank, Name, CommonName, Group, MaoriName | lineages (phylum … species) |

* **Records are taxon-level**, not ASV sequences: one count per TaxID per sample,
  at whatever rank Wilderlab could assign. Like the portal workbooks, the report's
  species views use `Rank == species`; higher-rank records are kept in the saved
  workbook (`aggregated` / `records` sheets) and counted in the layer's metadata.
* **No FAIRe checklist.** See [FAIRe sheets](#faire-sheets-built-from-wilderlab-fields).
* **Access links are dropped.** `PassCode`, `ResultsLink`, `InvoiceNo`,
  `PurchaseOrder` and the per-sample `Report` link are never written to disk or
  shown in a report; `ContactEmail` only goes into the FAIRe `projectMetadata`
  (as `project_contact`) on your disk.
* **The `taxa` table**: the R package downloads it as a public `taxa.rds`. The
  client looks for a taxa table in this order: `--taxa-file` / `WILDERLAB_TAXA_FILE`,
  `data/wilder_cache/taxa.csv`, the newest `WilderlabTaxa*.csv` in any
  `data/projects/*/wilder/` folder, the API (`query=taxa`, if your keys allow it),
  then `taxa.rds` (only if `pyreadr` is installed). Without one, imports still work —
  records carry their own Rank / Name / Group — but taxa have no lineage.


## Public samples (wilderlab.co/explore — no key)

The Explore page embeds a map app (`explore.wilderlab.co`) listing every sample a
Wilderlab customer made public — at the time of writing **6,849** markers: 3,537
single samples and 3,312 batches (multi-replicate samplings, 2,153 of them
"gold standard" six-replicate batches), mostly New Zealand and Australia, some
Pacific, Antarctic and Northern-hemisphere sites. Each marker links to a public
report on Wilderlab's S3 store (`wilderlab.openwaters/reports/<key>.html`,
licensed **CC BY-NC 4.0, © Wilderlab NZ Ltd**). A report contains:

| Section | Fields |
|---|---|
| Sample information (single) | Sample number, Collected on, Reference, Environment type, Co-ordinates, Sample amount, Assay panel |
| Job information + sample table (batch) | Job number, Collected on, Environment type, Co-ordinates, Assay panel; per replicate: Sample number, Reference, Sample amount, Sampling depth |
| Taxon results | Scientific name, Common name, Group, Rank, Sequence count (one column per replicate for batches) |
| Indicators | TICI version / score / rating / quantile / nseqs / reliability (freshwater samples) |

That is the same information the API's `samples` + `records` tables hold (minus
TaxIDs — lineages are matched by name when a Wilderlab taxa table is on disk), so
public samples go through the same FAIRe synthesis, workbook, manifest and report
layers as API jobs. Public layers are labelled with their licence and report links.

**Two technical constraints shape how it works:**

1. **The sample list has no download URL.** The map app (R Shiny) sends its markers
   over a websocket. The repo keeps a **catalog snapshot** —
   `data/wilder_public_catalog.json` (id, kind, coordinates, analysis, replicates,
   gold standard, report key, batch reference; ~0.5 MB) — embedded in every report
   built while it exists (`--no-wilder-public-catalog` to leave it out). To refresh
   it, open <https://explore.wilderlab.co/>, wait for the markers, open the browser's
   developer console and paste the line printed by `python3 wilder_client.py public snippet`.
   It downloads `wilder_public_catalog.json`; then
   `python3 wilder_client.py public catalog --import ~/Downloads/wilder_public_catalog.json`.
2. **Reports can't be read from another page.** The S3 store sends no CORS headers,
   so a report page (from disk or GitHub Pages) can't fetch them. Reports are also big
   (15–45 MB: embedded libraries and species photos). The local bridge / CLI reads
   them instead — **no API key or token needed for public data** — using HTTP Range
   requests from the end of the file until the taxon table and sample information are
   in hand (typically 6–15 MB per report), and caches the parsed result (a few kB) in
   `data/wilder_cache/public/`. Or download them yourself and drop them on the report.

**On the website (GitHub Pages) — no bridge needed.** The Pages build does the bridge's
work ahead of time. The catalog snapshot is committed (`data/wilder_public_catalog.json`,
the one file under `data/` that isn't git-ignored), and the workflow runs

```bash
python wilder_client.py public prefetch --workers 8 --time-budget 2400   # read + cache new reports
python wilder_client.py public prefetch --mirror _site/wilder_public     # publish the cache
```

`prefetch` reads each catalog report from Wilderlab's public store and caches only the parsed
taxon table and sample information (a few kB per report) in `data/wilder_cache/public/`,
which the workflow keeps between runs (`actions/cache`). Each run stops starting new reports
after 40 minutes and the next run continues, so the first runs fill the cache and later ones
only read reports added to the catalog. Reports that fail are retried after 7 days. If the
first 20 all fail (store unreachable), it stops without marking any. The workflow also runs
twice a week, which keeps filling and stops the cache expiring. `--mirror` writes
`<key>.json` + `index.json` + a licence README. `build_mbon_html.py --wilder-public-mirror
_site/wilder_public` tells the page where they are. The page fetches them from its own
address, so there's no CORS problem. Republished under the reports' licence:
CC BY-NC 4.0, © Wilderlab NZ Ltd, non-commercial.

In the dialog, reports that are ready on the site show **⚡** (there's a *⚡ ready on this
site* filter), and the connection chip reads *No bridge · public reports on this site*.
Selecting only ⚡ reports makes *Import* a single click. For any that aren't mirrored yet,
the preview shows a drop zone: open the report (*report ↗*), click **CSV** above its
*Taxon Results* table (`<number>_taxon_results.csv`) or save the whole page (.html), and
drop the files on the dialog or use *choose files*. Each file is matched to its selected
sample (✓ received), and one layer is built from everything, with coordinates from the
catalog. Imports on the website stay in the visitor's browser only. Your own jobs
(*🔑 My jobs*) still need the local bridge: those results are private.

**In the report:** *🧬 Import from Wilderlab* → *🌏 Public samples (Explore)*
(`report.html#wilder=public` opens it there). The map shows every public sample
(gold-standard batches in yellow); zoom to an area — the list follows the map view —
filter by number / batch reference, analysis, samples vs batches, gold standard;
tick rows or click dots (*Select listed* takes up to 200). *Preview & import* shows
the selection with links to each report, then imports through the bridge
(`python3 wilder_client.py serve` — works without keys or token for public data)
as one layer `<project> · Wilderlab public · N samples`. With a live, token-holding
bridge you can also save to `data/projects/` and the manifest. Without a bridge the
dialog explains the drop-in route:

* open the report from the list, click the CSV button above *Taxon Results*
  (saves `<number>_taxon_results.csv`) — coordinates then come from the catalog; or
* save the whole report page (`.html`) — it carries its own sample information;

and drop the files on the report. Each becomes an import (*Import this dataset?*).

**From the command line:**

```bash
python3 wilder_client.py public catalog                         # what's in the snapshot
python3 wilder_client.py public search --near=-41.29,174.78 --km 5
python3 wilder_client.py public search --bbox=-42,173,-40,176 --gold --limit 100
python3 wilder_client.py public show 532224 B74766              # read reports (B = batch id)
python3 wilder_client.py public pull 532224 B74766 --project nz-streams --manifest --build
python3 wilder_client.py public pull --all --near=-41.29,174.78 --km 5 --project wellington --manifest
```

(Use `--near=…` / `--bbox=…` with `=` when the value starts with a minus sign.) `public
pull` writes `wilder/WLMpublic_api.xlsx`, `wilder/api/{samples,records}_public.csv` and
the FAIRe sheets into the project, merging with public samples pulled there before;
FAIRe `samp_name` is the Wilderlab sample number, `station_id` the report's
*Reference*, `minimumDepthInMeters`/`maximumDepthInMeters` the batch *Sampling
depth*, and `wilderlab_report_url` / `wilderlab_batch` / `wilderlab_job_number` /
`wilderlab_analysis` keep the provenance. At most 200 reports per pull / import
(`WILDERLAB_PUBLIC_MAX`).

Please keep to the licence: attribute Wilderlab (the layers and FAIRe project sheet
carry it), non-commercial use, and don't bulk-mirror the report store — import what
you need; the cache avoids re-reading reports.

## Keys and the local bridge

Requests are AWS Signature V4 signed (`execute-api`, `ap-southeast-2`) with your
access key + secret, plus an `X-API-Key` header — exactly what `get_wilderdata()`
does. Store the three values once:

```bash
python3 wilder_client.py login          # prompts; writes ~/.wilderlab/credentials.json (mode 600)
python3 wilder_client.py login --check  # test them
```

or set `WILDERLAB_KEY`, `WILDERLAB_SECRET`, `WILDERLAB_XAPIKEY` (or pass
`--credentials file.json`). Keys are never written into a report, a log or the
project folder.

A report can't hold your keys, so the dialog talks to a small **local bridge** that
signs the requests:

```bash
python3 wilder_client.py serve          # http://127.0.0.1:5052/api/wilderlab
# or: bash api/run.sh                   # same routes on :5050/api/wilderlab
```

Wilderlab results are private, so unlike the Ocean DNA Explorer bridge this one
only answers data requests that carry its **bridge token** (printed at start, kept
in `~/.wilderlab/bridge_token`; paste it once into the dialog — the browser
remembers it), or that come from a page served by this computer (`localhost`), or
from an origin you name with `--allow-origin https://<you>.github.io`. Options:
`--no-store` (never write to disk), `--faire-defaults FILE`, `--port`, `--no-token`
(answers any page — only on a machine nobody else browses from).

Dialog connection chip:

| Chip | Meaning |
|---|---|
| **Live · local bridge** | `wilder_client.py serve` answered and accepted the token. |
| **Demo account · local bridge** | `wilder_client.py --demo serve` (synthetic data, no token). |
| **Bridge needs its token** | A bridge is running; paste its token. |
| **Demo account · in this report** | No bridge; a demo report built with `--wilder-demo` uses its embedded synthetic account. |
| **Offline** | No bridge. The dialog shows the commands, and you can drop the API CSV tables instead. |

## The report dialog

Open it from the 📁 project menu, Filters → *Add data*, or the Data panel
(`report.html#wilder=<JobID>` opens it on a job).

1. **Jobs** — your jobs with reference, assay panel, sample / control counts, dates,
   environments and an *in this report* tag. Click one, or tick several to import
   them together.
2. **Preview & select** — samples on a map (click a site to toggle it) and in a list
   (filter by text / environment / controls; *Drop controls*, *Only shown*…), the
   **FAIRe panel** (mandatory / highly-recommended terms filled, which are still
   missing, *Download FAIRe TSVs*), and the project name the layer goes into. With a
   live bridge you can also *save to data/projects/<project>/* and add manifest rows.
3. **Import** — per-step status (records per job, taxonomy, build). The new layer is
   an **ASV** layer (Wilderlab is the report's ASV method) named
   `<project> · Wilderlab job <JobID>[ · N samples]`; it's kept in this browser and
   reopens with the report, like Ocean DNA Explorer imports.

Importing into a project that already has a layer covering exactly these jobs
replaces it (*Reset* brings built-in layers back). Overlapping jobs in different
layers are flagged: in *All runs* their samples would count twice.

## Dropping the API tables on a report

Save the tables as CSV — e.g. in R after the instructions' steps 4–5:

```r
write.csv(jobs, "jobs.csv", row.names = FALSE)
write.csv(samples, "samples.csv", row.names = FALSE)
for (j in jobs$JobID) write.csv(get_wilderdata("records", JobID = j, key = key, secret = secret, xapikey = xapikey),
                                paste0("records_", j, ".csv"), row.names = FALSE)
write.csv(get_wilderdata("taxa"), "taxa.csv", row.names = FALSE)   # optional: lineages
```

and drop them on the report together (`samples` + at least one `records_*` file;
`jobs` and `taxa` are optional). The report recognises them by their columns, builds
the same layer the dialog would (FAIRe sample fields included) and offers it through
the usual *Import this dataset?* confirmation. `samples` + `taxa` without records
still load as the older *Wilder_02* metadata-only import.

## Command line

```bash
python3 wilder_client.py jobs                          # jobs + sample counts / dates
python3 wilder_client.py show 601833 --samples         # samples, extent, FAIRe gaps
python3 wilder_client.py pull 601833 --project MyBay --manifest --build
python3 wilder_client.py pull 601833 601834 --project MyBay --samples @uids.txt
python3 wilder_client.py pull-all --manifest           # one project per job (or --project NAME for one)
python3 wilder_client.py faire 601833 -o out/          # only the FAIRe TSVs
python3 wilder_client.py faire-defaults > wilder_faire_defaults.json
```

Global options: `--demo`, `--credentials`, `--taxa-file`, `--faire-defaults`,
`--api-url`, `--json`, `-v`. `pull` options: `--overrides`, `--faire` (use an
existing FAIRe sheet instead of synthesizing one), `--cruise`, `--allow-duplicate`,
`--out`.

`pull` writes:

```
data/projects/<project>/
  wilder/WLM<JobID>_api.xlsx     metadata + aggregated (the portal-workbook layout the builder reads)
                                 + lineage (TaxID -> domain..species) + records (raw, with samp_name)
  wilder/api/                    jobs.csv, samples_<JobID>.csv, records_<JobID>.csv (access links removed)
  faire/<project>_sampleMetadata.tsv, _experimentRunMetadata.tsv, _projectMetadata.tsv
  meta/wilder_import.json        jobs, sample names, FAIRe completeness + term sources + field mapping
```

and, with `--manifest`, one `report_manifest.xlsx` row per sample (`sample_id` =
FAIRe `samp_name`, `asv_report` = `WLM<JobID>_api`, `metadata` = the sample +
project FAIRe TSVs; backup `report_manifest.BACKUP_<time>_pre_wilder.xlsx` first,
rows already present are skipped). Re-pulling a job replaces its files and keeps
the other jobs of the project. Safety checks:

* a job already in the project as a **portal export** (`WLM<JobID>_<date>.xlsx`) or
  named in the manifest is refused (the report would count it twice) unless
  `--allow-duplicate`;
* a FAIRe TSV you edited by hand is kept; the regenerated one is written next to it
  as `*.wilder_new.tsv`.

The builder picks API workbooks up through the manifest or folder discovery and adds
lineages, common names, the job / panel / reference and the FAIRe project fields to
the layer (`meta.Source = "Wilderlab API (wilder_client.py)"`).

## FAIRe sheets built from Wilderlab fields

The FAIRe v1 layout (`# requirement_level_code` / `# section` rows, every checklist
column) is written for all three sheets. Values come from, in increasing priority:
Wilderlab fields → a **defaults** file → per-sample **overrides**. Anything still
unknown is `missing: not provided` (mandatory / highly recommended terms) so gaps are
explicit, and `meta/wilder_import.json` → `faire.completeness` lists them.

| FAIRe term | From |
|---|---|
| `samp_name` | `ClientSampleID`; the `UID` when it's blank or one label repeats for every sample; `ClientSampleID-UID` for duplicates (e.g. the same `FB-01` blank in two jobs) |
| `samp_category`, `neg_cont_type` | `negative control` / `field negative` when `EnvironmentType` or `ClientSampleID` says blank / control; else `sample` / `not applicable` |
| `materialSampleID` | `wilderlab:<UID>` |
| `rel_cont_id` | the job's control samples |
| `decimalLatitude`, `decimalLongitude` (+ verbatim) | `Latitude`, `Longitude` (`not applicable: control sample` for controls without GPS) |
| `eventDate` (+ `verbatimEventDate`) | `CollectionDate` (ISO; ambiguous `d/m/y` is read day-first like Wilderlab NZ — `WILDERLAB_DATES=MDY` flips it) |
| `env_broad_scale`, `env_medium` | `EnvironmentType` → ENVO (marine, estuarine, river, lake, … — `ENVIRONMENT_MAP`, extendable with `environment_map` in the defaults) |
| `samp_size`, `samp_vol_we_dna_ext` (+ `_unit` mL) | `VolumeFilteredML` |
| `stationed_sample_dur`, `filter_passive_active_0_1` | `DeploymentDuration` (passive = 0); active = 1 when a volume was filtered |
| `assay_name` | job `AssayPanel` |
| user-defined | `wilderlab_uid`, `wilderlab_sid`, `wilderlab_job_id`, `wilderlab_client_sample_id`, `wilderlab_environment_type`, `recordedBy` (CollectedBy), `samp_comment` (ClientNotes), `tici*`, `expedition_id` (from defaults) |
| experimentRun `lib_id` / `seq_run_id` | `UID` (the column name in the aggregated sheet) / `wilderlab-job-<JobID>` |
| experimentRun `output_read_count`, `otu_num_tax_assigned` | sum of record counts / distinct TaxIDs |
| project `recordedBy`, `project_contact`, `institution`, `project_name` | `ContactName`, `ContactEmail`, `AccountName`, `JobReference` |

Typically still missing after that: `geo_loc_name`, `env_local_scale`, storage and
filtration details, extraction kit, primers / target gene. Fill them once per project:

```bash
python3 wilder_client.py faire-defaults > my_defaults.json      # starter: every M/HR term blank
python3 wilder_client.py --faire-defaults my_defaults.json pull 601833 --project MyBay \
        --overrides my_samples.tsv --manifest
```

`my_samples.tsv` is keyed by `samp_name` (or `ClientSampleID` / `UID`) with any FAIRe
columns — e.g. `station_id`, `minimumDepthInMeters`, `tot_depth_water_col`, `temp`,
`salinity` (the report's Station, depth and environment views use these). The demo's
`examples/wilderlab_demo/faire_defaults.json` and `sample_overrides.tsv` show both.
Already have a FAIRe sheet for these samples (e.g. `MBON_Data-PTedit.xlsx`)? Use
`--faire <file>` and nothing is synthesized; `ClientSampleID` must then match its
`samp_name` / `samp_number`.

## Bridge HTTP API

| Route | |
|---|---|
| `GET /api/wilderlab/health` | mode (`live` / `demo`), `tokenRequired`, `authorised`, credentials present, `?taxa=1` taxa source |
| `GET /api/wilderlab/jobs` | jobs + `summary` (samples, controls, withCoords, dateRange, bbox, environments, account) |
| `GET /api/wilderlab/jobs/<JobID>/preview?project=` | samples (uid, samp_name, lat/lon, date, environment, control…) + FAIRe completeness |
| `GET /api/wilderlab/jobs/<JobID>/faire?project=` | the three FAIRe TSVs as text |
| `POST /api/wilderlab/imports` | `{jobs:[…], samples?:[UID…], project?, save?, manifest?, allowDuplicate?}` → import id |
| `GET /api/wilderlab/imports/<id>` | state + steps |
| `GET /api/wilderlab/imports/<id>/result` | `{project, jobs, samples, names, records:{JobID:[…]}, lineage:{TaxID:{…}}, faire:{completeness, sample}}` |
| `DELETE /api/wilderlab/imports/<id>` | cancel |
| `GET /api/wilderlab/public/catalog` | public sample catalog (compact rows) — **no token** |
| `GET /api/wilderlab/public/search?near=lat,lon&km=&bbox=&q=&analysis=&limit=` | catalog search — no token |
| `GET /api/wilderlab/public/reports/<id or key>` | one parsed public report (cached) — no token |
| `POST /api/wilderlab/imports` with `{public:[ids or keys], project?}` | public import (same result shape, `public: true`) — no token unless `save` |

Send the token as `X-Bridge-Token`. (`/api/wilder/*` on `api/run.sh` is the existing
database API; the bridge lives under `/api/wilderlab/*`.)

## Demo account and tests

`examples/make_wilderlab_demo.py` writes a synthetic account (invented lab, sites
WLD1–7 in coastal bays, two jobs: spring with 15 samples, late summer with 14 —
passive samplers, a sample without GPS, a field blank in each job; real species
names so groups / guilds / icons have something to show). `--demo` on any command
uses it. `python3 wilder_client.py demo` builds `examples/wilderlab_demo_report.html`
with `--wilder-demo`, which embeds the account so the dialog works with no bridge.

The demo also has five synthetic **public** samples (three single samples, a
three-replicate batch and a gold-standard six-replicate batch): `examples/wilderlab_demo/public/`
holds their catalog and reports in the real reports' HTML structure (without the
libraries and photos). `--demo public …` uses them, the demo report embeds them, and
`demo` pulls them into a second project (`WilderlabPublicDemo`).

`tests/test_wilder_public.py` checks the catalog, the report parser (single and
batch), the ranged reader against a local server that serves byte ranges like S3,
the conversion / FAIRe fields, `public pull` + the builder, and the keyless bridge
routes — all on synthetic reports. The parser was also checked on real public
reports (in a browser, on the full 28–43 MB files): same fields, taxa and read
totals as the Python parser.

`tests/test_wilder_client.py` runs against `tests/wilder_mock.py`, a stand-in API
that checks each request's SigV4 signature and `X-API-Key` and serves the demo
tables as `{"message": "<csv>"}`. The signer is also checked against the AWS SigV4
test suite and botocore. Not tested against the live Wilderlab endpoint (no keys
were available while writing this) — if a real account answers differently, run
`python3 wilder_client.py -v jobs` and compare with `get_wilderdata()`.
