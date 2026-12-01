"""Station-row compaction (_compact_station_rows): the per-row speciesDist /
sampleHits / groupDist arrays are dropped only when the template can rebuild them
exactly from taxa[].perSample. Synthetic data only."""
import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import build_mbon_html as B  # noqa: E402


def _run(dist_override=None):
    taxa = [
        {"species": "Synthia alpha", "group": "Fish", "perSample": {"S1": 10, "S2": 5, "S3": 0}},
        {"species": "Synthia beta", "group": "Fish", "perSample": {"S2": 7}},
        {"species": "Fakeus gamma", "group": "Algae", "perSample": {"S1": 3}},
    ]
    sample_meta = {"S1": {}, "S2": {}, "S3": {}}
    rows = []
    for t in taxa:
        dist = [{"sample": s, "reads": t["perSample"][s]} for s in sample_meta if t["perSample"].get(s, 0) > 0]
        rows.append({"rank": 1, "species": t["species"], "group": t["group"], "target": "",
                     "reads": sum(d["reads"] for d in dist), "percent": 33.333333333,
                     "speciesDist": dist, "sampleHits": [d["sample"] for d in dist], "groupDist": []})
    if dist_override:
        rows[0]["speciesDist"] = dist_override
    return {"id": "syn", "taxa": taxa, "stations": [{"name": "St1", "sampleMeta": sample_meta, "rows": rows}]}


def test_rows_are_compacted():
    out = B._compact_station_rows({"runs": [_run()]})
    r = out["runs"][0]
    assert r["rowsCompact"] == 1
    for rw in r["stations"][0]["rows"]:
        assert not {"speciesDist", "sampleHits", "groupDist"} & set(rw)
        assert rw["percent"] == 33.3333


def test_not_derivable_rows_are_kept():
    # reads that disagree with taxa.perSample cannot be rebuilt -> keep the run in full
    run = _run(dist_override=[{"sample": "S1", "reads": 999}])
    out = B._compact_station_rows({"runs": [copy.deepcopy(run)]})
    assert "rowsCompact" not in out["runs"][0]
    assert out["runs"][0]["stations"][0]["rows"][0]["speciesDist"] == [{"sample": "S1", "reads": 999}]
    # sample order that differs from sampleMeta order is not rebuilt either
    run = _run(dist_override=[{"sample": "S2", "reads": 5}, {"sample": "S1", "reads": 10}])
    assert "rowsCompact" not in B._compact_station_rows({"runs": [run]})["runs"][0]


def test_full_rows_flag(monkeypatch):
    monkeypatch.setattr(B, "FULL_ROWS", True)
    out = B._compact_station_rows({"runs": [_run()]})
    assert "speciesDist" in out["runs"][0]["stations"][0]["rows"][0]
