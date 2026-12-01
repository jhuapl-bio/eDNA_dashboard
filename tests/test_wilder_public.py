"""Public Wilderlab Explore samples: catalog, report parsing, ranged fetch, conversion,
pull and keyless bridge routes. All offline on SYNTHETIC reports shaped like the real
ones (examples/make_wilderlab_demo.py: fake_public_report); no Wilderlab data."""
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples"))

import wilder_client as wc  # noqa: E402
from make_wilderlab_demo import fake_public_report  # noqa: E402

TAXA = [("Anguilla dieffenbachii", "Tuna; k&umacr;wharuwharu,<br>Longfin eel", "Fish", "Species", {"1001": 500, "1002": 120}),
        ("Tubifex tubifex", "Sludge worm", "Worms", "Species", {"1001": 80}),
        ("Deleatidium", "Mayfly genus", "Insects", "Genus", {"1002": 30})]


def single(filler=50_000):
    return fake_public_report("S", "532001", -41.2, 174.7, "River/Stream", "Comprehensive freshwater panel (NZ)",
                              "2025-03-11", "750 mL", [(a, b, c, d, {"532001": sum(e.values())}) for a, b, c, d, e in TAXA],
                              reference="Demo Stream", tici=[["532001", "Riverine V1", 117.2, "Excellent", 0.79, 268, "High"]],
                              filler=filler)


def batch(filler=50_000):
    return fake_public_report("B", "74001", -39.46, 176.69, "River/Stream", "Comprehensive freshwater panel (NZ)",
                              "2026-10-14", "6L", TAXA, reps=["1001", "1002"], reference="Demo Creek", filler=filler)


@pytest.fixture()
def catalog():
    return wc.normalize_public_catalog({"analyses": ["Comprehensive", "Basic"], "rows": [
        ["S", "532001", -41.2, 174.7, 0, 1, "aaaaaaaaaaaaaaa1", "", 1],
        ["B", "74001", -39.46, 176.69, 0, 2, "bbbbbbbbbbbbbbb2", "Demo Creek", 0],
        ["S", "573365", -13.8, 188.22, 1, 1, "ccccccccccccccc3", "", 1]]})


def test_catalog_normalise_and_roundtrip(catalog, tmp_path):
    s = {e["id"]: e for e in catalog["samples"]}
    assert s["74001"]["kind"] == "batch" and s["74001"]["gold"] is True       # white marker = gold standard
    assert s["532001"]["gold"] is False and s["532001"]["analysis"] == "Comprehensive"
    assert s["573365"]["lon"] == pytest.approx(-171.78)                        # 188.22 -> -180..180
    p = wc.save_public_catalog(catalog, tmp_path / "c.json")
    again = wc.load_public_catalog(p)
    assert again["samples"] == catalog["samples"]
    assert json.loads(p.read_text())["fields"] == wc.PUBLIC_FIELDS


def test_resolve_and_search(catalog):
    got = wc.resolve_public(catalog, ["532001", "B74001",
                                      "https://s3.ap-southeast-2.amazonaws.com/wilderlab.openwaters/reports/ccccccccccccccc3.html"])
    assert [e["id"] for e in got] == ["532001", "74001", "573365"]
    with pytest.raises(wc.WilderError):
        wc.resolve_public(catalog, ["999999"])
    near = wc.search_public(catalog, near=(-41.21, 174.71), km=5)
    assert [e["id"] for e in near] == ["532001"]
    assert [e["id"] for e in wc.search_public(catalog, bbox=(-15, 170, -10, -170))] == ["573365"]   # across 180°
    assert [e["id"] for e in wc.search_public(catalog, gold=True)] == ["74001"]


def test_parse_single_and_batch():
    r = wc.parse_public_report(single())
    assert r["kind"] == "sample" and r["info"]["Collected on"] == "2025-03-11" and r["info"]["Reference"] == "Demo Stream"
    assert r["taxa"]["samples"] == [""] and r["taxa"]["rows"][0]["counts"] == {"": 620}
    assert r["taxa"]["rows"][0]["common"] == "Tuna; kūwharuwharu, / Longfin eel"     # entities + <br>
    assert r["tici"][0]["TICI score"] == 117.2
    b = wc.parse_public_report(batch())
    assert b["kind"] == "batch" and b["info"]["Job number"] == "616001"
    assert b["taxa"]["samples"] == ["1001", "1002"] and [x["Sampling depth"] for x in b["samples"]] == ["0.5 m"] * 2
    assert b["taxa"]["rows"][2] == {"name": "Deleatidium", "common": "Mayfly genus", "group": "Insects", "rank": "genus",
                                    "counts": {"1002": 30}}
    # a tail without the sample information is incomplete
    t = single()
    assert not wc.public_report_complete(wc.parse_public_report(t[t.index('<div id="taxon-results"'):]))


class _RangeServer:
    """Serves files with HEAD + single byte ranges, like S3 (and counts bytes sent)."""

    def __init__(self, files):
        self.files, self.sent, srv = files, [], self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _body(self):
                return srv.files.get(self.path.rsplit("/", 1)[-1])

            def do_HEAD(self):
                b = self._body()
                self.send_response(200 if b else 404)
                self.send_header("Content-Length", str(len(b or b"")))
                self.end_headers()

            def do_GET(self):
                b = self._body()
                if b is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                rng = self.headers.get("Range")
                if rng:
                    a, z = rng.split("=")[1].split("-")
                    part = b[int(a): int(z) + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {a}-{z}/{len(b)}")
                else:
                    part = b
                    self.send_response(200)
                self.send_header("Content-Length", str(len(part)))
                self.end_headers()
                self.wfile.write(part)
                srv.sent.append(len(part))

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}/reports/"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def test_ranged_fetch_reads_only_the_tail(tmp_path):
    big = single(filler=400_000).encode()
    srv = _RangeServer({"aaaaaaaaaaaaaaa1.html": big})
    try:
        pr = wc.PublicReports(base=srv.base, cache_dir=tmp_path, chunk=200_000)
        rep = pr.get("aaaaaaaaaaaaaaa1")
        assert rep["info"]["Sample number"] == "532001" and len(rep["taxa"]["rows"]) == 3
        assert sum(srv.sent) < len(big) and rep["bytesRead"] == sum(srv.sent)
        n = len(srv.sent)
        again = pr.get("aaaaaaaaaaaaaaa1")             # cached: no new requests
        assert again["cached"] and len(srv.sent) == n
        with pytest.raises(wc.WilderError):
            pr.get("not-a-key")
    finally:
        srv.close()


def test_public_tables_and_faire(catalog):
    ents = wc.resolve_public(catalog, ["532001", "B74001"])
    reps = {"aaaaaaaaaaaaaaa1": wc.parse_public_report(single()), "bbbbbbbbbbbbbbb2": wc.parse_public_report(batch())}
    job, samples, records = wc.public_tables(ents, reps)
    assert [s["UID"] for s in samples] == ["532001", "1001", "1002"]
    b1 = samples[1]
    assert b1["Batch"] == "74001" and b1["JobNumber"] == "616001" and b1["VolumeFilteredML"] == "6000" and b1["Reference"] == "Demo Creek"
    assert {r["UID"] for r in records} == {"532001", "1001", "1002"} and job["JobID"] == "public"
    P = wc.public_payload(ents, reps, None, "nz-public")
    rows = {r["samp_name"]: r for r in P["faire"]["sample"]}
    assert rows["1001"]["minimumDepthInMeters"] == "0.5" and rows["1001"]["station_id"] == "Demo Creek"
    assert rows["532001"]["assay_name"] == "Comprehensive freshwater panel (NZ)" and "river" in rows["532001"]["env_broad_scale"]
    assert rows["532001"]["tici"] == "117.2" and rows["1001"]["wilderlab_report_url"].endswith("bbbbbbbbbbbbbbb2.html")


def test_pull_public_merges_and_builds(catalog, tmp_path):
    srv = _RangeServer({"aaaaaaaaaaaaaaa1.html": single().encode(), "bbbbbbbbbbbbbbb2.html": batch().encode()})
    try:
        pr = wc.PublicReports(base=srv.base, cache_dir=tmp_path / "cache")
        dest, man = tmp_path / "projects", tmp_path / "projects" / "report_manifest.xlsx"
        s1 = wc.pull_public(wc.resolve_public(catalog, ["532001"]), pr, "NZpub", dest, manifest=man)
        assert len(s1["samples"]) == 1 and s1["manifestAdded"] == 1
        s2 = wc.pull_public(wc.resolve_public(catalog, ["B74001"]), pr, "NZpub", dest, manifest=man)
        assert sorted(s["UID"] for s in s2["samples"]) == ["1001", "1002", "532001"] and s2["manifestAdded"] == 2
        assert (dest / "NZpub" / "wilder" / "WLMpublic_api.xlsx").is_file()
    finally:
        srv.close()
    B = pytest.importorskip("build_mbon_html")
    B.MANIFEST, B.DATA_PROJECTS = man, dest
    runs = B.load_manifest_runs(man)
    assert len(runs) == 1 and len(runs[0]["stations"]) == 2 and len(runs[0]["samples"]) == 3
    assert runs[0]["meta"]["Source"].startswith("Wilderlab Explore public") and "CC BY-NC" in runs[0]["meta"]["License"]
    assert "public:bbbbbbbbbbbbbbb2" in runs[0]["wilder"]["jobs"]


def _get(url, data=None, headers=None, method=None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def test_bridge_public_routes_need_no_token(catalog, tmp_path):
    srv = _RangeServer({"aaaaaaaaaaaaaaa1.html": single().encode(), "bbbbbbbbbbbbbbb2.html": batch().encode()})
    cat_path = wc.save_public_catalog(catalog, tmp_path / "cat.json")
    api = wc.BridgeAPI(wc.WilderClient(None, cache_dir=None), tmp_path / "p", token="secret-token",
                       public_catalog_path=cat_path, public_reports=wc.PublicReports(base=srv.base, cache_dir=None))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), wc.make_handler(api))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}/api/wilderlab"
    H = {"Origin": "null"}
    try:
        st, h = _get(base + "/health", headers=H)
        assert h["tokenRequired"] and h["public"]["samples"] == 3
        st, c = _get(base + "/public/catalog", headers=H)
        assert st == 200 and len(c["rows"]) == 3 and "CC BY-NC" in c["license"]
        st, r = _get(base + "/public/reports/B74001", headers=H)
        assert st == 200 and r["report"]["kind"] == "batch"
        st, j = _get(base + "/jobs", headers=H)
        assert st == 401                                     # private API data still needs the token
        st, j = _get(base + "/imports", json.dumps({"public": ["532001", "B74001"], "project": "x"}).encode(),
                     dict(H, **{"Content-Type": "application/json"}), "POST")
        assert st == 202
        jid = j["job"]["id"]
        import time
        for _ in range(100):
            st, s = _get(base + f"/imports/{jid}", headers=H)
            if s["job"]["state"] != "running" and s["job"]["state"] != "queued":
                break
            time.sleep(0.05)
        assert s["job"]["state"] == "done", s
        st, res = _get(base + f"/imports/{jid}/result", headers=H)
        assert st == 200 and len(res["result"]["samples"]) == 3 and res["result"]["public"]
        # saving to disk is not allowed without the token
        st, j = _get(base + "/imports", json.dumps({"public": ["532001"], "save": True}).encode(),
                     dict(H, **{"Content-Type": "application/json"}), "POST")
        assert st == 401
    finally:
        httpd.shutdown()
        srv.close()


def test_cli_public_demo(capsys):
    assert wc.main(["--demo", "public", "search"]) == 0
    out = capsys.readouterr().out
    assert "5 hit(s)" in out and "B77902" in out
    assert wc.main(["--demo", "public", "show", "690103"]) == 0
    assert "Collected on: 2026-06-02" in capsys.readouterr().out
    assert wc.main(["public", "snippet"]) == 0
    assert "addAwesomeMarkers" in capsys.readouterr().out


def test_quick_mode_reads_less_and_upgrades(tmp_path):
    big = single(filler=400_000).encode()
    srv = _RangeServer({"aaaaaaaaaaaaaaa1.html": big})
    try:
        pr = wc.PublicReports(base=srv.base, cache_dir=tmp_path, chunk=150_000)
        q = pr.get("aaaaaaaaaaaaaaa1", quick=True)
        assert q["partial"] and q["taxa"]["rows"] and not q["info"]
        n_quick = sum(srv.sent)
        full = pr.get("aaaaaaaaaaaaaaa1")              # partial cache entry -> read again, completely
        assert not full["partial"] and full["info"]["Collected on"] == "2025-03-11"
        assert n_quick < full["bytesRead"]
        assert pr.get("aaaaaaaaaaaaaaa1", quick=True)["cached"]
    finally:
        srv.close()


def test_unlabelled_panel_line_after_coordinates():
    html = ('<div id="job-information" class="section level3">\n<h3>Job Information</h3>\n<div>\n<div>\n'
            '<p><strong>Job number:</strong> 606362<br />\n<strong>Collected on:</strong> 2024-04-10<br />\n'
            '<strong>Environment type:</strong> Estuary<br />\n<strong>Co-ordinates:</strong> -30.200747, 153.155283<br />\n'
            'Other</p>\n</div>\n</div>\n</div>\n')
    r = wc.parse_public_report(html)
    assert r["info"]["Co-ordinates"] == "-30.200747, 153.155283" and r["info"]["Assay panel"] == "Other"


def test_prefetch_and_mirror_for_static_site(catalog, tmp_path):
    import io
    srv = _RangeServer({"aaaaaaaaaaaaaaa1.html": single().encode(), "bbbbbbbbbbbbbbb2.html": batch().encode()})
    try:
        pr = wc.PublicReports(base=srv.base, cache_dir=tmp_path / "cache")
        st = wc.prefetch_public(catalog, pr, workers=2, out=io.StringIO())
        assert (st["fetched"], st["failed"], st["aborted"]) == (2, 1, False)     # ccc…3 isn't served
        failed = json.loads((tmp_path / "cache" / "public" / "_failed.json").read_text())
        assert list(failed) == ["ccccccccccccccc3"]
        st2 = wc.prefetch_public(catalog, pr, workers=2, out=io.StringIO())       # cached + recently failed: nothing to do
        assert (st2["missing"], st2["fetched"]) == (0, 0)
    finally:
        srv.close()
    site = tmp_path / "_site"
    keys = wc.export_public_mirror(catalog, pr, site / "wilder_public")
    assert keys == ["aaaaaaaaaaaaaaa1", "bbbbbbbbbbbbbbb2"]
    rep = json.loads((site / "wilder_public" / "bbbbbbbbbbbbbbb2.json").read_text())
    assert set(rep) == set(wc.MIRROR_FIELDS) and rep["taxa"]["samples"] == ["1001", "1002"]
    idx = json.loads((site / "wilder_public" / "index.json").read_text())
    assert idx["keys"] == keys and "CC BY-NC" in idx["license"]
    B = pytest.importorskip("build_mbon_html")
    old = B.WILDER_PUBLIC_MIRROR
    try:
        B.WILDER_PUBLIC_MIRROR = (site / "wilder_public", "wilder_public/")
        m = B._attach_wilder_mirror({})["wilderPublicMirror"]
        assert m["base"] == "wilder_public/" and m["keys"] == keys
    finally:
        B.WILDER_PUBLIC_MIRROR = old


def test_prefetch_stops_without_marking_when_nothing_works(tmp_path):
    import io
    cat = {"samples": [{"report": f"{i:016x}", "kind": "sample", "id": str(i)} for i in range(30)]}
    srv = _RangeServer({})
    try:
        pr = wc.PublicReports(base=srv.base, cache_dir=tmp_path / "cache")
        st = wc.prefetch_public(cat, pr, workers=1, out=io.StringIO())
    finally:
        srv.close()
    assert st["aborted"] and st["fetched"] == 0 and st["failed"] < 30
    assert json.loads((tmp_path / "cache" / "public" / "_failed.json").read_text()) == {}
