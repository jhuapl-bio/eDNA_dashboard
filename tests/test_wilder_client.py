"""Wilderlab API client / FAIRe synthesis / bridge / builder integration, run
offline against tests/wilder_mock.py, which serves the SYNTHETIC demo account
written by examples/make_wilderlab_demo.py (no real Wilderlab data, no keys)."""
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import wilder_client as wc  # noqa: E402
from wilder_mock import MOCK_CRED, MockWilderlab  # noqa: E402

JOB1, JOB2 = "900301", "900302"


@pytest.fixture(scope="module", autouse=True)
def demo_tables():
    if not (wc.DEMO_DIR / "api" / "jobs.csv").is_file():
        import subprocess
        subprocess.run([sys.executable, str(ROOT / "examples" / "make_wilderlab_demo.py")], check=True)


@pytest.fixture()
def mock():
    with MockWilderlab() as m:
        yield m


@pytest.fixture()
def client(mock, tmp_path):
    return wc.WilderClient(MOCK_CRED, base=mock.url, cache_dir=tmp_path / "cache", projects_dir=tmp_path / "none",
                           taxa_file=wc.DEMO_DIR / "api" / "taxa.csv")


# ---------------------------------------------------------------- signing
def test_sigv4_matches_aws_test_suite():
    # AWS SigV4 test suite, get-vanilla-query-order-key-case
    h = wc.sigv4_headers("GET", "https://example.amazonaws.com/?Param2=value2&Param1=value1",
                         "AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY",
                         region="us-east-1", service="service", amz_date="20150830T123600Z")
    assert h["Authorization"].endswith("Signature=b97d918cfa904a5beff61c982a1b6f458b799221646efd99d3219ec94cdf2500")
    assert "SignedHeaders=host;x-amz-date" in h["Authorization"]


def test_sigv4_matches_botocore_when_available():
    bc = pytest.importorskip("botocore")
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    from botocore.credentials import Credentials
    url = "https://connect.wilderlab.co.nz/edna/?query=records&JobID=601833"
    req = AWSRequest(method="GET", url=url, headers={})
    SigV4Auth(Credentials("AKIDEXAMPLE", "secret/key+x"), "execute-api", "ap-southeast-2").add_auth(req)
    mine = wc.sigv4_headers("GET", url, "AKIDEXAMPLE", "secret/key+x", amz_date=req.headers["X-Amz-Date"])
    assert mine["Authorization"] == req.headers["Authorization"], bc.__version__


# ---------------------------------------------------------------- client
def test_tables_through_signed_mock(client, mock):
    jobs = client.jobs()
    assert [j["JobID"] for j in jobs] == [JOB1, JOB2]
    assert all("PassCode" not in j and "ResultsLink" not in j for j in jobs)      # stripped
    s = client.samples(JOB1)
    assert len(s) == 15 and all(x["JobID"] == JOB1 for x in s)
    r = client.records(JOB1)
    assert r and isinstance(r[0]["Count"], int)
    q = [x["query"] for x in mock.requests]
    assert {"query": "records", "JobID": JOB1} in q
    assert all({k.lower(): v for k, v in x["headers"].items()}.get("x-api-key") for x in mock.requests)


def test_bad_key_is_a_readable_error(mock, tmp_path):
    bad = dict(MOCK_CRED, secret="wrong")
    c = wc.WilderClient(bad, base=mock.url, cache_dir=None)
    with pytest.raises(wc.WilderError) as e:
        c.jobs()
    assert e.value.status == 403 and "rejected" in str(e.value)


def test_no_credentials_message(tmp_path, monkeypatch):
    monkeypatch.setattr(wc, "CONF_DIR", tmp_path)
    for k in ("WILDERLAB_KEY", "WILDERLAB_SECRET", "WILDERLAB_XAPIKEY"):
        monkeypatch.delenv(k, raising=False)
    assert wc.load_credentials() is None
    with pytest.raises(wc.WilderError) as e:
        wc.WilderClient(None).jobs()
    assert e.value.status == 401 and "login" in str(e.value)


def test_credentials_file_roundtrip(tmp_path):
    p = wc.save_credentials(MOCK_CRED, tmp_path / "c.json")
    assert oct(p.stat().st_mode & 0o777) == "0o600"
    assert wc.load_credentials(p) == MOCK_CRED


def test_decode_variants():
    assert wc.WilderClient._decode('{"message": "A,B\\n1,2\\n"}') == [{"A": "1", "B": "2"}]
    assert wc.WilderClient._decode('[{"A": 1}]') == [{"A": "1"}]
    assert wc.WilderClient._decode("A,B\n3,NA\n") == [{"A": "3", "B": ""}]
    with pytest.raises(wc.WilderError):
        wc.WilderClient._decode('{"message": "Missing Authentication Token"}')


def test_dates_and_names():
    assert wc.iso_date("16/04/2026") == "2026-04-16"
    assert wc.iso_date("2026-04-16T10:00:00") == "2026-04-16"
    assert wc.iso_date("4/16/2026") == "2026-04-16"          # unambiguous month/day
    s = [{"UID": "1", "ClientSampleID": "A"}, {"UID": "2", "ClientSampleID": "FB"}, {"UID": "3", "ClientSampleID": "FB"},
         {"UID": "4", "ClientSampleID": ""}]
    assert wc.resolve_sample_names(s) == {"1": "A", "2": "FB-2", "3": "FB-3", "4": "4"}
    same = [{"UID": "1", "ClientSampleID": "run1"}, {"UID": "2", "ClientSampleID": "run1"}]
    assert wc.resolve_sample_names(same) == {"1": "1", "2": "2"}


def test_lineage_walks_parents_and_skips_clades():
    tax = wc.WilderClient(demo=True).taxonomy()
    lin = tax.lineage("2843")       # Skeletonema costatum: Stramenopiles 'clade' has no kingdom
    assert lin["species"] == "Skeletonema costatum" and lin["phylum"] == "Bacillariophyta"
    assert lin["domain"] == "Eukaryota" and "kingdom" not in lin
    assert tax.lineage("9739")["class"] == "Mammalia"


# ---------------------------------------------------------------- FAIRe
def test_faire_synthesis_and_completeness():
    c = wc.WilderClient(demo=True)
    jobs, s_by, r_by = wc.fetch_jobs(c, [JOB2])
    f = wc.build_faire("demo", jobs, s_by[JOB2], r_by)
    rows = {r["samp_name"]: r for r in f["sample"]}
    blank = rows["FB-01"]
    assert blank["samp_category"] == "negative control" and blank["neg_cont_type"] == "field negative"
    assert blank["decimalLatitude"].startswith("not applicable")
    passive = next(r for r in f["sample"] if r.get("stationed_sample_dur"))
    assert passive["filter_passive_active_0_1"] == "0" and "samp_vol_we_dna_ext" not in passive
    river = next(r for r in f["sample"] if r.get("wilderlab_environment_type") == "River")
    assert "river" in river["env_broad_scale"] and river.get("tici")
    assert all(r["materialSampleID"].startswith("wilderlab:") for r in f["sample"])
    miss = {m["term"]: m["rows"] for m in f["completeness"]["sampleMetadata"]["M"]["missing"]}
    assert miss.get("decimalLatitude") == 1        # WLD4-A sent without GPS
    assert "geo_loc_name" in miss and "env_local_scale" in miss
    runs = {r["samp_name"]: r for r in f["experimentRun"]}
    assert runs["FB-01"]["lib_id"].isdigit() and runs["FB-01"]["seq_run_id"] == f"wilderlab-job-{JOB2}"
    tsv = wc.faire_tsv_sample(f["sample"]).splitlines()
    assert tsv[0].startswith("# requirement_level_code") and tsv[1].startswith("# section")
    assert tsv[2].split("\t")[0] == "samp_name" and "missing: not provided" in tsv[3]


def test_defaults_and_overrides_fill_gaps():
    c = wc.WilderClient(demo=True)
    jobs, s_by, r_by = wc.fetch_jobs(c, [JOB1])
    d = wc.load_defaults(wc.DEMO_DIR / "faire_defaults.json")
    o = wc.load_overrides(wc.DEMO_DIR / "sample_overrides.tsv")
    f = wc.build_faire("demo", jobs, s_by[JOB1], r_by, d, o)
    miss = {m["term"] for m in f["completeness"]["sampleMetadata"]["M"]["missing"]}
    assert "geo_loc_name" not in miss and "env_local_scale" not in miss
    r = next(x for x in f["sample"] if x["samp_name"] == "WLD1-A-0416")
    assert r["station_id"] == "WLD1" and r["temp"] and r["tot_depth_water_col"]
    assert f["sources"]["geo_loc_name"] == {"default": 15}
    assert f["project"]["project_name"].startswith("Wilderlab API demo")


def test_defaults_template_is_json_ready():
    t = wc.faire_defaults_template()
    assert "geo_loc_name" in t["sample"] and "project_contact" not in t["sample"]
    json.dumps(t)


# ---------------------------------------------------------------- pull + builder
def test_pull_writes_layout_and_manifest(client, tmp_path):
    dest = tmp_path / "projects"
    man = dest / "report_manifest.xlsx"
    summ = wc.pull_jobs(client, [JOB1, JOB2], "DemoBay", dest, manifest=man)
    pdir = dest / "DemoBay"
    assert (pdir / "wilder" / f"WLM{JOB1}_api.xlsx").is_file() and (pdir / "wilder" / f"WLM{JOB2}_api.xlsx").is_file()
    assert {p.name for p in (pdir / "faire").iterdir()} == {"DemoBay_sampleMetadata.tsv", "DemoBay_experimentRunMetadata.tsv",
                                                          "DemoBay_projectMetadata.tsv"}
    raw = (pdir / "wilder" / "api" / "jobs.csv").read_text()
    assert "PassCode" not in raw and "DEMO-PASS" not in raw
    state = json.loads((pdir / "meta" / "wilder_import.json").read_text())
    assert state["faire"]["completeness"]["summary"]["mandatoryTotal"] > 0
    names = summ["names"]
    assert sorted(v for v in names.values() if v.startswith("FB-01")) == ["FB-01-640115", "FB-01-640130"] or \
        len([v for v in names.values() if v.startswith("FB-01-")]) == 2
    assert summ["manifestAdded"] == 29
    # re-pull adds nothing new to the manifest
    again = wc.pull_jobs(client, [JOB1, JOB2], "DemoBay", dest, manifest=man)
    assert again["manifestAdded"] == 0


def test_pull_refuses_duplicate_portal_export(client, tmp_path):
    dest = tmp_path / "projects"
    (dest / "Bay" / "wilder").mkdir(parents=True)
    (dest / "Bay" / "wilder" / f"WLM{JOB1}_260420.xlsx").write_bytes(b"x")
    with pytest.raises(wc.WilderError) as e:
        wc.pull_jobs(client, [JOB1], "Bay", dest)
    assert e.value.status == 409 and "portal export" in str(e.value)


def test_hand_edited_faire_is_kept(client, tmp_path):
    dest = tmp_path / "projects"
    wc.pull_jobs(client, [JOB1], "Bay", dest)
    fp = dest / "Bay" / "faire" / "Bay_sampleMetadata.tsv"
    fp.write_text(fp.read_text() + "# edited\n")
    summ = wc.pull_jobs(client, [JOB1], "Bay", dest)
    assert "# edited" in fp.read_text()
    assert (dest / "Bay" / "faire" / "Bay_sampleMetadata.wilder_new.tsv").is_file()
    assert any("edited by hand" in n for n in summ["notes"])


def test_builder_reads_pulled_project(client, tmp_path):
    B = pytest.importorskip("build_mbon_html")
    dest = tmp_path / "projects"
    wc.pull_jobs(client, [JOB1, JOB2], "DemoBay", dest, manifest=dest / "report_manifest.xlsx")
    # folder discovery (load_wilder01) with the synthesized FAIRe sheet
    run = B.load_wilder01(dest / "DemoBay" / "wilder", "wl", "wl")
    assert run["kind"] == "Wilder_API" and len(run["stations"]) == 7
    t = next(x for x in run["taxa"] if x["species"] == "Tursiops truncatus")
    assert t["lineage"]["class"] == "Mammalia" and t["commonName"] == "Common bottlenose dolphin"
    assert run["meta"]["Wilderlab job(s)"] == f"{JOB1}, {JOB2}"
    s = next(x for x in run["samples"] if x["sampleId"] == "WLD1-A-0416")
    assert s["meta"].get("samp_category") == "sample" and s["meta"].get("eventDate") == "2026-04-16"
    # manifest path (what reports use)
    B.MANIFEST, B.DATA_PROJECTS = dest / "report_manifest.xlsx", dest
    B._MANIFEST_CACHE.clear() if hasattr(B, "_MANIFEST_CACHE") else None
    runs = B.load_manifest_runs(dest / "report_manifest.xlsx")
    assert len(runs) == 1 and len(runs[0]["stations"]) == 7
    assert runs[0]["meta"]["Source"].startswith("Wilderlab API")
    assert any(t.get("lineage") for t in runs[0]["taxa"])


# ---------------------------------------------------------------- bridge
def _serve(api):
    from http.server import ThreadingHTTPServer
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), wc.make_handler(api))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}/api/wilderlab"


def _get(url, headers=None, data=None, method=None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def test_bridge_token_gate(client, tmp_path):
    api = wc.BridgeAPI(client, tmp_path / "projects", token="tok-123")
    httpd, base = _serve(api)
    try:
        st, h = _get(base + "/health", {"Origin": "null"})
        assert st == 200 and h["tokenRequired"] and "credentials" not in h
        st, j = _get(base + "/jobs", {"Origin": "null"})
        assert st == 401 and j["tokenRequired"]
        st, j = _get(base + "/jobs", {"Origin": "https://evil.example"})
        assert st == 401
        st, j = _get(base + "/jobs", {"Origin": "null", "X-Bridge-Token": "tok-123"})
        assert st == 200 and len(j["jobs"]) == 2 and "ContactEmail" not in j["jobs"][0]
        st, j = _get(base + "/jobs", {"Origin": "http://localhost:8000"})     # page served from this computer
        assert st == 200
    finally:
        httpd.shutdown()


def test_bridge_import_job(client, tmp_path):
    api = wc.BridgeAPI(client, tmp_path / "projects", token="t")
    httpd, base = _serve(api)
    H = {"X-Bridge-Token": "t", "Content-Type": "application/json"}
    try:
        st, pv = _get(base + f"/jobs/{JOB2}/preview", H)
        assert st == 200 and len(pv["samples"]) == 14 and pv["faire"]["completeness"]["summary"]["mandatoryTotal"]
        uids = [s["uid"] for s in pv["samples"] if not s["control"]][:4]
        st, r = _get(base + "/imports", H, json.dumps({"jobs": [JOB2], "samples": uids, "project": "x"}).encode(), "POST")
        assert st == 202
        jid = r["job"]["id"]
        import time
        for _ in range(100):
            st, s = _get(base + f"/imports/{jid}", H)
            if s["job"]["state"] in ("done", "error"):
                break
            time.sleep(0.05)
        assert s["job"]["state"] == "done", s
        st, res = _get(base + f"/imports/{jid}/result", H)
        out = res["result"]
        assert len(out["samples"]) == 4 and set(out["records"]) == {JOB2}
        assert all(r["UID"] in uids for r in out["records"][JOB2])
        assert out["lineage"] and out["faire"]["sample"][0]["samp_name"]
        st, fa = _get(base + f"/jobs/{JOB1}/faire?project=Bay", H)
        assert st == 200 and fa["names"]["sampleMetadata"] == "Bay_sampleMetadata.tsv"
        assert fa["files"]["projectMetadata"].startswith("requirement_level_code")
        # saving from a page that isn't local is refused only in demo / no-store; here it's allowed
        st, r = _get(base + "/imports", H, json.dumps({"jobs": ["999999"]}).encode(), "POST")
        assert st == 202
    finally:
        httpd.shutdown()


def test_demo_bridge_needs_no_token_and_never_saves(tmp_path):
    api = wc.BridgeAPI(wc.WilderClient(demo=True), tmp_path, token="t")
    st, ct, body = api.handle("GET", "/api/wilderlab/jobs", origin="null")
    assert st == 200
    st, ct, body = api.handle("POST", "/api/wilderlab/imports", body=b'{"jobs":["900301"],"save":true}', origin="null")
    assert st == 403
