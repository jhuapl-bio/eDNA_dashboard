#!/usr/bin/env python3
# ##############################################################################################
# # Copyright 2026 The Johns Hopkins University Applied Physics Laboratory LLC
# # All rights reserved.
# # Permission is hereby granted, free of charge, to any person obtaining a copy of this
# # software and associated documentation files (the "Software"), to deal in the Software
# # without restriction, including without limitation the rights to use, copy, modify,
# # merge, publish, distribute, sublicense, and/or sell copies of the Software, and to
# # permit persons to whom the Software is furnished to do so.
# #
# # THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED,
# # INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR
# # PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE
# # LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
# # TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE
# # OR OTHER DEALINGS IN THE SOFTWARE.
# #
"""
make_wilderlab_demo.py — a synthetic Wilderlab API account for demos and tests
==============================================================================

Writes examples/wilderlab_demo/api/ with the four tables exactly as the
Wilderlab API returns them (CSV in the JSON 'message'): jobs.csv, samples.csv,
taxa.csv and records_<JobID>.csv. ``wilder_client.py --demo`` reads these
instead of the network. Everything is invented: account, people, sites (WLD1…),
sample IDs and read counts. Organism names are real species so the report's
groups, guilds and icons have something to show; their TaxIDs above species
level are made up.

Also writes faire_defaults.json and sample_overrides.tsv — examples of the two
ways to fill FAIRe terms the Wilderlab API doesn't have.

    python examples/make_wilderlab_demo.py
"""
import csv
import json
import random
from pathlib import Path

SEED = 20261029
OUT = Path(__file__).resolve().parent / "wilderlab_demo"
ACCOUNT = "Demo Coastal Lab (synthetic)"

# site, lat, lon, Wilderlab EnvironmentType, habitat code (M marine, E estuarine, R river)
SITES = [
    ("WLD1", 38.6094, -75.0655, "Marine", "M"),
    ("WLD2", 38.6630, -75.1012, "Estuarine", "E"),
    ("WLD3", 38.5921, -75.1468, "Estuarine", "E"),
    ("WLD4", 38.5205, -75.0431, "Marine", "M"),
    ("WLD5", 38.4466, -75.0750, "Estuarine", "E"),
    ("WLD6", 38.3290, -75.0875, "Marine", "M"),
    ("WLD7", 38.5912, -75.2840, "River", "R"),
]

# species, common, Wilder group, lineage (genus, family, order, class, phylum, kingdom), affinity {M,E,R}, base, TaxID
SPECIES = [
    ("Anchoa mitchilli", "Bay anchovy", "Fish", ("Engraulidae", "Clupeiformes", "Actinopteri", "Chordata", "Metazoa"), {"M": .6, "E": 1, "R": .2}, 9000, 224718),
    ("Brevoortia tyrannus", "Atlantic menhaden", "Fish", ("Alosidae", "Clupeiformes", "Actinopteri", "Chordata", "Metazoa"), {"M": .8, "E": .9, "R": .1}, 6000, 55118),
    ("Menidia menidia", "Atlantic silverside", "Fish", ("Atherinopsidae", "Atheriniformes", "Actinopteri", "Chordata", "Metazoa"), {"M": .4, "E": 1, "R": .1}, 3000, 8096),
    ("Morone saxatilis", "Striped bass", "Fish", ("Moronidae", "Perciformes", "Actinopteri", "Chordata", "Metazoa"), {"M": .3, "E": .8, "R": .6}, 1200, 34816),
    ("Paralichthys dentatus", "Summer flounder", "Fish", ("Paralichthyidae", "Pleuronectiformes", "Actinopteri", "Chordata", "Metazoa"), {"M": 1, "E": .5, "R": 0}, 1500, 8257),
    ("Pomatomus saltatrix", "Bluefish", "Fish", ("Pomatomidae", "Scombriformes", "Actinopteri", "Chordata", "Metazoa"), {"M": 1, "E": .3, "R": 0}, 2200, 8167),
    ("Micropogonias undulatus", "Atlantic croaker", "Fish", ("Sciaenidae", "Acanthuriformes", "Actinopteri", "Chordata", "Metazoa"), {"M": .7, "E": .8, "R": 0}, 2500, 29154),
    ("Fundulus heteroclitus", "Mummichog", "Fish", ("Fundulidae", "Cyprinodontiformes", "Actinopteri", "Chordata", "Metazoa"), {"M": .1, "E": 1, "R": .5}, 2600, 8078),
    ("Alosa pseudoharengus", "Alewife", "Fish", ("Alosidae", "Clupeiformes", "Actinopteri", "Chordata", "Metazoa"), {"M": .2, "E": .5, "R": 1}, 1800, 34773),
    ("Lepomis macrochirus", "Bluegill", "Fish", ("Centrarchidae", "Centrarchiformes", "Actinopteri", "Chordata", "Metazoa"), {"M": 0, "E": .05, "R": 1}, 2000, 13106),
    ("Tursiops truncatus", "Common bottlenose dolphin", "Mammals", ("Delphinidae", "Artiodactyla", "Mammalia", "Chordata", "Metazoa"), {"M": 1, "E": .3, "R": 0}, 700, 9739),
    ("Phocoena phocoena", "Harbor porpoise", "Mammals", ("Phocoenidae", "Artiodactyla", "Mammalia", "Chordata", "Metazoa"), {"M": .6, "E": 0, "R": 0}, 350, 9742),
    ("Megaptera novaeangliae", "Humpback whale", "Mammals", ("Balaenopteridae", "Artiodactyla", "Mammalia", "Chordata", "Metazoa"), {"M": .4, "E": 0, "R": 0}, 300, 9773),
    ("Branta canadensis", "Canada goose", "Birds", ("Anatidae", "Anseriformes", "Aves", "Chordata", "Metazoa"), {"M": .1, "E": .6, "R": .9}, 500, 8853),
    ("Acartia tonsa", "Copepod", "Crustaceans", ("Acartiidae", "Calanoida", "Hexanauplia", "Arthropoda", "Metazoa"), {"M": .8, "E": 1, "R": .1}, 15000, 136180),
    ("Centropages typicus", "Copepod", "Crustaceans", ("Centropagidae", "Calanoida", "Hexanauplia", "Arthropoda", "Metazoa"), {"M": 1, "E": .2, "R": 0}, 5000, 463189),
    ("Callinectes sapidus", "Blue crab", "Crustaceans", ("Portunidae", "Decapoda", "Malacostraca", "Arthropoda", "Metazoa"), {"M": .3, "E": 1, "R": .2}, 1800, 6763),
    ("Penilia avirostris", "Water flea", "Crustaceans", ("Sididae", "Diplostraca", "Branchiopoda", "Arthropoda", "Metazoa"), {"M": .9, "E": .4, "R": 0}, 2600, 124140),
    ("Crassostrea virginica", "Eastern oyster", "Molluscs", ("Ostreidae", "Ostreida", "Bivalvia", "Mollusca", "Metazoa"), {"M": .2, "E": 1, "R": 0}, 2000, 6565),
    ("Mytilus edulis", "Blue mussel", "Molluscs", ("Mytilidae", "Mytilida", "Bivalvia", "Mollusca", "Metazoa"), {"M": .9, "E": .5, "R": 0}, 1400, 6550),
    ("Aurelia aurita", "Moon jelly", "Cnidarians", ("Ulmaridae", "Semaeostomeae", "Scyphozoa", "Cnidaria", "Metazoa"), {"M": .8, "E": .6, "R": 0}, 1100, 6145),
    ("Mnemiopsis leidyi", "American comb jelly", "Other", ("Bolinopsidae", "Lobata", "Tentaculata", "Ctenophora", "Metazoa"), {"M": .6, "E": 1, "R": 0}, 3500, 27923),
    ("Micromonas pusilla", "Green alga", "Green algae", ("Mamiellaceae", "Mamiellales", "Mamiellophyceae", "Chlorophyta", "Viridiplantae"), {"M": 1, "E": .7, "R": .2}, 4000, 38833),
    ("Bathycoccus prasinos", "Green alga", "Green algae", ("Bathycoccaceae", "Mamiellales", "Mamiellophyceae", "Chlorophyta", "Viridiplantae"), {"M": 1, "E": .4, "R": 0}, 3200, 41875),
    ("Skeletonema costatum", "Diatom", "Diatoms", ("Skeletonemataceae", "Thalassiosirales", "Mediophyceae", "Bacillariophyta", None), {"M": .7, "E": 1, "R": .3}, 5200, 2843),
    ("Thalassiosira pseudonana", "Diatom", "Diatoms", ("Thalassiosiraceae", "Thalassiosirales", "Mediophyceae", "Bacillariophyta", None), {"M": .8, "E": .6, "R": .2}, 2400, 35128),
]
# records Wilderlab assigns above species level (not shown in species views)
HIGHER = [("Acartia", "genus", "Crustaceans", "Copepod genus"), ("Alosa", "genus", "Fish", "River herrings"),
          ("Clupeidae", "family", "Fish", "Herrings"), ("Calanoida", "order", "Crustaceans", "Calanoid copepods")]

JOBS = [
    {"JobID": "900301", "SubmissionDate": "2026-04-24", "ContactName": "Demo Analyst", "ContactEmail": "analyst@example.org",
     "PurchaseOrder": "PO-DEMO-1", "JobReference": "Coastal bays spring survey (demo)", "JobNotes": "Synthetic demo job",
     "AssayPanel": "Demo multi-marker panel (CI, RV, GD, BX)", "MakeDataPublic": "No", "PassCode": "DEMO-PASS-0001",
     "JobStatus": "Complete", "ResultsLink": "https://example.org/results/demo-900301", "InvoiceNo": "INV-DEMO-1",
     "date": "2026-04-16", "reps": "AB", "sites": ["WLD1", "WLD2", "WLD3", "WLD4", "WLD5", "WLD6", "WLD7"]},
    {"JobID": "900302", "SubmissionDate": "2026-09-15", "ContactName": "Demo Analyst", "ContactEmail": "analyst@example.org",
     "PurchaseOrder": "PO-DEMO-2", "JobReference": "Coastal bays late-summer survey (demo)", "JobNotes": "Synthetic demo job; passive samplers at WLD2 and WLD7",
     "AssayPanel": "Demo multi-marker panel (CI, RV, GD, BX)", "MakeDataPublic": "No", "PassCode": "DEMO-PASS-0002",
     "JobStatus": "Complete", "ResultsLink": "https://example.org/results/demo-900302", "InvoiceNo": "INV-DEMO-2",
     "date": "2026-09-03", "reps": "AB", "sites": ["WLD1", "WLD2", "WLD3", "WLD5", "WLD6", "WLD7"]},
]
JOB_COLS = ["JobID", "SubmissionDate", "ContactName", "ContactEmail", "PurchaseOrder", "JobReference", "JobNotes",
            "NumberOfSamples", "AssayPanel", "MakeDataPublic", "PassCode", "JobStatus", "ResultsLink", "InvoiceNo"]
SAMPLE_COLS = ["SID", "JobID", "UID", "CollectionDate", "CollectedBy", "ClientSampleID", "Latitude", "Longitude",
               "VolumeFilteredML", "DeploymentDuration", "EnvironmentType", "TICI", "TICINoSeqs", "TICIQuantile",
               "TICIVersion", "ClientNotes", "AccountName", "MakeDataPublic", "Report"]


def taxa_rows():
    """TaxID, ParentTaxID, Rank, Name, CommonName, Group, MaoriName — species + their parents."""
    rows, ids = [], {}

    def node(name, rank, parent, group="", common="", tid=None):
        if name in ids:
            return ids[name]
        tid = tid or (91000000 + len(ids))
        ids[name] = tid
        rows.append({"TaxID": tid, "ParentTaxID": parent if parent is not None else tid, "Rank": rank, "Name": name,
                     "CommonName": common, "Group": group, "MaoriName": ""})
        return tid

    root = node("root", "no rank", None)
    euk = node("Eukaryota", "superkingdom", root)
    stram = node("Stramenopiles", "clade", euk)          # non-standard rank: skipped in lineages
    for sp, common, group, (fam, order, cls, phy, kng), _aff, _b, tid in SPECIES:
        k = node(kng, "kingdom", euk) if kng else stram
        p = node(phy, "phylum", k)
        c = node(cls, "class", p)
        o = node(order, "order", c)
        f = node(fam, "family", o, group)
        g = node(sp.split()[0], "genus", f, group)
        node(sp, "species", g, group, common, tid)
    for name, rank, group, common in HIGHER:
        if name not in ids:
            par = {"Clupeidae": ids["Clupeiformes"], "Alosa": ids["Alosidae"], "Calanoida": ids["Hexanauplia"]}.get(name, euk)
            node(name, rank, par, group, common)
    return rows, ids


# ---------------------------------------------------------------- public (Explore) demo
# A few invented public samples in the layout of wilderlab.co/explore: a catalog (the
# map's marker list) and one HTML report per sample / batch, with the same htmlwidget
# JSON structure as the real reports (sample information, taxon table, TICI) but no
# libraries or photos — just some filler so ranged reads have something to skip.
PUBLIC_SITES = [  # kind, id, lat, lon, analysis, reps, reference, env, habitat, amount, date
    ("S", "690101", 38.7012, -75.0861, "Comprehensive", 1, "", "Marine", "M", "1000 mL", "2026-05-20"),
    ("S", "690102", 38.6355, -75.1702, "Comprehensive", 1, "", "Estuary", "E", "750 mL", "2026-05-20"),
    ("S", "690103", 38.5598, -75.2304, "Basic", 1, "", "River/Stream", "R", "500 mL", "2026-06-02"),
    ("B", "77901", 38.4807, -75.1066, "Comprehensive", 3, "Demo Bay north shore", "Estuary", "E", "2L", "2026-06-11"),
    ("B", "77902", 38.3952, -75.0612, "Comprehensive", 6, "Demo inlet gold standard", "Marine", "M", "6L", "2026-07-08"),
]


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _dt_json(headers_html, cols, title=None):
    opts = {"searching": True, "paging": False, "ordering": False, "info": False, "dom": "Bftip"}
    if title:
        opts["buttons"] = [{"extend": "collection", "buttons": [{"extend": "csv", "title": title}]}]
    return json.dumps({"x": {"style": "bootstrap5", "filter": "none", "vertical": False, "data": cols,
                             "container": "<table>\n  <thead>\n" + headers_html + "  </thead>\n</table>",
                             "options": opts}, "evals": [], "jsHooks": []})


def fake_public_report(kind, sid, lat, lon, env, panel, date, amount, taxa_rows, reps=None, reference="",
                       tici=None, filler=200_000, job_number="616001"):
    """HTML shaped like a Wilderlab public report. taxa_rows: [(name, common, group, rank, {sample: count})]."""
    filler_img = '<p><img src="data:image/jpeg;base64,' + ("A" * filler) + '"></p>\n'
    head = ('<html><head>\n<meta charset="utf-8">\n<title>Wilderlab eDNA ' + ("Batch" if kind == "B" else "Sample") +
            ' Report</title>\n<script>/* libraries */' + ("x" * (filler // 2)) + '</script>\n</head>\n<body>\n')
    if kind == "B":
        info = ('<div id="job-information" class="section level3">\n<h3>Job Information</h3>\n<div>\n<div style="max-width:500px;">\n'
                f'<p><strong>Job number:</strong> {job_number}<br />\n<strong>Collected on:</strong> {date}<br />\n'
                f'<strong>Environment type:</strong> {_esc(env)}<br />\n<strong>Co-ordinates:</strong> {lat}, {lon}<br />\n'
                f'<strong>Assay panel:</strong>\n<a href="https://www.wilderlab.co/analysis-options" target="_blank">{_esc(panel)}</a></p>\n'
                '</div>\n</div>\n</div>\n')
        cols = [[r for r in reps], [reference] * len(reps), [amount] * len(reps), ["0.5 m"] * len(reps)]
        info += ('<div id="sample-information" class="section level3">\n<h3>Sample Information</h3>\n'
                 '<div class="datatables html-widget html-fill-item" id="htmlwidget-si"></div>\n'
                 '<script type="application/json" data-for="htmlwidget-si">' +
                 _dt_json("    <tr>\n      <th>Sample number</th>\n      <th>Reference</th>\n      <th>Sample amount</th>\n"
                          "      <th>Sampling depth</th>\n    </tr>\n", cols) + '</script>\n</div>\n')
        hdr = ('    <tr>\n      <th rowspan="2">Scientific name</th>\n      <th rowspan="2">Common name</th>\n'
               '      <th rowspan="2">Group</th>\n      <th rowspan="2">Rank</th>\n'
               f'      <th colspan="{len(reps)}" style="text-align: center;">Sequence count</th>\n    </tr>\n    <tr>\n' +
               "".join(f"      <th>{r}</th>\n" for r in reps) + "    </tr>\n")
        tcols = [[t[0] for t in taxa_rows], [t[1] for t in taxa_rows], [t[2] for t in taxa_rows], [t[3] for t in taxa_rows]]
        tcols += [[t[4].get(r, 0) for t in taxa_rows] for r in reps]
    else:
        info = ('<div id="sample-information" class="section level3">\n<h3>Sample Information</h3>\n<div>\n<div style="max-width:500px;">\n'
                f'<p><strong>Sample number:</strong> {sid}<br />\n<strong>Collected on:</strong> {date}<br />\n'
                f'<strong>Reference:</strong> {_esc(reference or "Demo site " + sid)}<br />\n<strong>Environment type:</strong> {_esc(env)}<br />\n'
                f'<strong>Co-ordinates:</strong> {lat}, {lon}<br />\n<strong>Sample amount:</strong> {amount}<br />\n'
                f'<a></a> <strong>Assay panel:</strong>\n<a href="https://www.wilderlab.co/directions#assays" target="_blank">{_esc(panel)}</a></p>\n'
                '</div>\n</div>\n</div>\n<div id="additional-information" class="section level3">\n<h3>Additional Information</h3>\n'
                '<p>There is currently no additional information associated with this\nsample.</p>\n</div>\n')
        hdr = ("    <tr>\n      <th>Scientific name</th>\n      <th>Common name</th>\n      <th>Group</th>\n"
               "      <th>Rank</th>\n      <th>Sequence count</th>\n    </tr>\n")
        tcols = [[t[0] for t in taxa_rows], [t[1] for t in taxa_rows], [t[2] for t in taxa_rows], [t[3] for t in taxa_rows],
                 [sum(t[4].values()) for t in taxa_rows]]
    body = (info + '<div id="featured-species" class="section level3">\n<h3>Featured Species</h3>\n' + filler_img * 3 + '</div>\n' +
            '<div id="taxon-results" class="section level3">\n<h3>Taxon Results</h3>\n<div class="mediumbig">\n'
            '<div class="datatables html-widget html-fill-item" id="htmlwidget-tx"></div>\n'
            '<script type="application/json" data-for="htmlwidget-tx">' + _dt_json(hdr, tcols, f"{sid}_taxon_results") +
            '</script>\n</div>\n</div>\n<div id="wheel-of-life" class="section level3">\n<h3>Wheel of Life</h3>\n' + filler_img + '</div>\n')
    if tici:
        h = ["Sample number", "TICI version", "TICI score", "TICI rating", "TICI quantile", "TICI nseqs", "TICI reliability"]
        cols = [[row[i] for row in tici] for i in range(len(h))]
        body += ('<div id="indicators" class="section level3">\n<h3>Indicators</h3>\n'
                 '<div class="datatables html-widget html-fill-item" id="TICITable"></div>\n'
                 '<script type="application/json" data-for="TICITable">' +
                 _dt_json("    <tr>\n" + "".join(f"      <th>{x}</th>\n" for x in h) + "    </tr>\n", cols) + '</script>\n</div>\n')
    body += '<div id="user-guide" class="section level3">\n<h3>User Guide</h3>\n' + filler_img + '</div>\n</body>\n</html>\n'
    return head + body


def write_public_demo(rnd):
    out = OUT / "public"
    (out / "reports").mkdir(parents=True, exist_ok=True)
    for old in (out / "reports").glob("*.html"):
        old.unlink()
    rows, panels = [], {"Comprehensive": "Comprehensive marine panel (demo)", "Basic": "Basic panel (demo)"}
    uid = 760001
    for kind, sid, lat, lon, analysis, nrep, ref, env, hab, amount, date in PUBLIC_SITES:
        key = "%016x" % rnd.getrandbits(64)
        reps = [str(uid + i) for i in range(nrep)] if kind == "B" else [sid]
        if kind == "B":
            uid += nrep
        taxa = []
        for sp, common, group, _lin, aff, base, _tid in SPECIES:
            a = aff.get(hab, 0)
            if a <= 0 or rnd.random() > 0.3 + 0.6 * a:
                continue
            counts = {r: int(base * a * rnd.lognormvariate(0, 0.5)) for r in reps if rnd.random() < 0.85}
            counts = {r: n for r, n in counts.items() if n >= 5}
            if counts:
                taxa.append((sp, common, group, "Species", counts))
        taxa.append(("Acartia", "Copepod genus", "Crustaceans", "Genus", {r: rnd.randint(20, 300) for r in reps}))
        taxa.sort(key=lambda t: -sum(t[4].values()))
        tici = None
        if hab == "R":
            tici = [[sid, "Riverine V1", round(rnd.uniform(90, 115), 1), "Good", 0.61, 140, "High"]]
        html = fake_public_report(kind, sid, lat, lon, env, panels[analysis] if analysis in panels else analysis,
                                  date, amount, taxa, reps if kind == "B" else None, ref, tici, filler=12_000)
        (out / "reports" / f"{key}.html").write_text(html, encoding="utf-8")
        rows.append([kind, sid, lat, lon, analysis, nrep, key, ref, 0 if nrep == 6 else 1])
    an = sorted({r[4] for r in rows})
    for r in rows:
        r[4] = an.index(r[4])
    cat = {"source": "synthetic demo (examples/make_wilderlab_demo.py)", "capturedAt": "2026-10-30T00:00:00Z",
           "analyses": an, "rows": rows}
    (out / "catalog_export.json").write_text(json.dumps(cat, indent=1), encoding="utf-8")
    return len(rows)


def main():
    rnd = random.Random(SEED)
    api = OUT / "api"
    api.mkdir(parents=True, exist_ok=True)
    taxa, ids = taxa_rows()
    site = {s[0]: s for s in SITES}
    samples, records, jobs_out = [], {}, []
    uid, sid, hid = 640101, 77001, 1
    for j in JOBS:
        mon = j["date"][5:7] + j["date"][8:10]
        js = []
        for st in j["sites"]:
            _n, lat, lon, env, hab = site[st]
            for rep in j["reps"]:
                passive = j["JobID"] == "900302" and st in ("WLD2", "WLD7") and rep == "A"
                js.append({"st": st, "hab": hab, "ClientSampleID": f"{st}-{rep}-{mon}", "Latitude": lat, "Longitude": lon, "EnvironmentType": env,
                           "VolumeFilteredML": "" if passive else str(rnd.choice([500, 750, 1000])),
                           "DeploymentDuration": "24" if passive else "", "ClientNotes": "passive sampler" if passive else ""})
        # a field blank per job (same ClientSampleID in both jobs -> disambiguated by UID)
        js.append({"st": None, "hab": None, "ClientSampleID": "FB-01", "Latitude": "", "Longitude": "",
                   "EnvironmentType": "Control", "VolumeFilteredML": "1000", "DeploymentDuration": "",
                   "ClientNotes": "field blank (filtered DI water)"})
        if j["JobID"] == "900302":   # a sample submitted without coordinates
            js.append({"st": "WLD4", "hab": "M", "ClientSampleID": "WLD4-A-" + mon, "Latitude": "", "Longitude": "",
                       "EnvironmentType": "Marine", "VolumeFilteredML": "1000", "DeploymentDuration": "",
                       "ClientNotes": "GPS not recorded"})
        recs = []
        d0, m0, y0 = j["date"][8:10], j["date"][5:7], j["date"][:4]
        for s in js:
            row = {"SID": sid, "JobID": j["JobID"], "UID": uid, "CollectionDate": f"{d0}/{m0}/{y0}",
                   "CollectedBy": "Demo Field Team", "ClientSampleID": s["ClientSampleID"], "Latitude": s["Latitude"],
                   "Longitude": s["Longitude"], "VolumeFilteredML": s["VolumeFilteredML"],
                   "DeploymentDuration": s["DeploymentDuration"], "EnvironmentType": s["EnvironmentType"],
                   "TICI": "", "TICINoSeqs": "", "TICIQuantile": "", "TICIVersion": "",
                   "ClientNotes": s["ClientNotes"], "AccountName": ACCOUNT, "MakeDataPublic": "No",
                   "Report": f"https://example.org/report/{uid}.pdf"}
            if s["hab"] == "R":       # Wilderlab's river-health index only for freshwater samples
                tici = round(rnd.uniform(88, 112), 1)
                row.update({"TICI": tici, "TICINoSeqs": rnd.randint(40, 120), "TICIQuantile": rnd.choice(["Good", "Average", "Poor"]),
                            "TICIVersion": "demo-1.0"})
            samples.append(row)
            if s["hab"] is None:      # blank: a few stray reads
                for sp in rnd.sample(SPECIES, 2):
                    recs.append({"HID": hid, "UID": uid, "TaxID": sp[6], "Rank": "species", "Name": sp[0],
                                 "CommonName": sp[1], "Group": sp[2], "Count": rnd.randint(2, 25)})
                    hid += 1
            else:
                season = 1.25 if j["JobID"] == "900302" else 1.0
                for sp, common, group, _lin, aff, base, tid in SPECIES:
                    a = aff.get(s["hab"], 0)
                    if a <= 0 or rnd.random() > 0.25 + 0.7 * a:
                        continue
                    n = int(base * a * season * rnd.lognormvariate(0, 0.6) * (0.5 if s["DeploymentDuration"] else 1))
                    if n < 5:
                        continue
                    recs.append({"HID": hid, "UID": uid, "TaxID": tid, "Rank": "species", "Name": sp,
                                 "CommonName": common, "Group": group, "Count": n})
                    hid += 1
                for name, rank, group, common in HIGHER:
                    if rnd.random() < 0.5:
                        recs.append({"HID": hid, "UID": uid, "TaxID": ids[name], "Rank": rank, "Name": name,
                                     "CommonName": common, "Group": group, "Count": rnd.randint(10, 400)})
                        hid += 1
            uid += 1
            sid += 1
        records[j["JobID"]] = recs
        jr = {k: j.get(k, "") for k in JOB_COLS}
        jr["NumberOfSamples"] = len(js)
        jobs_out.append(jr)

    def write(name, rows, cols):
        with open(api / name, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols, quoting=csv.QUOTE_NONNUMERIC, lineterminator="\n")
            w.writeheader()
            for r in rows:
                w.writerow({c: r.get(c, "") for c in cols})

    write("jobs.csv", jobs_out, JOB_COLS)
    write("samples.csv", samples, SAMPLE_COLS)
    write("taxa.csv", taxa, ["TaxID", "ParentTaxID", "Rank", "Name", "CommonName", "Group", "MaoriName"])
    for jid, recs in records.items():
        write(f"records_{jid}.csv", recs, ["HID", "UID", "TaxID", "Rank", "Name", "CommonName", "Group", "Count"])

    defaults = {
        "_about": "FAIRe values the Wilderlab API doesn't carry, for the synthetic demo project (see wilder_client.py faire-defaults).",
        "project": {"project_name": "Wilderlab API demo: coastal bays (synthetic)", "institution": "Example Institute (synthetic)",
                    "study_factor": "estuarine to marine gradient; spring vs late summer",
                    "license": "https://creativecommons.org/publicdomain/zero/1.0/", "rightsHolder": "Example Institute",
                    "accessRights": "No Rights Reserved", "expedition_id": "DEMO-2026",
                    "target_gene": "12S rRNA | 16S rRNA | COI | 18S rRNA", "platform": "ILLUMINA"},
        "sample": {"geo_loc_name": "USA: Mid-Atlantic coastal bays (synthetic demo)",
                   "samp_collect_method": "surface grab sample filtered on site", "samp_collect_device": "syringe and enclosed filter capsule",
                   "samp_store_sol": "none", "samp_store_temp": "-20", "filter_material": "polyethersulfone",
                   "size_frac": "5 µm", "env_local_scale": "coastal water body [ENVO:02000049]", "habitat_natural_artificial_0_1": "0"},
        "experimentRun": {},
        "environment_map": {},
    }
    (OUT / "faire_defaults.json").write_text(json.dumps(defaults, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    # per-sample values: station names + depth / water column / temperature / salinity for the spring job
    ov = []
    for s in samples:
        cid = s["ClientSampleID"]
        if cid.startswith("FB"):
            continue
        st = cid.split("-")[0]
        r = {"samp_name": cid, "station_id": st}
        if s["JobID"] == "900301":
            hab = site[st][4]
            depth = {"M": 12, "E": 3, "R": 1.5}[hab]
            r.update({"minimumDepthInMeters": 0.5, "maximumDepthInMeters": 0.5,
                      "tot_depth_water_col": round(depth * rnd.uniform(.8, 1.2), 1),
                      "temp": round({"M": 12.5, "E": 14.0, "R": 15.5}[hab] + rnd.uniform(-1, 1), 1),
                      "salinity": round({"M": 31.5, "E": 24.0, "R": 0.4}[hab] + rnd.uniform(-1.5, 1.5) * (hab != "R"), 1)})
        ov.append(r)
    cols = ["samp_name", "station_id", "minimumDepthInMeters", "maximumDepthInMeters", "tot_depth_water_col", "temp", "salinity"]
    with open(OUT / "sample_overrides.tsv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for r in ov:
            w.writerow({c: r.get(c, "") for c in cols})
    n = sum(len(v) for v in records.values())
    print(f"wrote {api}: {len(jobs_out)} jobs, {len(samples)} samples, {len(taxa)} taxa, {n} records")
    npub = write_public_demo(random.Random(SEED + 1))
    print(f"wrote {OUT / 'public'}: {npub} public samples/batches (catalog_export.json + reports/)")


if __name__ == "__main__":
    main()
