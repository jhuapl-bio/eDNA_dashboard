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
wilder_client.py — pull eDNA results from the Wilderlab API (connect.wilderlab)
==============================================================================

Standard library only (openpyxl is used when writing the report workbook).
The Wilderlab API (https://wilderlab.co/api-instructions) serves four tables
per account: ``jobs``, ``samples``, ``taxa`` and ``records`` (one call per
JobID). Requests are AWS Signature V4 signed (service ``execute-api``, region
``ap-southeast-2``) with the account's access key + secret, plus an
``X-API-Key`` header — the same thing the official R package's
``get_wilderdata()`` does. Records are taxon-level read counts (``UID, TaxID,
Rank, Name, CommonName, Group, Count``); latitude / longitude come from the
samples table (step 5 of the instructions).

**FAIRe.** Wilderlab data has no FAIRe checklist, so this module writes one:
``sampleMetadata``, ``experimentRunMetadata`` and ``projectMetadata`` TSVs in
the FAIRe v1 layout (``# requirement_level_code`` / ``# section`` rows),
filled from the Wilderlab fields (see ``SAMPLE_MAP``), from an optional
defaults file (``faire-defaults`` prints a starter) and an optional
per-sample overrides table. Everything Wilderlab can't tell us is written as
``missing: not provided`` and listed in ``meta/wilder_import.json``
(``faire.completeness``) so the gaps are visible instead of silently blank.

Usage::

    python wilder_client.py login                       # store keys in ~/.wilderlab/credentials.json
    python wilder_client.py jobs                        # list jobs (+ sample counts)
    python wilder_client.py show 601833                 # samples, dates, extent, FAIRe gaps
    python wilder_client.py pull 601833 --project MyBay --manifest --build
    python wilder_client.py pull-all --manifest
    python wilder_client.py faire 601833 -o faire_out/  # just the FAIRe TSVs
    python wilder_client.py faire-defaults > wilder_faire_defaults.json
    python wilder_client.py serve                       # local bridge for the report dialog
    python wilder_client.py --demo serve                # same, with the synthetic demo account
    python wilder_client.py demo                        # build examples/wilderlab_demo_report.html
    python wilder_client.py public search --near=-41.29,174.78 --km 5   # public Explore samples (no key)
    python wilder_client.py public pull 532224 B74766 --project nz --manifest

Credentials (never written to reports or logs): ``--credentials FILE``, else
env ``WILDERLAB_KEY`` / ``WILDERLAB_SECRET`` / ``WILDERLAB_XAPIKEY``, else
``~/.wilderlab/credentials.json``.

``pull`` writes the standard project layout the report builder reads::

    data/projects/<project>/wilder/   WLM<JobID>_api.xlsx  (metadata / aggregated / lineage / records)
                                      api/  raw API tables (jobs, samples_<JobID>, records_<JobID>)
    data/projects/<project>/faire/    <project>_{sample,experimentRun,project}Metadata.tsv
    data/projects/<project>/meta/     wilder_import.json  (provenance, field mapping, FAIRe gaps)

Bridge routes (``serve``, default http://127.0.0.1:5052, or /api/wilderlab on
``bash api/run.sh``)::

    GET  /api/wilderlab/health                 mode, credentials present, taxa table, token needed
    GET  /api/wilderlab/jobs                   jobs + sample counts / dates / extent
    GET  /api/wilderlab/jobs/<JobID>/preview   samples (coords, dates, controls) + FAIRe gaps
    GET  /api/wilderlab/jobs/<JobID>/faire     synthesized FAIRe TSVs (?project=)
    POST /api/wilderlab/imports                {jobs:[..], samples?:[uid..], project?, save?, manifest?}
    GET  /api/wilderlab/imports/<id>           status + steps
    GET  /api/wilderlab/imports/<id>/result    tables + lineage + FAIRe, for the report to build layers
    DELETE /api/wilderlab/imports/<id>         cancel

Wilderlab data is private, so unlike the Ocean DNA Explorer bridge this one
answers data requests only from local pages that present the bridge token
(printed at start, kept in ~/.wilderlab/bridge_token) or from origins named
with ``--allow-origin``. ``--demo`` serves the synthetic account without a token.
"""
from __future__ import annotations

import argparse
import csv
import getpass
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

__version__ = "1.0.0"
log = logging.getLogger("wilder_client")

REPO_ROOT = Path(__file__).resolve().parent
API_URL = os.getenv("WILDERLAB_API_URL", "https://connect.wilderlab.co.nz/edna/")
API_REGION = os.getenv("WILDERLAB_API_REGION", "ap-southeast-2")
API_SERVICE = "execute-api"
TAXA_RDS_URL = "https://s3.ap-southeast-2.amazonaws.com/wilderlab.examples/taxa.rds"
CONF_DIR = Path(os.getenv("WILDERLAB_CONFIG_DIR") or (Path.home() / ".wilderlab"))
DEFAULT_PROJECTS = Path(os.getenv("EDNA_PROJECTS_DIR") or (REPO_ROOT / "data" / "projects"))
DEFAULT_CACHE = Path(os.getenv("WILDERLAB_CACHE_DIR") or (REPO_ROOT / "data" / "wilder_cache"))
DEMO_DIR = REPO_ROOT / "examples" / "wilderlab_demo"
BRIDGE_HOST = os.getenv("WILDERLAB_BRIDGE_HOST", "127.0.0.1")
BRIDGE_PORT = int(os.getenv("WILDERLAB_BRIDGE_PORT", "5052"))
USER_AGENT = f"eDNA_processing-wilder_client/{__version__} (+https://github.com/jhuapl-bio/eDNA_processing)"
TABLES = ("jobs", "samples", "taxa", "records")
FAIRE_MISSING = "missing: not provided"
FAIRE_NA = "not applicable"
FAIRE_CHECKLIST = "FAIRe_checklist_v1.0.xlsx"

# Never copied into reports, FAIRe sheets or the raw tables we save (links / codes
# that grant access to results, and billing references).
SENSITIVE_FIELDS = {"passcode", "resultslink", "invoiceno", "purchaseorder", "report"}
# Kept out of report payloads (still in the FAIRe projectMetadata on disk).
PERSONAL_FIELDS = {"contactemail"}


class WilderError(Exception):
    """API / input problem with a readable message (+ HTTP-ish status)."""

    def __init__(self, message, status=0, url=None):
        super().__init__(message)
        self.status = status
        self.url = url

    def to_json(self):
        return {"error": str(self), "status": self.status}


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------- small helpers
def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def slug(v):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(v or "")).strip("-._") or "x"


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


_BLANK_RE = re.compile(r"^(nan|none|null|na|n/a|#n/a|)$", re.I)


def blank(v):
    return v is None or _BLANK_RE.match(str(v).strip()) is not None


def clean(v):
    if blank(v):
        return ""
    s = str(v).strip()
    if re.fullmatch(r"-?\d+\.0", s):
        s = s[:-2]
    return s


def fnum(v):
    try:
        f = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def _depth_m(v):
    """'0.1 m' / '2m' / '50 cm' -> metres (float) or None."""
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*(cm|mm|m)?\b", str(v or ""), re.I)
    if not m:
        return None
    f = float(m.group(1))
    unit = (m.group(2) or "m").lower()
    return round(f / 100 if unit == "cm" else f / 1000 if unit == "mm" else f, 4)


def _volume_ml(v):
    """'750 mL' / '6L' / '1.5 l' / '250' -> millilitres (number) or None."""
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(ml|l|litres?|liters?)?\b", str(v or ""), re.I)
    if not m:
        return None
    f = float(m.group(1))
    unit = (m.group(2) or "ml").lower()
    f = f * 1000 if unit.startswith("l") else f
    return int(f) if f == int(f) else f


def iso_date(v):
    """'2024-03-05', '2024-03-05T10:00:00', '5/3/2024' (D/M/Y, as Wilderlab NZ
    exports) or '20240305' -> '2024-03-05'. Unparseable -> ''."""
    s = clean(v)
    if not s:
        return ""
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.match(r"^(\d{4})(\d{2})(\d{2})$", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.match(r"^(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y += 2000 if y < 100 else 0
        if a > 12:
            d, mo = a, b
        elif b > 12:
            d, mo = b, a
        else:       # ambiguous: Wilderlab (NZ) writes day/month/year; WILDERLAB_DATES=MDY flips it
            d, mo = (b, a) if os.getenv("WILDERLAB_DATES", "DMY").upper() == "MDY" else (a, b)
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    return ""


def parse_csv(text):
    """CSV text (the API's 'message') -> list of dicts with clean string values."""
    text = (text or "").lstrip("﻿")
    if not text.strip():
        return []
    rows = list(csv.DictReader(io.StringIO(text)))
    return [{(k or "").strip(): clean(v) for k, v in r.items() if k is not None} for r in rows]


def write_csv(rows, fields=None):
    fields = fields or sorted({k for r in rows for k in r})
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k, "") for k in fields})
    return buf.getvalue()


def read_table_file(path):
    """CSV / TSV (delimiter sniffed) -> list of dicts."""
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    first = text.split("\n", 1)[0]
    delim = "\t" if first.count("\t") > first.count(",") else ","
    rows = list(csv.DictReader(io.StringIO(text), delimiter=delim))
    return [{(k or "").strip(): clean(v) for k, v in r.items() if k is not None} for r in rows]


def strip_sensitive(row):
    return {k: v for k, v in row.items() if _norm(k) not in SENSITIVE_FIELDS}


def public_fields(row):
    return {k: v for k, v in row.items() if _norm(k) not in SENSITIVE_FIELDS | PERSONAL_FIELDS}


# ---------------------------------------------------------------- AWS SigV4
def _hmac(key, msg):
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def sigv4_headers(method, url, key, secret, region=API_REGION, service=API_SERVICE,
                  amz_date=None, payload=b""):
    """Authorization + x-amz-date headers for a request (AWS Signature V4,
    signed headers host;x-amz-date — what aws.signature::signature_v4_auth
    builds for get_wilderdata())."""
    u = urllib.parse.urlsplit(url)
    host = u.netloc
    path = u.path or "/"
    amz_date = amz_date or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    day = amz_date[:8]
    q = urllib.parse.parse_qsl(u.query, keep_blank_values=True)
    enc = lambda s: urllib.parse.quote(s, safe="-_.~")
    cq = "&".join(f"{k}={v}" for k, v in sorted((enc(k), enc(v)) for k, v in q))
    canon_headers = f"host:{host}\nx-amz-date:{amz_date}\n"
    signed = "host;x-amz-date"
    creq = "\n".join([method.upper(), urllib.parse.quote(path, safe="/-_.~"), cq, canon_headers, signed,
                      hashlib.sha256(payload or b"").hexdigest()])
    scope = f"{day}/{region}/{service}/aws4_request"
    sts = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(creq.encode("utf-8")).hexdigest()])
    k = _hmac(_hmac(_hmac(_hmac(("AWS4" + secret).encode("utf-8"), day), region), service), "aws4_request")
    sig = hmac.new(k, sts.encode("utf-8"), hashlib.sha256).hexdigest()
    return {"x-amz-date": amz_date,
            "Authorization": f"AWS4-HMAC-SHA256 Credential={key}/{scope}, SignedHeaders={signed}, Signature={sig}"}


# ---------------------------------------------------------------- credentials
def load_credentials(path=None):
    """{'key','secret','xapikey'} from a file, the environment or ~/.wilderlab;
    None when nothing is configured."""
    cands = []
    if path:
        cands.append(Path(path).expanduser())
    env = {"key": os.getenv("WILDERLAB_KEY"), "secret": os.getenv("WILDERLAB_SECRET"),
           "xapikey": os.getenv("WILDERLAB_XAPIKEY") or os.getenv("WILDERLAB_X_API_KEY")}
    if not path and all(env.values()):
        return env
    if not path:
        cands.append(CONF_DIR / "credentials.json")
    for p in cands:
        if p.is_file():
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except ValueError as e:
                raise WilderError(f"{p}: not valid JSON ({e})") from e
            low = {_norm(k): v for k, v in d.items()}
            cred = {"key": low.get("key") or low.get("accesskey") or low.get("accesskeyid"),
                    "secret": low.get("secret") or low.get("secretaccesskey") or low.get("secretkey"),
                    "xapikey": low.get("xapikey") or low.get("apikey")}
            if not all(cred.values()):
                raise WilderError(f"{p}: needs 'key', 'secret' and 'xapikey'")
            return cred
        if path:
            raise WilderError(f"credentials file not found: {p}")
    return None


def save_credentials(cred, path=None):
    p = Path(path).expanduser() if path else CONF_DIR / "credentials.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p.parent, 0o700)
    except OSError:
        pass
    fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({k: cred[k] for k in ("key", "secret", "xapikey")}, f, indent=1)
    return p


# ---------------------------------------------------------------- taxonomy / lineage
LINEAGE_RANKS = ["domain", "kingdom", "phylum", "class", "order", "family", "genus", "species"]
_RANK_ALIASES = {"superkingdom": "domain", "realm": "domain"}


class Taxonomy:
    """Wilderlab taxa table (TaxID, ParentTaxID, Rank, Name, CommonName, Group)."""

    def __init__(self, rows=None, source=None):
        self.by_id = {}
        self.source = source
        for r in rows or []:
            low = {_norm(k): v for k, v in r.items()}
            tid = clean(low.get("taxid"))
            if not tid:
                continue
            self.by_id[tid] = {"TaxID": tid, "ParentTaxID": clean(low.get("parenttaxid")),
                               "Rank": clean(low.get("rank")).lower(), "Name": clean(low.get("name")),
                               "CommonName": clean(low.get("commonname")), "Group": clean(low.get("group"))}

    def __len__(self):
        return len(self.by_id)

    def lineage(self, taxid):
        """{domain..species: name} walking ParentTaxID to the root."""
        out, seen, cur = {}, set(), clean(taxid)
        while cur and cur in self.by_id and cur not in seen:
            seen.add(cur)
            t = self.by_id[cur]
            rk = _RANK_ALIASES.get(t["Rank"], t["Rank"])
            if rk in LINEAGE_RANKS and rk not in out and t["Name"]:
                out[rk] = t["Name"]
            if not t["ParentTaxID"] or t["ParentTaxID"] == cur:
                break
            cur = t["ParentTaxID"]
        return {k: out[k] for k in LINEAGE_RANKS if k in out}

    def lineages(self, taxids):
        return {clean(t): self.lineage(t) for t in taxids if clean(t)}

    def taxid_for(self, name, rank=None):
        """TaxID for a scientific name (public reports have names, not TaxIDs)."""
        if not hasattr(self, "_by_name"):
            self._by_name = {}
            for t in self.by_id.values():
                self._by_name.setdefault(t["Name"].lower(), []).append(t)
        hits = self._by_name.get(clean(name).lower()) or []
        if rank:
            hits = [t for t in hits if t["Rank"] == rank.lower()] or hits
        return hits[0]["TaxID"] if hits else ""


def find_local_taxa(projects_dir=DEFAULT_PROJECTS, cache_dir=DEFAULT_CACHE):
    """Newest Wilderlab taxa table on disk: the cache, then any
    WilderlabTaxa*.csv saved in a project's wilder/ folder."""
    cands = []
    if cache_dir and Path(cache_dir, "taxa.csv").is_file():
        cands.append(Path(cache_dir, "taxa.csv"))
    root = Path(projects_dir)
    if root.is_dir():
        cands += [p for p in root.glob("*/wilder/*axa*.csv") if not p.name.startswith("~$")]
    cands = [p for p in cands if p.stat().st_size > 0]
    return max(cands, key=lambda p: p.stat().st_mtime) if cands else None


# ---------------------------------------------------------------- client
class WilderClient:
    """Signed access to the four Wilderlab API tables.

    demo=True (or base='demo:<folder>') reads the synthetic account in
    examples/wilderlab_demo/api/ instead of the network."""

    def __init__(self, credentials=None, base=None, demo=False, timeout=90, taxa_file=None,
                 cache_dir=DEFAULT_CACHE, projects_dir=DEFAULT_PROJECTS, ttl=300):
        base = base or API_URL
        if base.startswith("demo:"):
            demo, self.demo_dir = True, Path(base[5:])
        else:
            self.demo_dir = DEMO_DIR / "api"
        self.demo = bool(demo)
        self.base = "demo" if self.demo else base
        self.cred = credentials
        self.timeout = timeout
        self.taxa_file = taxa_file or os.getenv("WILDERLAB_TAXA_FILE")
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.projects_dir = Path(projects_dir)
        self.ttl = ttl
        self._memo = {}
        self._lock = threading.Lock()
        self._taxonomy = None

    # -- transport ------------------------------------------------------------
    @property
    def has_credentials(self):
        return self.demo or bool(self.cred)

    def _url(self, tb, job_id=None):
        q = {"query": tb}
        if job_id is not None:
            q["JobID"] = str(job_id)
        return self.base + ("&" if "?" in self.base else "?") + urllib.parse.urlencode(q)

    def _get(self, tb, job_id=None):
        if self.demo:
            name = f"records_{job_id}.csv" if tb == "records" else f"{tb}.csv"
            p = self.demo_dir / name
            if not p.is_file():
                if tb == "records":
                    return []
                raise WilderError(f"demo table missing: {p} (run examples/make_wilderlab_demo.py)", 404)
            return parse_csv(p.read_text(encoding="utf-8"))
        if not self.cred:
            raise WilderError("no Wilderlab API credentials — run `python wilder_client.py login`, set "
                              "WILDERLAB_KEY / WILDERLAB_SECRET / WILDERLAB_XAPIKEY, or use --demo", 401)
        url = self._url(tb, job_id)
        hdrs = sigv4_headers("GET", url, self.cred["key"], self.cred["secret"])
        hdrs["X-API-Key"] = self.cred["xapikey"]
        hdrs["User-Agent"] = USER_AGENT
        hdrs["Accept"] = "application/json"
        req = urllib.request.Request(url, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                body = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = (json.loads(e.read().decode("utf-8", "replace")) or {}).get("message") or ""
            except Exception:       # noqa: BLE001 — body isn't JSON
                pass
            hint = {401: "check key / secret", 403: "the key, secret or X-API-Key was rejected (or this "
                    "computer's clock is more than 5 minutes off)", 429: "rate limited — try again shortly"}
            raise WilderError(f"Wilderlab API {tb}: HTTP {e.code} {detail or e.reason}"
                              f"{' — ' + hint[e.code] if e.code in hint else ''}", e.code, url) from None
        except urllib.error.URLError as e:
            raise WilderError(f"cannot reach the Wilderlab API ({e.reason})", 502, url) from None
        except TimeoutError:
            raise WilderError(f"Wilderlab API {tb}: timed out after {self.timeout}s", 504, url) from None
        return self._decode(body, tb)

    @staticmethod
    def _decode(body, tb="table"):
        """{'message': '<csv>'} (what the API returns), a JSON list, or plain CSV."""
        s = (body or "").strip()
        if s.startswith("{") or s.startswith("["):
            try:
                d = json.loads(s)
            except ValueError as e:
                raise WilderError(f"{tb}: response is not valid JSON ({e})", 502) from None
            if isinstance(d, dict):
                msg = d.get("message", d.get("data", d.get("body")))
                if isinstance(msg, list):
                    return [{k: clean(v) for k, v in r.items()} for r in msg]
                if isinstance(msg, str):
                    if "," not in msg.split("\n", 1)[0] and len(msg) < 300:
                        raise WilderError(f"Wilderlab API {tb}: {msg}", 502)
                    return parse_csv(msg)
                raise WilderError(f"{tb}: unexpected response keys {sorted(d)[:6]}", 502)
            return [{k: clean(v) for k, v in r.items()} for r in d]
        return parse_csv(s)

    def table(self, tb, job_id=None, memo=True):
        if tb not in TABLES:
            raise WilderError(f"unknown table {tb!r} (one of {', '.join(TABLES)})", 400)
        if tb == "records" and job_id is None:
            raise WilderError("records need a JobID", 400)
        key = (tb, str(job_id) if job_id is not None else None)
        with self._lock:
            hit = self._memo.get(key)
            if memo and hit and time.time() - hit[0] < self.ttl:
                return hit[1]
        rows = self._get(tb, job_id)
        with self._lock:
            self._memo[key] = (time.time(), rows)
        return rows

    def clear_memo(self):
        with self._lock:
            self._memo.clear()

    # -- tables ---------------------------------------------------------------
    def jobs(self):
        return [norm_job(j) for j in self.table("jobs")]

    def job(self, job_id):
        jid = clean(job_id)
        for j in self.jobs():
            if j["JobID"] == jid:
                return j
        raise WilderError(f"job {jid} is not on this Wilderlab account", 404)

    def samples(self, job_id=None):
        rows = [norm_sample(s) for s in self.table("samples")]
        if job_id is not None:
            rows = [s for s in rows if s["JobID"] == clean(job_id)]
        return rows

    def records(self, job_id):
        return [norm_record(r) for r in self.table("records", job_id)]

    def taxonomy(self):
        """Taxa table for lineages: --taxa-file / WILDERLAB_TAXA_FILE, the
        cache, a WilderlabTaxa*.csv in a project, the API, then the public
        taxa.rds (needs pyreadr). Empty Taxonomy when none is available."""
        if self._taxonomy is not None:
            return self._taxonomy
        if self.demo:
            p = self.demo_dir / "taxa.csv"
            self._taxonomy = Taxonomy(read_table_file(p) if p.is_file() else [], "demo taxa.csv")
            return self._taxonomy
        src = Path(self.taxa_file) if self.taxa_file else find_local_taxa(self.projects_dir, self.cache_dir)
        if src and src.is_file():
            self._taxonomy = Taxonomy(read_table_file(src), str(src))
            log.info("taxa: %d from %s", len(self._taxonomy), src)
            return self._taxonomy
        rows = None
        if self.cred:
            try:
                rows = self.table("taxa")
            except WilderError as e:
                log.info("taxa table not served by the API (%s)", e)
        if not rows:
            rows = self._taxa_from_rds()
        self._taxonomy = Taxonomy(rows or [], "Wilderlab API" if rows else None)
        if rows and self.cache_dir:
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                (self.cache_dir / "taxa.csv").write_text(write_csv(rows), encoding="utf-8")
            except OSError as e:
                log.debug("taxa cache not written: %s", e)
        if not rows:
            log.warning("no Wilderlab taxa table — records keep their own Rank / Name / Group but no "
                        "lineage. Save a WilderlabTaxa*.csv in a project's wilder/ folder or pass --taxa-file.")
        return self._taxonomy

    def _taxa_from_rds(self):
        try:
            import pyreadr  # noqa: WPS433 — optional
        except ImportError:
            return None
        try:
            with tempfile.TemporaryDirectory() as tmp:
                p = Path(tmp) / "taxa.rds"
                with urllib.request.urlopen(urllib.request.Request(TAXA_RDS_URL, headers={"User-Agent": USER_AGENT}),
                                            timeout=self.timeout) as r:
                    p.write_bytes(r.read())
                df = next(iter(pyreadr.read_r(str(p)).values()))
            return [{k: clean(v) for k, v in rec.items()} for rec in df.to_dict("records")]
        except Exception as e:      # noqa: BLE001
            log.info("taxa.rds not usable: %s", e)
            return None

    # -- summaries ------------------------------------------------------------
    def catalog(self):
        """Jobs with per-job sample counts, date range and extent (one samples call)."""
        jobs = self.jobs()
        by_job = {}
        for s in self.samples():
            by_job.setdefault(s["JobID"], []).append(s)
        for j in jobs:
            j["summary"] = summarize_samples(by_job.get(j["JobID"], []))
        return jobs

    def preview(self, job_id, project=None, defaults=None):
        job = self.job(job_id)
        samples = self.samples(job_id)
        keys = resolve_sample_names(samples)
        out = []
        for s in samples:
            out.append({"uid": s["UID"], "sid": s["SID"], "samp_name": keys[s["UID"]],
                        "client_sample_id": s["ClientSampleID"], "lat": fnum(s["Latitude"]),
                        "lon": fnum(s["Longitude"]), "date": iso_date(s["CollectionDate"]),
                        "environment": s["EnvironmentType"], "volume_ml": s["VolumeFilteredML"],
                        "control": is_control(s), "collected_by": s["CollectedBy"],
                        "notes": s["ClientNotes"]})
        pid = project or default_project_id(job)
        faire = build_faire(pid, [job], samples, {}, defaults or {})
        return {"job": public_fields(job), "samples": out, "summary": summarize_samples(samples),
                "project": pid, "faire": {"completeness": faire["completeness"]}}


# ---------------------------------------------------------------- normalisation
JOB_FIELDS = ["JobID", "SubmissionDate", "ContactName", "ContactEmail", "JobReference", "JobNotes",
              "NumberOfSamples", "AssayPanel", "MakeDataPublic", "JobStatus"]
SAMPLE_FIELDS = ["SID", "JobID", "UID", "CollectionDate", "CollectedBy", "ClientSampleID", "Latitude",
                 "Longitude", "VolumeFilteredML", "DeploymentDuration", "EnvironmentType", "TICI",
                 "TICINoSeqs", "TICIQuantile", "TICIVersion", "ClientNotes", "AccountName", "MakeDataPublic"]
RECORD_FIELDS = ["HID", "UID", "TaxID", "Rank", "Name", "CommonName", "Group", "Count"]


def _canon(row, fields):
    low = {_norm(k): v for k, v in row.items()}
    out = {f: clean(low.get(_norm(f), "")) for f in fields}
    for k, v in row.items():         # keep extra columns the API may add later
        if _norm(k) not in {_norm(f) for f in fields} and _norm(k) not in SENSITIVE_FIELDS:
            out[k] = clean(v)
    return out


def norm_job(j):
    return _canon(j, JOB_FIELDS)


def norm_sample(s):
    return _canon(s, SAMPLE_FIELDS)


def norm_record(r):
    out = _canon(r, RECORD_FIELDS)
    out["Rank"] = out["Rank"].lower()
    c = fnum(out["Count"])
    out["Count"] = int(round(c)) if c is not None else 0
    return out


_CONTROL_RE = re.compile(r"(^|[^a-z])(blank|blk|ntc|negative|neg[-_ ]?(ctrl|control)|control|ctrl|fb|eb)([^a-z]|\d|$)", re.I)


def is_control(s):
    env = (s.get("EnvironmentType") or "").lower()
    if any(w in env for w in ("control", "blank")):
        return True
    return bool(_CONTROL_RE.search(s.get("ClientSampleID") or ""))


def resolve_sample_names(samples):
    """UID -> FAIRe samp_name. ClientSampleID when it identifies the sample;
    the UID when an export repeats one label for every row (WLM612422-style);
    'ClientSampleID-UID' for the duplicates otherwise."""
    ids = [s["ClientSampleID"] for s in samples]
    uids = {s["UID"] for s in samples}
    if len(uids) > 1 and len({i for i in ids if i}) <= 1:
        return {s["UID"]: s["UID"] for s in samples}
    counts = {}
    for i in ids:
        counts[i] = counts.get(i, 0) + 1
    out = {}
    for s in samples:
        cid = s["ClientSampleID"]
        out[s["UID"]] = s["UID"] if not cid else (cid if counts[cid] == 1 else f"{cid}-{s['UID']}")
    return out


def summarize_samples(samples):
    lats = [fnum(s.get("Latitude")) for s in samples]
    lons = [fnum(s.get("Longitude")) for s in samples]
    pts = [(a, b) for a, b in zip(lats, lons) if a is not None and b is not None and not (a == 0 and b == 0)]
    dates = sorted(d for d in (iso_date(s.get("CollectionDate")) for s in samples) if d)
    envs = {}
    for s in samples:
        e = s.get("EnvironmentType") or "unspecified"
        envs[e] = envs.get(e, 0) + 1
    return {"samples": len(samples), "controls": sum(1 for s in samples if is_control(s)),
            "withCoords": len(pts), "dateRange": [dates[0], dates[-1]] if dates else None,
            "bbox": [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts),
                     max(p[1] for p in pts)] if pts else None,
            "environments": envs, "account": next((s.get("AccountName") for s in samples if s.get("AccountName")), "")}


def default_project_id(job):
    return f"wilderlab-{job['JobID']}"


# ---------------------------------------------------------------- FAIRe synthesis
# FAIRe v1 checklist terms (requirement level, section), as in the FAIRe template.
FAIRE_SAMPLE_TERMS = [
    ("samp_name", "M", "Sample information"), ("samp_category", "M", "Sample information"),
    ("neg_cont_type", "M", "Sample information"), ("pos_cont_type", "M", "Sample information"),
    ("materialSampleID", "R", "Sample relations"), ("sample_derived_from", "O", "Sample relations"),
    ("sample_composed_of", "O", "Sample relations"), ("rel_cont_id", "R", "Sample relations"),
    ("biological_rep_relation", "O", "Sample relations"),
    ("decimalLongitude", "M", "Sample collection"), ("decimalLatitude", "M", "Sample collection"),
    ("verbatimLongitude", "O", "Sample collection"), ("verbatimLatitude", "O", "Sample collection"),
    ("verbatimCoordinateSystem", "O", "Sample collection"), ("verbatimSRS", "O", "Sample collection"),
    ("geo_loc_name", "M", "Sample collection"), ("eventDate", "M", "Sample collection"),
    ("eventDurationValue", "O", "Sample collection"), ("verbatimEventDate", "O", "Sample collection"),
    ("verbatimEventTime", "O", "Sample collection"), ("env_broad_scale", "M", "Sample collection"),
    ("env_local_scale", "M", "Sample collection"), ("env_medium", "M", "Sample collection"),
    ("habitat_natural_artificial_0_1", "R", "Sample collection"), ("samp_collect_method", "R", "Sample collection"),
    ("samp_collect_device", "R", "Sample collection"), ("samp_size", "HR", "Sample collection"),
    ("samp_size_unit", "HR", "Sample collection"), ("samp_store_temp", "HR", "Sample storage"),
    ("samp_store_sol", "HR", "Sample storage"), ("samp_store_dur", "HR", "Sample storage"),
    ("samp_store_loc", "O", "Sample storage"), ("dna_store_loc", "O", "Sample storage"),
    ("samp_store_method_additional", "O", "Sample storage"), ("samp_mat_process", "R", "Sample preparation"),
    ("filter_passive_active_0_1", "R", "Sample preparation"), ("stationed_sample_dur", "R", "Sample preparation"),
    ("pump_flow_rate", "O", "Sample preparation"), ("pump_flow_rate_unit", "O", "Sample preparation"),
    ("prefilter_material", "O", "Sample preparation"), ("size_frac_low", "HR", "Sample preparation"),
    ("size_frac", "HR", "Sample preparation"), ("filter_diameter", "R", "Sample preparation"),
    ("filter_surface_area", "R", "Sample preparation"), ("filter_material", "HR", "Sample preparation"),
    ("filter_name", "R", "Sample preparation"), ("precip_chem_prep", "HR", "Sample preparation"),
    ("precip_force_prep", "HR", "Sample preparation"), ("precip_time_prep", "HR", "Sample preparation"),
    ("prepped_samp_store_temp", "R", "Sample preparation"), ("prepped_samp_store_sol", "R", "Sample preparation"),
    ("prepped_samp_store_dur", "R", "Sample preparation"), ("prep_method_additional", "O", "Sample preparation"),
    ("date_ext", "O", "Nucleic acid extraction"), ("samp_vol_we_dna_ext", "HR", "Nucleic acid extraction"),
    ("samp_vol_we_dna_ext_unit", "HR", "Nucleic acid extraction"), ("nucl_acid_ext_lysis", "R", "Nucleic acid extraction"),
    ("nucl_acid_ext_sep", "R", "Nucleic acid extraction"), ("nucl_acid_ext", "HR", "Nucleic acid extraction"),
    ("nucl_acid_ext_kit", "HR", "Nucleic acid extraction"), ("nucl_acid_ext_modify", "R", "Nucleic acid extraction"),
    ("dna_cleanup_0_1", "R", "Nucleic acid extraction"), ("dna_cleanup_method", "R", "Nucleic acid extraction"),
    ("concentration", "R", "Nucleic acid extraction"), ("concentration_unit", "R", "Nucleic acid extraction"),
    ("concentration_method", "O", "Nucleic acid extraction"), ("ratioOfAbsorbance260_280", "O", "Nucleic acid extraction"),
    ("pool_dna_num", "R", "Nucleic acid extraction"), ("nucl_acid_ext_method_additional", "O", "Nucleic acid extraction"),
    ("assay_name", "M", "PCR"), ("samp_weather", "O", "Environment"),
    ("minimumDepthInMeters", "R", "Environment"), ("maximumDepthInMeters", "R", "Environment"),
    ("tot_depth_water_col", "R", "Environment"), ("temp", "O", "Environment"), ("chlorophyll", "O", "Environment"),
    ("light_intensity", "O", "Environment"), ("ph", "O", "Environment"), ("ph_meth", "O", "Environment"),
    ("salinity", "O", "Environment"), ("turbidity", "O", "Environment"), ("diss_oxygen", "O", "Environment"),
    ("diss_oxygen_unit", "O", "Environment"),
]
# Wilderlab columns kept as FAIRe user-defined fields (section "User defined").
SAMPLE_USER_FIELDS = [
    ("expedition_id", "SAMPLE"), ("wilderlab_uid", "UID"), ("wilderlab_sid", "SID"),
    ("wilderlab_job_id", "JobID"), ("wilderlab_client_sample_id", "ClientSampleID"),
    ("wilderlab_account", "AccountName"), ("wilderlab_environment_type", "EnvironmentType"),
    ("recordedBy", "CollectedBy"), ("samp_comment", "ClientNotes"), ("tici", "TICI"),
    ("tici_no_seqs", "TICINoSeqs"), ("tici_quantile", "TICIQuantile"), ("tici_version", "TICIVersion"),
    ("wilderlab_make_data_public", "MakeDataPublic"), ("wilderlab_reference", "Reference"),
    ("wilderlab_batch", "Batch"), ("wilderlab_analysis", "Analysis"), ("wilderlab_report_url", "ReportURL"),
    ("wilderlab_sampling_depth", "SamplingDepth"), ("wilderlab_job_number", "JobNumber"), ("wilderlab_sponsored_by", "SponsoredBy"),
]
FAIRE_RUN_TERMS = [
    ("samp_name", "M", "Sample information"), ("assay_name", "M", "PCR"), ("pcr_plate_id", "M", "PCR"),
    ("lib_id", "M", "Library preparation sequencing"), ("seq_run_id", "M", "Library preparation sequencing"),
    ("lib_conc", "R", "Library preparation sequencing"), ("lib_conc_unit", "R", "Library preparation sequencing"),
    ("lib_conc_meth", "R", "Library preparation sequencing"), ("phix_perc", "R", "Library preparation sequencing"),
    ("mid_forward", "O", "Library preparation sequencing"), ("mid_reverse", "O", "Library preparation sequencing"),
    ("filename", "R", "Library preparation sequencing"), ("filename2", "R", "Library preparation sequencing"),
    ("checksum_filename", "R", "Library preparation sequencing"), ("checksum_filename2", "R", "Library preparation sequencing"),
    ("associatedSequences", "R", "Library preparation sequencing"), ("input_read_count", "R", "Bioinformatics"),
    ("output_read_count", "R", "Bioinformatics"), ("output_otu_num", "R", "Bioinformatics"),
    ("otu_num_tax_assigned", "R", "Bioinformatics"),
]
FAIRE_PROJECT_TERMS = [
    ("recordedBy", "M", "Project"), ("recordedByID", "R", "Project"), ("project_contact", "M", "Project"),
    ("institution", "R", "Project"), ("institutionID", "R", "Project"), ("project_name", "R", "Project"),
    ("short_name", "M", "Project"), ("project_id", "M", "Project"), ("parent_project_id", "O", "Project"),
    ("study_factor", "O", "Project"), ("assay_type", "M", "Project"), ("sterilise_method", "HR", "Project"),
    ("neg_cont_0_1", "HR", "Project"), ("pos_cont_0_1", "HR", "Project"),
    ("checkls_ver", "M", "Data management"), ("mod_date", "R", "Data management"), ("license", "R", "Data management"),
    ("rightsHolder", "R", "Data management"), ("accessRights", "R", "Data management"),
    ("informationWithheld", "O", "Data management"), ("dataGeneralizations", "O", "Data management"),
    ("bibliographicCitation", "R", "Data management"), ("associated_resource", "O", "Data management"),
    ("code_repo", "R", "Data management"), ("biological_rep", "R", "Sample collection"),
    ("pcr_0_1", "M", "PCR"), ("assay_name", "M", "PCR"), ("assay_validation", "R", "PCR"),
    ("targetTaxonomicAssay", "M", "PCR"), ("targetTaxonomicScope", "R", "PCR"), ("target_gene", "HR", "PCR"),
    ("target_subfragment", "O", "PCR"), ("ampliconSize", "HR", "PCR"), ("pcr_primer_forward", "M", "PCR"),
    ("pcr_primer_reverse", "M", "PCR"), ("pcr_primer_name_forward", "R", "PCR"), ("pcr_primer_name_reverse", "R", "PCR"),
    ("pcr_primer_reference_forward", "HR", "PCR"), ("pcr_primer_reference_reverse", "HR", "PCR"),
    ("pcr_cond", "HR", "PCR"), ("pcr_cycles", "HR", "PCR"),
    ("barcoding_pcr_appr", "HR", "Library preparation sequencing"),
    ("sequencing_location", "O", "Library preparation sequencing"), ("platform", "HR", "Library preparation sequencing"),
    ("instrument", "HR", "Library preparation sequencing"), ("seq_kit", "HR", "Library preparation sequencing"),
    ("lib_layout", "R", "Library preparation sequencing"), ("expedition_id", "R", "Project"),
    ("bioproject_accession", "R", "Project"),
]
PROJECT_USER_FIELDS = ["wilderlab_account", "wilderlab_job_ids", "wilderlab_job_references",
                       "wilderlab_submission_dates", "wilderlab_assay_panels", "wilderlab_api_pulled_at",
                       "faire_generated_by"]

# EnvironmentType (Wilderlab) -> ENVO terms. Edit / extend here or in the defaults file
# ("environment_map"). Matching is a case-insensitive "contains".
ENVIRONMENT_MAP = [
    ("estuar", {"env_broad_scale": "estuarine biome [ENVO:01000020]", "env_medium": "estuarine water [ENVO:01000301]"}),
    ("marine", {"env_broad_scale": "marine biome [ENVO:00000447]", "env_medium": "sea water [ENVO:00002149]"}),
    ("sea", {"env_broad_scale": "marine biome [ENVO:00000447]", "env_medium": "sea water [ENVO:00002149]"}),
    ("ocean", {"env_broad_scale": "marine biome [ENVO:00000447]", "env_medium": "sea water [ENVO:00002149]"}),
    ("coast", {"env_broad_scale": "marine biome [ENVO:00000447]", "env_medium": "sea water [ENVO:00002149]"}),
    ("river", {"env_broad_scale": "freshwater river biome [ENVO:01000253]", "env_medium": "river water [ENVO:01000599]"}),
    ("stream", {"env_broad_scale": "freshwater river biome [ENVO:01000253]", "env_medium": "river water [ENVO:01000599]"}),
    ("lake", {"env_broad_scale": "freshwater lake biome [ENVO:01000252]", "env_medium": "lake water [ENVO:04000007]"}),
    ("pond", {"env_broad_scale": "freshwater lake biome [ENVO:01000252]", "env_medium": "fresh water [ENVO:00002011]"}),
    ("fresh", {"env_medium": "fresh water [ENVO:00002011]"}),
    ("groundwater", {"env_medium": "groundwater [ENVO:01001004]"}),
    ("sediment", {"env_medium": "sediment [ENVO:00002007]"}),
    ("soil", {"env_medium": "soil [ENVO:00001998]"}),
]


def environment_terms(env_type, extra_map=None):
    e = (env_type or "").lower()
    if not e:
        return {}
    for k, v in (extra_map or {}).items():
        if k.lower() in e:
            return dict(v)
    for k, v in ENVIRONMENT_MAP:
        if k in e:
            return dict(v)
    return {}


def faire_defaults_template():
    """Starter for --faire-defaults: every M/HR term Wilderlab can't fill, blank."""
    auto_sample = {"samp_name", "samp_category", "neg_cont_type", "pos_cont_type", "materialSampleID",
                   "rel_cont_id", "decimalLongitude", "decimalLatitude", "verbatimLongitude", "verbatimLatitude",
                   "eventDate", "verbatimEventDate", "samp_size", "samp_size_unit", "samp_vol_we_dna_ext",
                   "samp_vol_we_dna_ext_unit", "assay_name", "stationed_sample_dur", "filter_passive_active_0_1"}
    auto_project = {"short_name", "project_id", "assay_type", "checkls_ver", "mod_date", "pcr_0_1", "assay_name"}
    return {
        "_about": ("Defaults for the FAIRe sheets wilder_client.py writes from Wilderlab API data. Fill what you "
                   "know; blanks become 'missing: not provided'. 'sample' values apply to every sample (per-sample "
                   "values go in an overrides TSV: samp_name + FAIRe columns). environment_map maps a Wilderlab "
                   "EnvironmentType (case-insensitive contains) to ENVO terms."),
        "project": {t: "" for t, lv, _s in FAIRE_PROJECT_TERMS if lv in ("M", "HR", "R") and t not in auto_project},
        "sample": {t: "" for t, lv, _s in FAIRE_SAMPLE_TERMS if lv in ("M", "HR") and t not in auto_sample}
        | {"expedition_id": "", "samp_collect_method": "", "samp_collect_device": "", "filter_name": ""},
        "experimentRun": {"pcr_plate_id": "", "lib_conc_meth": "", "phix_perc": ""},
        "environment_map": {"Harbour": {"env_broad_scale": "marine biome [ENVO:00000447]",
                                        "env_local_scale": "harbour [ENVO:00000463]",
                                        "env_medium": "sea water [ENVO:00002149]"}},
    }


def load_defaults(path):
    if not path:
        return {}
    p = Path(path)
    if p.suffix.lower() in (".tsv", ".csv", ".txt"):
        out = {"project": {}, "sample": {}, "experimentRun": {}}
        for r in read_table_file(p):
            low = {_norm(k): v for k, v in r.items()}
            scope = (low.get("scope") or low.get("sheet") or "sample").strip()
            scope = {"projectmetadata": "project", "samplemetadata": "sample",
                     "experimentrunmetadata": "experimentRun"}.get(_norm(scope), scope)
            term, val = low.get("term") or low.get("termname"), low.get("value") or ""
            if term:
                out.setdefault(scope, {})[term] = val
        return out
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        raise WilderError(f"{p}: not valid JSON ({e})") from e
    return {k: v for k, v in d.items() if not k.startswith("_")}


def load_overrides(path):
    """Per-sample FAIRe values: a TSV/CSV keyed by samp_name, ClientSampleID or UID."""
    if not path:
        return {}
    out = {}
    for r in read_table_file(path):
        key = next((r[k] for k in r if _norm(k) in ("sampname", "clientsampleid", "uid", "sampleid") and r[k]), None)
        if key:
            out[key] = {k: v for k, v in r.items() if v != ""}
    return out


def _filled(v):
    s = str(v or "").strip().lower()
    return bool(s) and not s.startswith("missing") and not s.startswith("not provided")


def build_faire(project_id, jobs, samples, records_by_job, defaults=None, overrides=None,
                names=None, pulled_at=None):
    """FAIRe tables for Wilderlab samples.

    Returns {'sample': (header, rows), 'experimentRun': (...), 'project': rows,
    'completeness': {...}, 'sources': {term: source}} where rows are dicts."""
    defaults = defaults or {}
    overrides = overrides or {}
    d_proj, d_samp, d_run = defaults.get("project") or {}, defaults.get("sample") or {}, defaults.get("experimentRun") or {}
    env_map = defaults.get("environment_map") or {}
    names = names or resolve_sample_names(samples)
    job_by_id = {j["JobID"]: j for j in jobs}
    controls_by_job = {}
    for s in samples:
        if is_control(s):
            controls_by_job.setdefault(s["JobID"], []).append(names[s["UID"]])
    term_src = {}       # term -> {source: n}

    def note(term, src):
        term_src.setdefault(term, {})
        term_src[term][src] = term_src[term].get(src, 0) + 1

    sample_rows, run_rows = [], []
    for s in samples:
        j = job_by_id.get(s["JobID"], {})
        sn = names[s["UID"]]
        ctrl = is_control(s)
        lat, lon = fnum(s["Latitude"]), fnum(s["Longitude"])
        if lat == 0 and lon == 0:
            lat = lon = None
        vol = fnum(s["VolumeFilteredML"])
        dep = fnum(s["DeploymentDuration"])
        row, src = {}, {}

        def put(term, value, source):
            if value is None or str(value).strip() == "":
                return
            row[term], src[term] = str(value), source

        put("samp_name", sn, "wilderlab")
        put("samp_category", "negative control" if ctrl else "sample", "derived")
        put("neg_cont_type", "field negative" if ctrl else FAIRE_NA, "derived")
        put("pos_cont_type", FAIRE_NA, "derived")
        put("materialSampleID", f"wilderlab:{s['UID']}", "wilderlab")
        others = [c for c in controls_by_job.get(s["JobID"], []) if c != sn]
        put("rel_cont_id", " | ".join(others) if others and not ctrl else None, "derived")
        if lat is not None and lon is not None:
            put("decimalLatitude", round(lat, 6), "wilderlab")
            put("decimalLongitude", round(lon, 6), "wilderlab")
            put("verbatimLatitude", s["Latitude"], "wilderlab")
            put("verbatimLongitude", s["Longitude"], "wilderlab")
        elif ctrl:
            put("decimalLatitude", "not applicable: control sample", "derived")
            put("decimalLongitude", "not applicable: control sample", "derived")
        put("eventDate", iso_date(s["CollectionDate"]), "wilderlab")
        put("verbatimEventDate", s["CollectionDate"], "wilderlab")
        env = environment_terms(s["EnvironmentType"], env_map)
        if ctrl:
            for t in ("env_broad_scale", "env_local_scale", "env_medium"):
                put(t, "not applicable: control sample", "derived")
        for t, v in env.items():
            put(t, v, "derived")
        if vol is not None and vol > 0:
            put("samp_size", clean(vol), "wilderlab")
            put("samp_size_unit", "mL", "wilderlab")
            put("samp_vol_we_dna_ext", clean(vol), "wilderlab")
            put("samp_vol_we_dna_ext_unit", "mL", "wilderlab")
        if dep is not None and dep > 0:
            put("stationed_sample_dur", clean(s["DeploymentDuration"]), "wilderlab")
            put("filter_passive_active_0_1", "0", "derived")
        elif vol is not None and vol > 0:
            put("filter_passive_active_0_1", "1", "derived")
        panel = s.get("AssayPanel") or j.get("AssayPanel")      # public reports carry it per sample
        put("assay_name", panel or "Wilderlab eDNA panel", "wilderlab" if panel else "derived")
        depth = _depth_m(s.get("SamplingDepth"))
        if depth is not None:
            put("minimumDepthInMeters", clean(depth), "wilderlab")
            put("maximumDepthInMeters", clean(depth), "wilderlab")
        if s.get("Reference"):          # public reports: the client's site / reference name
            put("station_id", s["Reference"], "wilderlab")
        # user-defined Wilderlab columns
        for term, field in SAMPLE_USER_FIELDS:
            if field != "SAMPLE":
                put(term, s.get(field), "wilderlab")
        if d_proj.get("expedition_id"):
            put("expedition_id", d_proj["expedition_id"], "default")
        # defaults, then per-sample overrides (win over everything)
        for t, v in d_samp.items():
            if t not in row and str(v).strip():
                put(t, v, "default")
        ov = overrides.get(sn) or overrides.get(s["ClientSampleID"]) or overrides.get(s["UID"]) or {}
        for t, v in ov.items():
            if _norm(t) in ("sampname", "clientsampleid", "uid", "sampleid"):
                continue
            put(t, v, "override")
        for t, s_ in src.items():
            note(t, s_)
        sample_rows.append(row)

        recs = records_by_job.get(s["JobID"]) or []
        mine = [r for r in recs if r["UID"] == s["UID"]]
        rr, rsrc = {}, {}

        def rput(term, value, source):
            if value is None or str(value).strip() == "":
                return
            rr[term], rsrc[term] = str(value), source

        rput("samp_name", sn, "wilderlab")
        rput("assay_name", row.get("assay_name"), src.get("assay_name", "derived"))
        rput("lib_id", s["UID"], "wilderlab")
        rput("seq_run_id", f"wilderlab-job-{s['JobID']}" if s["JobID"] != "public" else
             f"wilderlab-public-{s.get('Batch') or s['UID']}", "derived")
        if recs:
            rput("output_read_count", sum(r["Count"] for r in mine), "derived")
            rput("otu_num_tax_assigned", len({r["TaxID"] for r in mine if r["Count"] > 0}), "derived")
        for t, v in d_run.items():
            if t not in rr and str(v).strip():
                rput(t, v, "default")
        for t, s_ in rsrc.items():
            note("experimentRun." + t, s_)
        run_rows.append(rr)

    # project sheet
    panels = sorted({j.get("AssayPanel") for j in jobs if j.get("AssayPanel")}
                    | {x.get("AssayPanel") for x in samples if x.get("AssayPanel")})
    accounts = sorted({s.get("AccountName") for s in samples if s.get("AccountName")})
    proj, psrc = {}, {}

    def pput(term, value, source):
        if value is None or str(value).strip() == "":
            return
        proj[term], psrc[term] = str(value), source

    pput("recordedBy", " | ".join(sorted({j.get("ContactName") for j in jobs if j.get("ContactName")})), "wilderlab")
    pput("project_contact", " | ".join(sorted({j.get("ContactEmail") for j in jobs if j.get("ContactEmail")})), "wilderlab")
    pput("institution", " | ".join(accounts), "wilderlab")
    refs = [j.get("JobReference") for j in jobs if j.get("JobReference")]
    pput("project_name", refs[0] if len(refs) == 1 else None, "wilderlab")
    pput("short_name", project_id, "derived")
    pput("project_id", project_id, "derived")
    pput("assay_type", "metabarcoding", "derived")
    pput("neg_cont_0_1", "1" if any(controls_by_job.values()) else None, "derived")
    pput("checkls_ver", FAIRE_CHECKLIST, "derived")
    pput("mod_date", (pulled_at or now_iso())[:10], "derived")
    pput("pcr_0_1", "1", "derived")
    pput("assay_name", " | ".join(panels) or "Wilderlab eDNA panel", "wilderlab" if panels else "derived")
    pput("sequencing_location", "Wilderlab (wilderlab.co)", "derived")
    for t, v in d_proj.items():
        if str(v).strip():
            pput(t, v, "default")
    pput("wilderlab_account", " | ".join(accounts), "wilderlab")
    pput("wilderlab_job_ids", " | ".join(j["JobID"] for j in jobs), "wilderlab")
    pput("wilderlab_job_references", " | ".join(refs), "wilderlab")
    pput("wilderlab_submission_dates", " | ".join(iso_date(j.get("SubmissionDate")) or j.get("SubmissionDate", "")
                                                 for j in jobs if j.get("SubmissionDate")), "wilderlab")
    pput("wilderlab_assay_panels", " | ".join(panels), "wilderlab")
    pput("wilderlab_api_pulled_at", pulled_at or now_iso(), "derived")
    pput("faire_generated_by", f"wilder_client.py {__version__} (from the Wilderlab API; not a Wilderlab product)", "derived")
    for t, s_ in psrc.items():
        note("project." + t, s_)

    # completeness: mandatory / highly recommended terms per sheet
    def comp(terms, rows, prefix=""):
        out = {"M": {"filled": 0, "total": 0, "missing": []}, "HR": {"filled": 0, "total": 0, "missing": []}}
        for t, lv, _sec in terms:
            if lv not in out:
                continue
            out[lv]["total"] += 1
            vals = [r.get(t) for r in rows]
            ok = rows and all(_filled(v) or str(v or "").lower().startswith("not applicable") for v in vals)
            if ok:
                out[lv]["filled"] += 1
            else:
                n_missing = sum(1 for v in vals if not (_filled(v) or str(v or "").lower().startswith("not applicable")))
                out[lv]["missing"].append({"term": t, "rows": n_missing})
        return out

    completeness = {"sampleMetadata": comp(FAIRE_SAMPLE_TERMS, sample_rows),
                    "experimentRunMetadata": comp(FAIRE_RUN_TERMS, run_rows),
                    "projectMetadata": comp(FAIRE_PROJECT_TERMS, [proj])}
    tot_m = sum(c["M"]["total"] for c in completeness.values())
    fil_m = sum(c["M"]["filled"] for c in completeness.values())
    completeness["summary"] = {"mandatoryFilled": fil_m, "mandatoryTotal": tot_m,
                               "hrFilled": sum(c["HR"]["filled"] for c in completeness.values() if isinstance(c, dict) and "HR" in c),
                               "hrTotal": sum(c["HR"]["total"] for c in completeness.values() if isinstance(c, dict) and "HR" in c)}
    return {"sample": sample_rows, "experimentRun": run_rows, "project": proj, "completeness": completeness,
            "sources": term_src, "names": names}


def faire_tsv_sample(rows):
    """sampleMetadata TSV text: '# requirement_level_code' and '# section' rows,
    then the header. Every FAIRe term column is kept (blank -> missing)."""
    user = []
    for r in rows:
        for k in r:
            if k not in {t for t, *_ in FAIRE_SAMPLE_TERMS} and k not in user:
                user.append(k)
    terms = list(FAIRE_SAMPLE_TERMS) + [(u, "O", "User defined") for u in user]
    return _faire_columns_tsv(terms, rows)


def faire_tsv_run(rows):
    return _faire_columns_tsv(FAIRE_RUN_TERMS, rows)


def _faire_columns_tsv(terms, rows):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter="\t", lineterminator="\n")
    w.writerow(["# requirement_level_code"] + [lv for _t, lv, _s in terms[1:]])
    w.writerow(["# section"] + [s for _t, _l, s in terms[1:]])
    w.writerow([t for t, *_ in terms])
    for r in rows:
        w.writerow([r.get(t) if str(r.get(t, "")).strip() else
                    (FAIRE_MISSING if lv in ("M", "HR") else "") for t, lv, _s in terms])
    return buf.getvalue()


def faire_tsv_project(proj):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter="\t", lineterminator="\n")
    w.writerow(["requirement_level_code", "section", "term_name", "project_level"])
    for t, lv, sec in FAIRE_PROJECT_TERMS:
        v = proj.get(t, "")
        w.writerow([lv, sec, t, v if str(v).strip() else (FAIRE_MISSING if lv in ("M", "HR") else "")])
    known = {t for t, *_ in FAIRE_PROJECT_TERMS}
    for t in PROJECT_USER_FIELDS + [k for k in proj if k not in known and k not in PROJECT_USER_FIELDS]:
        if t in proj and t not in known:
            w.writerow(["O", "User defined", t, proj[t]])
    return buf.getvalue()


def faire_texts(faire):
    return {"sampleMetadata": faire_tsv_sample(faire["sample"]),
            "experimentRunMetadata": faire_tsv_run(faire["experimentRun"]),
            "projectMetadata": faire_tsv_project(faire["project"])}


def faire_names(project_id):
    p = slug(project_id)
    return {"sampleMetadata": f"{p}_sampleMetadata.tsv", "experimentRunMetadata": f"{p}_experimentRunMetadata.tsv",
            "projectMetadata": f"{p}_projectMetadata.tsv"}


# ---------------------------------------------------------------- report workbook (Wilder_01 layout)
WLM_META_COLS = ["UID", "ClientSampleID", "SID", "CollectedBy", "CollectionDate", "Latitude", "Longitude",
                 "VolumeFilteredML", "DeploymentDuration", "EnvironmentType", "ClientNotes", "TICI",
                 "TICINoSeqs", "TICIQuantile", "TICIVersion", "AccountName", "ClientSampleID_original"]


def workbook_sheets(job, samples, records, names, taxonomy=None):
    """Rows for WLM<JobID>_api.xlsx in the layout build_mbon_html.py reads as
    Wilder_01 (metadata + aggregated), plus 'lineage' and 'records' sheets."""
    pj = public_fields(job)
    meta = [["Wilderlab Sample Batch Metadata (Wilderlab API)", None], [None, None]]
    for k in ("JobID", "SubmissionDate", "JobReference", "AccountName", "ContactName", "AssayPanel",
              "NumberOfSamples", "JobStatus", "MakeDataPublic", "JobNotes"):
        v = pj.get(k) if k != "AccountName" else next((s["AccountName"] for s in samples if s.get("AccountName")), "")
        if v:
            meta.append([f"{k}:", v])
    meta += [["Source:", f"Wilderlab API via wilder_client.py {__version__}"], ["PulledAt:", now_iso()], [None, None]]
    cols = list(WLM_META_COLS) + sorted({k for s in samples for k in s} - set(WLM_META_COLS) - {"JobID", "MakeDataPublic"})
    meta.append(cols)
    for s in samples:
        sn = names[s["UID"]]
        row = dict(s, ClientSampleID=sn, ClientSampleID_original=s["ClientSampleID"] if sn != s["ClientSampleID"] else "")
        meta.append([_cellval(row.get(c, "")) for c in cols])
    uids = [s["UID"] for s in samples]
    agg_by_tax, info = {}, {}
    for r in records:
        if r["UID"] not in names:
            continue
        t = r["TaxID"] or f"name:{r['Name']}"
        info.setdefault(t, r)
        cell = agg_by_tax.setdefault(t, {})
        cell[r["UID"]] = cell.get(r["UID"], 0) + r["Count"]
    agg = [["ScientificName", "Rank", "TaxID", "CommonName", "Group"] + [_cellval(u) for u in uids]]
    order = sorted(agg_by_tax, key=lambda t: (-sum(agg_by_tax[t].values()), info[t]["Name"]))
    for t in order:
        r = info[t]
        agg.append([r["Name"], r["Rank"] or "species", _cellval(r["TaxID"]), r["CommonName"] or None, r["Group"] or None]
                   + [agg_by_tax[t].get(u, 0) for u in uids])
    lin_rows = [["TaxID", "Name", "Rank", "Group"] + LINEAGE_RANKS]
    if taxonomy is not None and len(taxonomy):
        for t in order:
            r = info[t]
            lin = taxonomy.lineage(r["TaxID"])
            lin_rows.append([_cellval(r["TaxID"]), r["Name"], r["Rank"], r["Group"]] + [lin.get(k) for k in LINEAGE_RANKS])
    rec_rows = [RECORD_FIELDS + ["samp_name"]] + [[_cellval(r.get(f, "")) for f in RECORD_FIELDS] + [names.get(r["UID"], "")]
                                                    for r in records if r["UID"] in names]
    return {"metadata": meta, "aggregated": agg, "lineage": lin_rows, "records": rec_rows}


def _cellval(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return v
    s = str(v)
    if re.fullmatch(r"-?\d{1,15}", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        try:
            return float(s)
        except ValueError:
            return s
    return s


def write_workbook(path, sheets):
    try:
        import openpyxl
    except ImportError as e:
        raise WilderError("openpyxl is needed to write the report workbook (pip install openpyxl)") from e
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(path).with_suffix(".tmp.xlsx")
    wb.save(tmp)
    os.replace(tmp, path)


# ---------------------------------------------------------------- pull
def _md5(path):
    return hashlib.md5(Path(path).read_bytes()).hexdigest() if Path(path).is_file() else None


def existing_exports(proj_dir, job_id):
    """Wilderlab portal workbooks for this job already in the project (WLM<JobID>_<date>.xlsx)."""
    wd = Path(proj_dir) / "wilder"
    if not wd.is_dir():
        return []
    return sorted(p for p in wd.glob(f"WLM{job_id}*.xlsx")
                  if not p.name.startswith("~$") and not p.stem.endswith("_api"))


def manifest_mentions_job(manifest_path, job_id):
    """Rows of report_manifest.xlsx whose asv_report names a WLM<JobID> workbook."""
    mp = Path(manifest_path)
    if not mp.is_file():
        return []
    try:
        import openpyxl
        ws = openpyxl.load_workbook(mp, read_only=True).worksheets[0]
    except Exception as e:      # noqa: BLE001
        log.debug("manifest not readable: %s", e)
        return []
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []
    hdr = [_norm(h) for h in rows[0]]
    cols = [i for i, h in enumerate(hdr) if h in ("asvreport", "asv", "wilderreport", "wilder", "asvreports")]
    hits = []
    for r in rows[1:]:
        for i in cols:
            v = str(r[i] or "") if i < len(r) else ""
            if re.search(rf"WLM{re.escape(str(job_id))}(?!\d)", v) and "_api" not in v:
                hits.append(v)
    return hits


def write_project(dest, project_id, jobs, samples_by_job, records_by_job, taxonomy=None, defaults=None,
                  overrides=None, faire_file=None, allow_duplicate=False, manifest=None):
    """Write (or update) data/projects/<project_id>/ for the given jobs.
    Re-pulling a job replaces its files; FAIRe sheets are regenerated from every
    job saved in the project unless the user edited them (then a *.wilder_new.tsv
    is written next to them). Returns a summary dict."""
    proj = Path(dest) / slug(project_id)
    wdir, adir, fdir, mdir = proj / "wilder", proj / "wilder" / "api", proj / "faire", proj / "meta"
    for jb in jobs:
        dup = existing_exports(proj, jb["JobID"])
        if dup and not allow_duplicate:
            raise WilderError(f"job {jb['JobID']} is already in {proj.name}/wilder as a portal export "
                              f"({', '.join(p.name for p in dup)}). The report would count its samples twice — "
                              f"pass --allow-duplicate to add the API copy anyway, or pull into another project.", 409)
        if manifest and not allow_duplicate:
            hits = manifest_mentions_job(manifest, jb["JobID"])
            if hits:
                raise WilderError(f"job {jb['JobID']} is already in the report manifest ({hits[0]}) — "
                                  f"pass --allow-duplicate to add the API copy anyway.", 409)
    for d in (wdir, adir, mdir):
        d.mkdir(parents=True, exist_ok=True)
    state_path = mdir / "wilder_import.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
    pulled = now_iso()
    # raw API tables (minus access links / billing fields)
    for jb in jobs:
        jid = jb["JobID"]
        rows_ = [strip_sensitive(s) for s in samples_by_job[jid]]
        extra = sorted({k for r_ in rows_ for k in r_} - set(SAMPLE_FIELDS))
        (adir / f"samples_{jid}.csv").write_text(write_csv(rows_, SAMPLE_FIELDS + extra), encoding="utf-8")
        (adir / f"records_{jid}.csv").write_text(write_csv(records_by_job.get(jid) or [], RECORD_FIELDS), encoding="utf-8")
    all_jobs = {j["JobID"]: strip_sensitive(j) for j in (state.get("jobs") or [])}
    for jb in jobs:
        all_jobs[jb["JobID"]] = strip_sensitive(jb)
    job_list = [all_jobs[k] for k in sorted(all_jobs)]
    (adir / "jobs.csv").write_text(write_csv(job_list, JOB_FIELDS), encoding="utf-8")
    # every saved job of this project, for FAIRe + names
    samples_all, records_all = [], {}
    for jid in sorted(all_jobs):
        sp, rp = adir / f"samples_{jid}.csv", adir / f"records_{jid}.csv"
        s_rows = [norm_sample(s) for s in read_table_file(sp)] if sp.is_file() else []
        samples_all += s_rows
        records_all[jid] = [norm_record(r) for r in read_table_file(rp)] if rp.is_file() else []
    names = resolve_sample_names(samples_all)
    files = {"workbooks": [], "faire": [], "raw": sorted(str(p) for p in adir.glob("*.csv"))}
    for jid in sorted(all_jobs):
        s_rows = [s for s in samples_all if s["JobID"] == jid]
        wb_path = wdir / f"WLM{jid}_api.xlsx"
        write_workbook(wb_path, workbook_sheets(all_jobs[jid], s_rows, records_all.get(jid) or [], names, taxonomy))
        files["workbooks"].append(str(wb_path))
    faire = build_faire(project_id, job_list, samples_all, records_all, defaults, overrides, names, pulled)
    notes = []
    owned = state.get("faireFiles") or {}
    if faire_file:
        notes.append(f"FAIRe synthesis skipped: using {faire_file}")
    else:
        fdir.mkdir(parents=True, exist_ok=True)
        for kind, text in faire_texts(faire).items():
            fp = fdir / faire_names(project_id)[kind]
            if fp.is_file() and owned.get(fp.name) and _md5(fp) != owned.get(fp.name):
                alt = fp.with_name(fp.stem + ".wilder_new.tsv")
                alt.write_text(text, encoding="utf-8")
                notes.append(f"{fp.name} was edited by hand — kept it; the regenerated sheet is {alt.name}")
                files["faire"].append(str(fp))
                continue
            fp.write_text(text, encoding="utf-8")
            owned[fp.name] = _md5(fp)
            files["faire"].append(str(fp))
    state.update({"source": "Wilderlab API", "generator": f"wilder_client.py {__version__}", "project_id": project_id,
                  "updatedAt": pulled, "jobs": job_list, "faireFiles": owned, "faireFile": faire_file,
                  "faire": {"completeness": faire["completeness"], "sources": faire["sources"],
                            "mapping": faire_mapping_doc()},
                  "samples": {"count": len(samples_all), "names": names}, "notes": notes})
    state_path.write_text(json.dumps(state, indent=1, default=str), encoding="utf-8")
    return {"dir": str(proj), "project_id": project_id, "files": files, "faire": faire, "names": names,
            "samples": samples_all, "jobs": job_list, "notes": notes}


def faire_mapping_doc():
    return {
        "samp_name": "ClientSampleID (UID when absent / repeated; 'ClientSampleID-UID' for duplicates)",
        "materialSampleID": "'wilderlab:' + UID", "decimalLatitude/decimalLongitude": "Latitude / Longitude",
        "eventDate": "CollectionDate (ISO 8601)", "samp_size, samp_vol_we_dna_ext (+ _unit mL)": "VolumeFilteredML",
        "stationed_sample_dur": "DeploymentDuration (passive samplers)",
        "filter_passive_active_0_1": "0 when DeploymentDuration > 0, 1 when VolumeFilteredML > 0",
        "env_broad_scale / env_medium": "EnvironmentType via ENVIRONMENT_MAP (ENVO)",
        "samp_category / neg_cont_type": "'negative control' / 'field negative' when EnvironmentType or "
                                         "ClientSampleID says blank / control",
        "assay_name": "job AssayPanel", "lib_id": "UID (the column name in the aggregated sheet)",
        "seq_run_id": "'wilderlab-job-' + JobID", "output_read_count": "sum of record Counts",
        "otu_num_tax_assigned": "distinct TaxIDs detected",
        "recordedBy (project) / project_contact / institution": "job ContactName / ContactEmail / AccountName",
        "user defined": "wilderlab_uid, wilderlab_sid, wilderlab_job_id, recordedBy (CollectedBy), samp_comment "
                        "(ClientNotes), tici*, wilderlab_environment_type",
    }


def manifest_rows(project_id, summary, cruise=None):
    """report_manifest rows: one per sample, asv_report = WLM<JobID>_api."""
    fa = [Path(p).name for p in summary["files"]["faire"] if "experimentRun" not in Path(p).name]
    names = summary["names"]
    rows = []
    for s in summary["samples"]:
        rows.append({"sample_id": names[s["UID"]], "run": f"Wilder_WLM{s['JobID']}", "project": project_id,
                     "project_dir": slug(project_id), "cruise": cruise or "",
                     "metadata": "; ".join(fa), "asv_report": f"WLM{s['JobID']}_api", "disable": False,
                     "platform": ""})
    return rows


def add_manifest_rows(manifest_path, rows):
    """Append rows to report_manifest.xlsx (backup first; same project +
    sample_id + asv_report rows are skipped). Returns the number added."""
    try:
        import openpyxl
    except ImportError as e:
        raise WilderError("openpyxl is needed to edit report_manifest.xlsx (pip install openpyxl)") from e
    mp = Path(manifest_path)
    lock = mp.with_name("~$" + mp.name)
    if lock.exists():
        raise WilderError(f"{mp.name} looks open in Excel ({lock.name} exists) — close it and retry", 423)
    if mp.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        shutil.copy2(mp, mp.with_name(f"{mp.stem}.BACKUP_{stamp}_pre_wilder{mp.suffix}"))
        wb = openpyxl.load_workbook(mp)
        ws = wb.worksheets[0]
        hdr = [str(c.value).strip() if c.value is not None else "" for c in ws[1]]
    else:
        mp.parent.mkdir(parents=True, exist_ok=True)
        wb = openpyxl.Workbook()
        ws = wb.active
        hdr = ["sample_id", "run", "project", "project_dir", "cruise", "metadata", "k2_report", "asv_report",
               "barcodes", "disable", "platform"]
        ws.append(hdr)
    low = [_norm(h) for h in hdr]
    for need in ("asv_report", "project_dir"):
        if _norm(need) not in low:
            hdr.append(need)
            low.append(_norm(need))
            ws.cell(row=1, column=len(hdr), value=need)
    ix = lambda name: low.index(_norm(name)) if _norm(name) in low else None
    pi, si, ai = ix("project"), ix("sample_id"), ix("asv_report")
    existing = set()
    for r in ws.iter_rows(min_row=2, values_only=True):
        g = lambda i: str(r[i]).strip() if i is not None and i < len(r) and r[i] is not None else ""
        existing.add((g(pi), g(si), g(ai)))
    added = 0
    for row in rows:
        if (row["project"], row["sample_id"], row["asv_report"]) in existing:
            continue
        ws.append([row.get(h, row.get(_norm(h), None)) for h in hdr])
        added += 1
    wb.save(mp)
    return added


def fetch_jobs(client, job_ids, samples=None, progress=None, cancel=None):
    """(jobs, samples_by_job, records_by_job) for the given JobIDs; `samples`
    (UIDs) keeps only those samples."""
    keep = {clean(u) for u in samples} if samples else None
    jobs, s_by, r_by = [], {}, {}
    all_samples = client.samples()
    for i, jid in enumerate(job_ids):
        jid = clean(jid)
        if cancel and cancel():
            raise Cancelled()
        jb = client.job(jid)
        jobs.append(jb)
        ss = [s for s in all_samples if s["JobID"] == jid and (keep is None or s["UID"] in keep)]
        if not ss:
            raise WilderError(f"job {jid}: {'none of the requested samples' if keep else 'no samples'} on the account", 404)
        s_by[jid] = ss
        if progress:
            progress(f"records_{jid}", f"Records · job {jid}", "running", i, len(job_ids), None)
        recs = client.records(jid)
        uids = {s["UID"] for s in ss}
        r_by[jid] = [r for r in recs if r["UID"] in uids]
        if progress:
            progress(f"records_{jid}", f"Records · job {jid}", "done", len(r_by[jid]), len(r_by[jid]),
                     f"{len(r_by[jid])} records · {len(ss)} samples")
    return jobs, s_by, r_by


def pull_jobs(client, job_ids, project=None, dest=DEFAULT_PROJECTS, samples=None, defaults=None, overrides=None,
              faire_file=None, manifest=None, allow_duplicate=False, cruise=None, progress=None):
    jobs, s_by, r_by = fetch_jobs(client, job_ids, samples, progress)
    pid = project or (default_project_id(jobs[0]) if len(jobs) == 1 else f"wilderlab-{jobs[0]['JobID']}-{jobs[-1]['JobID']}")
    tax = client.taxonomy()
    summ = write_project(dest, pid, jobs, s_by, r_by, tax, defaults, overrides, faire_file, allow_duplicate, manifest)
    if manifest:
        rows = manifest_rows(pid, summ, cruise)
        if faire_file:
            for r in rows:
                r["metadata"] = Path(faire_file).name
        summ["manifestRows"] = rows
        summ["manifestAdded"] = add_manifest_rows(manifest, rows)
    return summ


# ---------------------------------------------------------------- report payload (browser side)
def import_payload(client, job_ids, samples=None, project=None, defaults=None, progress=None, cancel=None):
    """What the report needs to build layers itself: tables + lineage + FAIRe."""
    jobs, s_by, r_by = fetch_jobs(client, job_ids, samples, progress, cancel)
    samples_all = [s for j in jobs for s in s_by[j["JobID"]]]
    names = resolve_sample_names(samples_all)
    if progress:
        progress("taxa", "Taxonomy (lineages)", "running", 0, None, None)
    tax = client.taxonomy()
    taxids = {r["TaxID"] for rs in r_by.values() for r in rs}
    lin = tax.lineages(taxids) if len(tax) else {}
    if progress:
        progress("taxa", "Taxonomy (lineages)", "done", len(lin), len(taxids),
                 f"{len(lin)} lineages" if lin else "no taxa table — lineages skipped")
    pid = project or (default_project_id(jobs[0]) if len(jobs) == 1 else f"wilderlab-{jobs[0]['JobID']}-{jobs[-1]['JobID']}")
    faire = build_faire(pid, jobs, samples_all, r_by, defaults, None, names)
    return {"project": pid, "jobs": [public_fields(j) for j in jobs],
            "samples": [public_fields(s) for s in samples_all], "names": names,
            "records": {jid: rs for jid, rs in r_by.items()}, "lineage": lin,
            "faire": {"completeness": faire["completeness"], "sample": faire["sample"]},
            "taxaSource": tax.source if len(tax) else None}


# ---------------------------------------------------------------- public data (Wilderlab Explore)
# wilderlab.co/explore embeds the "Explore map" app (explore.wilderlab.co, R Shiny). It
# shows the samples customers chose to make public — single samples and multi-replicate
# batches — each with a public HTML report on S3 (wilderlab.openwaters/reports/<key>.html,
# CC BY-NC 4.0, © Wilderlab NZ Ltd). The map's marker list has no download URL of its own
# (it arrives over the app's websocket), so this module works from a *catalog snapshot*
# (data/wilder_public_catalog.json: id, coordinates, analysis, replicates, report key) that
# the report embeds and `public catalog --import` refreshes (docs/WILDER_IMPORT.md shows
# the one-line browser snippet that exports it). A report holds the sample information
# (date, environment, amount, panel, per-replicate reference / amount / depth) and the
# taxon table (Scientific name, Common name, Group, Rank, Sequence count per sample) as
# htmlwidget JSON; parse_public_report() reads both. Reports are ~15-30 MB (embedded
# libraries and photos) and the S3 bucket sends no CORS headers, so a report page can't
# fetch them: the bridge (or the CLI) reads only the needed tail with HTTP Range requests
# and caches the parsed result (a few kB) under data/wilder_cache/public/.
PUBLIC_SITE = "https://wilderlab.co/explore"
PUBLIC_APP = "https://explore.wilderlab.co/"
PUBLIC_REPORT_BASE = "https://s3.ap-southeast-2.amazonaws.com/wilderlab.openwaters/reports/"
PUBLIC_KEY_RE = re.compile(r"^[0-9a-f]{8,64}$")
PUBLIC_URL_RE = re.compile(r"wilderlab\.openwaters/reports/([0-9a-f]{8,64})\.html")
PUBLIC_CATALOG = Path(os.getenv("WILDERLAB_PUBLIC_CATALOG") or (REPO_ROOT / "data" / "wilder_public_catalog.json"))
PUBLIC_LICENSE = "CC BY-NC 4.0 — © Wilderlab NZ Ltd (public sample reports, wilderlab.co/explore)"
PUBLIC_FIELDS = ["kind", "id", "lat", "lon", "analysis", "reps", "report", "reference", "gold"]


def _lon180(v):
    v = fnum(v)
    if v is None:
        return None
    while v > 180:
        v -= 360
    while v < -180:
        v += 360
    return round(v, 7)


def normalize_public_catalog(d):
    """Accept the snapshot format, the browser-snippet export ({rows:[[kind,id,lat,lon,
    analysisIdx,reps,key,ref,green]], analyses:[…]}) or a list of dicts. Returns the
    snapshot dict (samples as dicts)."""
    if isinstance(d, list):
        d = {"samples": d}
    analyses = d.get("analyses") or []
    out = []
    rows = d.get("samples") if d.get("samples") is not None else d.get("rows") or []
    for r in rows:
        if isinstance(r, dict):
            e = {k: r.get(k) for k in PUBLIC_FIELDS}
        else:
            r = list(r) + [None] * 9
            green = r[8]
            e = {"kind": r[0], "id": r[1], "lat": r[2], "lon": r[3],
                 "analysis": analyses[r[4]] if isinstance(r[4], int) and r[4] < len(analyses) else r[4],
                 "reps": r[5], "report": r[6], "reference": r[7],
                 # the map legend: white markers = gold standard six-rep batches
                 "gold": (green in (0, False, "white")) if d.get("rows") is not None else bool(green)}
        e["kind"] = "batch" if str(e.get("kind") or "").upper().startswith("B") else "sample"
        e["id"] = clean(e.get("id"))
        m = PUBLIC_URL_RE.search(str(e.get("report") or ""))
        e["report"] = m.group(1) if m else clean(e.get("report"))
        if not e["id"] or not PUBLIC_KEY_RE.match(e["report"] or ""):
            continue
        e["lat"], e["lon"] = fnum(e.get("lat")), _lon180(e.get("lon"))
        e["reps"] = int(fnum(e.get("reps")) or 1)
        e["reference"] = clean(e.get("reference"))
        e["analysis"] = clean(e.get("analysis"))
        e["gold"] = bool(e.get("gold"))
        out.append(e)
    return {"version": 1, "source": d.get("source") or PUBLIC_APP, "site": PUBLIC_SITE,
            "capturedAt": d.get("capturedAt") or d.get("generatedAt") or now_iso(),
            "license": PUBLIC_LICENSE, "reportBase": PUBLIC_REPORT_BASE, "samples": out}


def compact_public_catalog(cat):
    """Small form embedded in reports: rows of PUBLIC_FIELDS (analysis as an index)."""
    an = sorted({e["analysis"] for e in cat["samples"] if e["analysis"]})
    rows = [["B" if e["kind"] == "batch" else "S", e["id"], e["lat"], e["lon"],
             an.index(e["analysis"]) if e["analysis"] in an else None, e["reps"], e["report"],
             e["reference"] or "", 1 if e["gold"] else 0] for e in cat["samples"]]
    return {"version": 1, "source": cat["source"], "site": PUBLIC_SITE, "capturedAt": cat["capturedAt"],
            "license": PUBLIC_LICENSE, "reportBase": PUBLIC_REPORT_BASE, "analyses": an,
            "fields": PUBLIC_FIELDS, "rows": rows}


def load_public_catalog(path=None):
    p = Path(path) if path else PUBLIC_CATALOG
    if not p.is_file():
        raise WilderError(f"no public catalog at {p} — export one from explore.wilderlab.co and run "
                          f"`python wilder_client.py public catalog --import <file>` (docs/WILDER_IMPORT.md)", 404)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        raise WilderError(f"{p}: not valid JSON ({e})") from e
    if d.get("rows") is not None and d.get("fields"):
        # compact form written by save_public_catalog
        d = {"samples": [dict(zip(d["fields"], r)) | {"analysis": (d.get("analyses") or [None] * 99)[r[4]]
                                                         if isinstance(r[4], int) else r[4],
                                                         "kind": r[0], "gold": bool(r[8])}
                         for r in d["rows"]], "capturedAt": d.get("capturedAt"), "source": d.get("source")}
    return normalize_public_catalog(d)


def save_public_catalog(cat, path=None):
    p = Path(path) if path else PUBLIC_CATALOG
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(compact_public_catalog(cat), separators=(",", ":")), encoding="utf-8")
    return p


def _km(lat1, lon1, lat2, lon2):
    import math
    r = math.pi / 180
    a = (math.sin((lat2 - lat1) * r / 2) ** 2 +
         math.cos(lat1 * r) * math.cos(lat2 * r) * math.sin((lon2 - lon1) * r / 2) ** 2)
    return 12742 * math.asin(min(1, math.sqrt(a)))


def search_public(cat, near=None, km=25.0, bbox=None, text=None, analysis=None, gold=None, kind=None, limit=None):
    """Filter catalog entries. near=(lat, lon) + km; bbox=(south, west, north, east)."""
    out = []
    for e in cat["samples"]:
        if e["lat"] is None or e["lon"] is None:
            continue
        if near and _km(near[0], near[1], e["lat"], e["lon"]) > km:
            continue
        if bbox:
            s, w, n, ea = bbox
            inlon = (w <= e["lon"] <= ea) if w <= ea else (e["lon"] >= w or e["lon"] <= ea)
            if not (s <= e["lat"] <= n and inlon):
                continue
        if text and text.lower() not in f"{e['id']} {e['reference']}".lower():
            continue
        if analysis and analysis.lower() not in (e["analysis"] or "").lower():
            continue
        if gold is not None and e["gold"] != gold:
            continue
        if kind and e["kind"] != kind:
            continue
        out.append(e)
    if near:
        out.sort(key=lambda e: _km(near[0], near[1], e["lat"], e["lon"]))
    return out[:limit] if limit else out


def resolve_public(cat, refs):
    """Catalog entries for ids ('532224', 'B74766' / '74766'), report keys or report URLs."""
    by_id, by_key = {}, {}
    for e in cat["samples"]:
        by_id.setdefault(e["id"], []).append(e)
        by_key[e["report"]] = e
    out, missing = [], []
    for ref in refs:
        r = clean(ref)
        m = PUBLIC_URL_RE.search(r)
        k = m.group(1) if m else r
        if k in by_key:
            out.append(by_key[k])
            continue
        want_batch = r[:1] in ("B", "b") and r[1:2].isdigit()
        hits = by_id.get(r[1:] if want_batch else r) or []
        if want_batch:
            hits = [e for e in hits if e["kind"] == "batch"]
        if hits:
            out.append(hits[0])
        else:
            missing.append(ref)
    if missing:
        raise WilderError(f"not in the public catalog: {', '.join(missing[:8])}"
                          f"{' …' if len(missing) > 8 else ''} (refresh it with `public catalog --import`)", 404)
    seen, uniq = set(), []
    for e in out:
        if e["report"] not in seen:
            seen.add(e["report"])
            uniq.append(e)
    return uniq


# -- report parsing ------------------------------------------------------------------
_JSON_SCRIPT_RE = re.compile(r'<script type="application/json" data-for="([^"]+)">(.*?)</script>', re.S)
_TH_RE = re.compile(r"<th[^>]*>(.*?)</th>", re.S)


def _html_text(v):
    import html as _h
    s = re.sub(r"<br\s*/?>", " / ", str(v or ""), flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", _h.unescape(s)).strip()


def _section(text, sid):
    i = text.find(f'<div id="{sid}"')
    if i < 0:
        return None
    j = text.find('<div id="', i + 10)
    k = text.find("</p>", i)
    return text[i: max(j, k + 4) if j > 0 else len(text)]


def _strong_fields(sec):
    out = {}
    if not sec:
        return out
    p_end = sec.find("</p>")
    body = sec[: p_end if p_end > 0 else len(sec)]
    for m in re.finditer(r"<strong>\s*([^<:]+?)\s*:\s*</strong>(.*?)(?=<strong>|$)", body, re.S):
        out[_html_text(m.group(1))] = _html_text(m.group(2)).strip(" /")
    return out


def _dt_tables(text):
    """[(container_headers, data_columns)] for every DataTables widget in the text."""
    out = []
    for m in _JSON_SCRIPT_RE.finditer(text):
        try:
            x = json.loads(m.group(2)).get("x") or {}
        except ValueError:
            continue
        if "data" not in x or "container" not in x:
            continue
        hdr = [_html_text(h) for h in _TH_RE.findall(x["container"])]
        out.append({"id": m.group(1), "headers": hdr, "data": x["data"]})
    return out


def parse_public_report(text):
    """Sample information + taxon table + TICI from a Wilderlab public report (full
    HTML or any tail of it that contains those sections). Missing parts are None."""
    rep = {"title": None, "kind": None, "info": {}, "samples": [], "taxa": None, "tici": [], "notes": None}
    m = re.search(r"<title>([^<]*)</title>", text)
    if m:
        rep["title"] = m.group(1).strip()
    job = _strong_fields(_section(text, "job-information"))
    info = _strong_fields(_section(text, "sample-information"))
    if job:
        rep["kind"], rep["info"] = "batch", job
    elif info:
        rep["kind"], rep["info"] = "sample", info
    co = rep["info"].get("Co-ordinates")
    if co and " / " in co:        # an unlabelled line after the coordinates is the assay panel ("Other")
        a, b = co.split(" / ", 1)
        rep["info"]["Co-ordinates"] = a.strip()
        rep["info"].setdefault("Assay panel", b.strip())
    add = _section(text, "additional-information")
    if add:
        t = _html_text(re.sub(r"<h3>.*?</h3>", "", add, flags=re.S))
        if t and "no additional information" not in t.lower():
            rep["notes"] = t
    for tb in _dt_tables(text):
        h, d = tb["headers"], tb["data"]
        low = [x.lower() for x in h]
        if "scientific name" in low:
            n_info = 4
            sample_cols = [x for x in h[n_info:] if x and x.lower() != "sequence count"]
            ncols = len(d)
            if not sample_cols:
                sample_cols = [""]          # single-sample report: one count column
            rows = []
            for i in range(len(d[0]) if d else 0):
                counts = {}
                for j, sc in enumerate(sample_cols):
                    ci = n_info + j
                    if ci < ncols:
                        v = fnum(d[ci][i])
                        if v:
                            counts[sc] = int(round(v))
                rows.append({"name": _html_text(d[0][i]), "common": _html_text(d[1][i]) if ncols > 1 else "",
                             "group": _html_text(d[2][i]) if ncols > 2 else "",
                             "rank": _html_text(d[3][i]).lower() if ncols > 3 else "", "counts": counts})
            rep["taxa"] = {"samples": sample_cols, "rows": rows}
        elif "tici score" in low:
            for i in range(len(d[0]) if d else 0):
                rec = {h[j]: (d[j][i] if j < len(d) else None) for j in range(len(h))}
                rep["tici"].append(rec)
        elif "sample number" in low and "reference" in low:
            for i in range(len(d[0]) if d else 0):
                rep["samples"].append({h[j]: _html_text(d[j][i]) for j in range(min(len(h), len(d)))})
    return rep


def public_report_complete(rep):
    return rep["taxa"] is not None and bool(rep["info"])


# -- fetching ------------------------------------------------------------------------------
def _http(url, headers=None, method="GET", timeout=60):
    req = urllib.request.Request(url, headers=dict({"User-Agent": USER_AGENT}, **(headers or {})), method=method)
    return urllib.request.urlopen(req, timeout=timeout)


class PublicReports:
    """Fetch + parse public reports (ranged reads from the end; parsed results cached)."""

    def __init__(self, base=None, cache_dir=DEFAULT_CACHE, timeout=60, chunk=3 << 20, demo_dir=None):
        self.demo_dir = Path(demo_dir) if demo_dir else None
        self.base = ("demo://examples/wilderlab_demo/public/reports/" if self.demo_dir else
                     (base or os.getenv("WILDERLAB_PUBLIC_BASE") or PUBLIC_REPORT_BASE).rstrip("/") + "/")
        self.cache = (Path(cache_dir) / "public") if cache_dir else None
        self.timeout, self.chunk = timeout, chunk
        self._lock = threading.Lock()

    def url(self, key):
        if not PUBLIC_KEY_RE.match(key or ""):
            raise WilderError(f"not a public report key: {key!r}", 400)
        return self.base + key + ".html"

    def _cached(self, key):
        if not self.cache:
            return None
        p = self.cache / f"{key}.json"
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                return None
        return None

    def get(self, key, progress=None, cancel=None, use_cache=True, quick=False):
        """Parsed report for a report key (dict, + 'key', 'url', 'bytesRead'). quick=True
        stops once the taxon table is read (no date / environment / volume — about a
        third of the bytes for reports with many photos)."""
        if use_cache:
            hit = self._cached(key)
            if hit and (quick or not hit.get("partial")):
                hit["cached"] = True
                return hit
        if self.demo_dir:
            p = self.demo_dir / f"{key}.html"
            if not p.is_file():
                raise WilderError(f"demo public report missing: {p}", 404)
            text = p.read_text(encoding="utf-8")
            rep, nread = parse_public_report(text), len(text)
        else:
            rep, nread = self._fetch_tail(key, progress, cancel, quick)
        rep.update({"key": key, "url": self.url(key), "bytesRead": nread, "fetchedAt": now_iso(),
                    "partial": not public_report_complete(rep)})
        if rep["taxa"] is None or (rep["partial"] and not quick):
            raise WilderError(f"report {key}: no taxon table / sample information found — the report "
                              f"layout may have changed", 502, self.url(key))
        if self.cache:
            try:
                self.cache.mkdir(parents=True, exist_ok=True)
                (self.cache / f"{key}.json").write_text(json.dumps(rep), encoding="utf-8")
            except OSError as e:
                log.debug("public cache not written: %s", e)
        return rep

    def _fetch_tail(self, key, progress=None, cancel=None, quick=False):
        url = self.url(key)
        try:
            with _http(url, method="HEAD", timeout=self.timeout) as r:
                size = int(r.headers.get("Content-Length") or 0)
        except urllib.error.HTTPError as e:
            raise WilderError(f"public report {key}: HTTP {e.code}", e.code, url) from None
        except urllib.error.URLError as e:
            raise WilderError(f"cannot reach {url.split('/')[2]} ({e.reason})", 502, url) from None
        buf, end, rep = b"", size, None
        while end > 0 or not size:
            if cancel and cancel():
                raise Cancelled()
            start = max(0, end - self.chunk) if size else 0
            hdr = {"Range": f"bytes={start}-{end - 1}"} if size else {}
            try:
                with _http(url, hdr, timeout=self.timeout) as r:
                    part = r.read()
                    ranged = r.status == 206
            except urllib.error.HTTPError as e:
                raise WilderError(f"public report {key}: HTTP {e.code}", e.code, url) from None
            except urllib.error.URLError as e:
                raise WilderError(f"cannot reach {url.split('/')[2]} ({e.reason})", 502, url) from None
            if not ranged:          # server ignored Range: we have the whole file
                buf, end = part, 0
            else:
                buf, end = part + buf, start
            if progress:
                progress(len(buf), size or None)
            rep = parse_public_report(buf.decode("utf-8", "replace"))
            if public_report_complete(rep) or (quick and rep["taxa"] is not None) or end <= 0 or not size:
                break
        return rep, len(buf)


def public_tables(entries, reports, taxonomy=None):
    """API-shaped (job, samples, records) from catalog entries + parsed reports, so the
    FAIRe synthesis, workbook writer, manifest and report builder are shared with the
    keyed API path. One sample row per physical sample (a batch has one per replicate)."""
    samples, records, panels = [], [], set()
    for e in entries:
        rep = reports[e["report"]]
        info = rep.get("info") or {}
        coords = [fnum(x) for x in re.split(r"[,;\s]+", info.get("Co-ordinates", "").strip()) if x][:2]
        lat = coords[0] if len(coords) == 2 and coords[0] is not None else e.get("lat")
        lon = _lon180(coords[1]) if len(coords) == 2 and coords[1] is not None else e.get("lon")
        panel = info.get("Assay panel", "")
        if panel:
            panels.add(panel)
        base = {"JobID": "public", "CollectionDate": info.get("Collected on", ""), "Latitude": lat, "Longitude": lon,
                "EnvironmentType": info.get("Environment type", ""), "AssayPanel": panel,
                "Analysis": e.get("analysis") or "", "ReportURL": rep.get("url") or PUBLIC_REPORT_BASE + e["report"] + ".html",
                "ClientNotes": rep.get("notes") or "", "AccountName": "", "SID": "", "ClientSampleID": "",
                "CollectedBy": info.get("Collected by", ""), "SponsoredBy": info.get("Sponsored by", ""),
                "MakeDataPublic": "Yes", "DeploymentDuration": ""}
        tici = {str(t.get("Sample number")): t for t in rep.get("tici") or []}
        if rep.get("kind") == "batch":
            reps_ = rep.get("samples") or [{"Sample number": c} for c in (rep["taxa"] or {}).get("samples") or []]
            for r_ in reps_:
                sid = clean(r_.get("Sample number"))
                samples.append(dict(base, UID=sid, Batch=e["id"], JobNumber=info.get("Job number", ""), Reference=r_.get("Reference") or e.get("reference") or "",
                                    VolumeFilteredML=clean(_volume_ml(r_.get("Sample amount"))),
                                    SamplingDepth=r_.get("Sampling depth") or "", **_tici_fields(tici.get(sid))))
        else:
            sid = clean(info.get("Sample number")) or e["id"]
            samples.append(dict(base, UID=sid, Batch="", Reference=info.get("Reference") or e.get("reference") or "",
                                VolumeFilteredML=clean(_volume_ml(info.get("Sample amount"))), SamplingDepth="",
                                **_tici_fields(tici.get(sid) or (rep.get("tici") or [None])[0])))
        tx = rep["taxa"] or {"samples": [], "rows": []}
        for row in tx["rows"]:
            for c, n in row["counts"].items():
                uid = c if c else sid
                tid = taxonomy.taxid_for(row["name"], row["rank"]) if taxonomy is not None and len(taxonomy) else ""
                records.append({"HID": "", "UID": clean(uid), "TaxID": tid, "Rank": row["rank"] or "species",
                                "Name": row["name"], "CommonName": row["common"], "Group": row["group"], "Count": n})
    job = {"JobID": "public", "JobReference": "Wilderlab Explore public samples",
           "AssayPanel": " | ".join(sorted(panels)), "JobStatus": "Public", "MakeDataPublic": "Yes",
           "SubmissionDate": "", "ContactName": "", "ContactEmail": "", "JobNotes": PUBLIC_LICENSE,
           "NumberOfSamples": str(len(samples))}
    return job, samples, records


def _tici_fields(t):
    if not t:
        return {"TICI": "", "TICINoSeqs": "", "TICIQuantile": "", "TICIVersion": ""}
    return {"TICI": clean(t.get("TICI score")), "TICINoSeqs": clean(t.get("TICI nseqs")),
            "TICIQuantile": clean(t.get("TICI quantile")), "TICIVersion": clean(t.get("TICI version"))}


def fetch_public(entries, reports_client, progress=None, cancel=None, quick=False):
    """Parsed reports {key: report} for catalog entries (progress(key, label, state, done, total, detail))."""
    out = {}
    for i, e in enumerate(entries):
        if cancel and cancel():
            raise Cancelled()
        key = e["report"]
        label = f"Report · {'batch' if e['kind'] == 'batch' else 'sample'} {e['id']}"
        if progress:
            progress(f"pub_{key}", label, "running", 0, None, None)
        rep = reports_client.get(key, progress=(lambda d, t, k=key, lb=label: progress(f"pub_{k}", lb, "running", d, t, None))
                                 if progress else None, cancel=cancel, quick=quick)
        out[key] = rep
        if progress:
            n = len((rep.get("taxa") or {}).get("rows") or [])
            progress(f"pub_{key}", label, "done", rep.get("bytesRead") or 0, rep.get("bytesRead") or 0,
                     f"{n} taxa · {rep['info'].get('Collected on', '?')}" + (" · cached" if rep.get("cached") else ""))
    return out


def public_payload(entries, reports, taxonomy=None, project=None, defaults=None):
    """Same shape as import_payload() so the report builds public layers the same way."""
    job, samples, records = public_tables(entries, reports, taxonomy)
    names = resolve_sample_names(samples)
    lin = {}
    if taxonomy is not None and len(taxonomy):
        lin = taxonomy.lineages({r["TaxID"] for r in records if r["TaxID"]})
    pid = project or "wilderlab-public"
    faire = build_faire(pid, [job], samples, {"public": records}, defaults, None, names)
    return {"project": pid, "public": True, "jobs": [job], "samples": samples, "names": names,
            "records": {"public": records}, "lineage": lin,
            "faire": {"completeness": faire["completeness"], "sample": faire["sample"]},
            "license": PUBLIC_LICENSE, "entries": entries}


# ---------------------------------------------------------------- public mirror (static sites)
MIRROR_FIELDS = ("key", "url", "kind", "info", "samples", "tici", "notes", "taxa", "fetchedAt")
FAILED_RETRY_DAYS = 7


def prefetch_public(cat, reports_client, workers=6, time_budget=None, max_new=None, out=None):
    """Read (and cache) every public report of the catalog that isn't cached yet, in parallel,
    stopping after time_budget seconds / max_new new reports — re-run to continue. Reports
    that failed are retried after FAILED_RETRY_DAYS days. Returns counts."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    out = out or sys.stderr
    cache = reports_client.cache
    if not cache:
        raise WilderError("prefetch needs a cache directory", 400)
    cache.mkdir(parents=True, exist_ok=True)
    failed_p = cache / "_failed.json"
    try:
        failed = json.loads(failed_p.read_text(encoding="utf-8")) if failed_p.is_file() else {}
    except ValueError:
        failed = {}
    now = time.time()
    recent = {k for k, v in failed.items()
              if now - datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() < FAILED_RETRY_DAYS * 86400}
    keys, seen = [], set()
    for e in cat["samples"]:
        k = e.get("report")
        if not k or k in seen or not PUBLIC_KEY_RE.match(k):
            continue
        seen.add(k)
        hit = reports_client._cached(k)
        if (hit and not hit.get("partial")) or k in recent:
            continue
        keys.append(k)
    todo = keys[:max_new] if max_new else keys
    deadline = now + time_budget if time_budget else None
    stats = {"catalog": len(seen), "missing": len(keys), "fetched": 0, "failed": 0, "bytes": 0, "stopped": False}
    out.write(f"public prefetch: {len(seen)} reports in the catalog, {len(keys)} not cached yet"
              f"{f' (doing at most {len(todo)})' if len(todo) < len(keys) else ''}\n")
    lock = threading.Lock()
    failed_before = dict(failed)
    abort = []          # set when nothing works at all (network down / blocked): stop, record nothing

    def one(k):
        if abort or (deadline and time.time() > deadline):
            return k, None, "skipped"
        try:
            r = reports_client.get(k, use_cache=False)
            return k, r, None
        except Exception as e:      # noqa: BLE001
            return k, None, str(e)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = [ex.submit(one, k) for k in todo]
        for i, f in enumerate(as_completed(futs), 1):
            k, r, err = f.result()
            with lock:
                if err == "skipped":
                    stats["stopped"] = True
                    continue
                if err:
                    stats["failed"] += 1
                    failed[k] = now_iso()
                    log.warning("public report %s: %s", k, err)
                    if not stats["fetched"] and stats["failed"] >= 20 and not abort:
                        abort.append(err)
                        out.write(f"  the first {stats['failed']} reports all failed — stopping without marking them "
                                  f"(is {reports_client.base} reachable?)\n")
                        failed = dict(failed_before)
                else:
                    stats["fetched"] += 1
                    stats["bytes"] += r.get("bytesRead") or 0
                    failed.pop(k, None)
                if not abort and (i % 25 == 0 or i == len(todo)):
                    out.write(f"  {i}/{len(todo)} · {stats['fetched']} ok · {stats['failed']} failed · "
                              f"{stats['bytes'] / 1e9:.1f} GB read\n")
                    failed_p.write_text(json.dumps(failed), encoding="utf-8")
    if abort:
        failed = failed_before
    failed_p.write_text(json.dumps(failed), encoding="utf-8")
    stats["aborted"] = bool(abort)
    if stats["stopped"] and not abort:
        out.write("  time budget reached — run again to continue\n")
    return stats


def export_public_mirror(cat, reports_client, dest):
    """Write the cached, complete reports of the catalog as <dest>/<key>.json (the fields the
    report page needs) + <dest>/index.json, for a static site: the page fetches them from its
    own origin, so no bridge and no CORS are needed."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    keys, seen = [], set()
    for e in cat["samples"]:
        k = e.get("report")
        if not k or k in seen:
            continue
        seen.add(k)
        hit = reports_client._cached(k)
        if not hit or hit.get("partial") or not hit.get("taxa"):
            continue
        (dest / f"{k}.json").write_text(json.dumps({f: hit.get(f) for f in MIRROR_FIELDS}, separators=(",", ":")),
                                        encoding="utf-8")
        keys.append(k)
    idx = {"version": 1, "builtAt": now_iso(), "catalogCapturedAt": cat.get("capturedAt"),
           "license": PUBLIC_LICENSE, "source": PUBLIC_REPORT_BASE, "keys": keys}
    (dest / "index.json").write_text(json.dumps(idx, separators=(",", ":")), encoding="utf-8")
    (dest / "README.txt").write_text(
        "Parsed taxon tables and sample information from Wilderlab's public eDNA sample reports\n"
        f"({PUBLIC_REPORT_BASE}<key>.html), as shown on https://wilderlab.co/explore.\n"
        f"License: {PUBLIC_LICENSE}. Attribution: Wilderlab NZ Ltd. Non-commercial use only.\n"
        "Generated by eDNA_processing/wilder_client.py public prefetch.\n", encoding="utf-8")
    return keys


def pull_public(entries, reports_client, project, dest=DEFAULT_PROJECTS, taxonomy=None, defaults=None,
                overrides=None, manifest=None, progress=None, quick=False):
    """Public samples -> data/projects/<project>/ (workbook WLMpublic_api.xlsx + FAIRe +
    manifest rows), merging with public samples pulled into the project before."""
    reports = fetch_public(entries, reports_client, progress, quick=quick)
    job, samples, records = public_tables(entries, reports, taxonomy)
    proj = Path(dest) / slug(project)
    adir = proj / "wilder" / "api"
    old_s = [norm_sample(s) for s in read_table_file(adir / "samples_public.csv")] if (adir / "samples_public.csv").is_file() else []
    old_r = [norm_record(r) for r in read_table_file(adir / "records_public.csv")] if (adir / "records_public.csv").is_file() else []
    new_uids = {s["UID"] for s in samples}
    samples = [s for s in old_s if s["UID"] not in new_uids] + samples
    records = [r for r in old_r if r["UID"] not in new_uids] + records
    job["NumberOfSamples"] = str(len(samples))
    panels = {s.get("AssayPanel") for s in samples if s.get("AssayPanel")}
    job["AssayPanel"] = " | ".join(sorted(panels))
    summ = write_project(dest, project, [job], {"public": samples}, {"public": records}, taxonomy, defaults,
                         overrides, None, True, None)
    if manifest:
        rows = manifest_rows(project, summ)
        summ["manifestRows"] = rows
        summ["manifestAdded"] = add_manifest_rows(manifest, rows)
    summ["license"] = PUBLIC_LICENSE
    return summ


# Browser console snippet (run on https://explore.wilderlab.co/) that downloads the current
# marker list as wilder_public_catalog.json — see docs/WILDER_IMPORT.md.
PUBLIC_EXPORT_SNIPPET = r"""(()=>{const c=Shiny.shinyapp.$values.plot0.x.calls.find(c=>c.method==='addAwesomeMarkers').args,P=c[6],an={},rows=[],t=document.createElement('textarea');for(let i=0;i<c[0].length;i++){const p=P[i]||'',m=/<strong>\s*(Sample|Batch)\s+([^<]+?)\s*<\/strong>/.exec(p),A=/Analysis:\s*([^<\n]+)/.exec(p),R=/replicates:\s*(\d+)/.exec(p),U=/reports\/([0-9a-f]+)\.html/.exec(p),F=/Reference:\s*([^<]*)<br>/.exec(p);if(!m||!U)continue;const a=A?A[1].trim():'';if(!(a in an))an[a]=Object.keys(an).length;t.innerHTML=F?F[1].trim():'';rows.push([m[1][0],m[2],c[0][i],c[1][i],an[a],R?+R[1]:null,U[1],t.value,c[2].markerColor[i]==='green'?1:0])}const b=new Blob([JSON.stringify({source:location.href,capturedAt:new Date().toISOString(),analyses:Object.keys(an),rows})],{type:'application/json'}),l=document.createElement('a');l.href=URL.createObjectURL(b);l.download='wilder_public_catalog.json';l.click();return rows.length+' public samples/batches'})()"""


# ---------------------------------------------------------------- report build
def build_report(projects, projects_dir, output, title=None, extra=None):
    """Run build_mbon_html.py for the given projects into `output`."""
    cmd = [sys.executable, str(REPO_ROOT / "build_mbon_html.py"), "--projects-dir", str(projects_dir),
           "--projects", ",".join(projects), "-o", str(output)]
    if title:
        cmd += ["--title", title]
    cmd += list(extra or [])
    log.info("building %s", output)
    subprocess.run(cmd, check=True)
    return output


# ---------------------------------------------------------------- jobs (bridge)
class Job:
    def __init__(self, req):
        self.id = uuid.uuid4().hex[:12]
        self.req = req
        self.state, self.created, self.started, self.finished = "queued", now_iso(), None, None
        self.steps, self.message, self.error, self.result, self.cancelled = [], "Waiting to start…", None, None, False
        self._lock = threading.Lock()

    def step(self, key, label=None, state=None, done=None, total=None, detail=None):
        with self._lock:
            s = next((x for x in self.steps if x["key"] == key), None)
            if s is None:
                s = {"key": key, "label": label or key, "state": "waiting", "done": 0, "total": None, "detail": None}
                self.steps.append(s)
            for k, v in (("label", label), ("state", state), ("done", done), ("total", total), ("detail", detail)):
                if v is not None:
                    s[k] = v

    def to_json(self):
        with self._lock:
            done = sum(1 for s in self.steps if s["state"] in ("done", "skipped"))
            return {"id": self.id, "state": self.state, "message": self.message, "error": self.error,
                    "created": self.created, "started": self.started, "finished": self.finished,
                    "request": self.req, "steps": [dict(s) for s in self.steps],
                    "progress": {"steps": len(self.steps), "done": done}, "hasResult": self.result is not None}


class JobManager:
    def __init__(self, client, projects_dir=DEFAULT_PROJECTS, keep=25, store=True, defaults=None,
                 public_catalog=None, public_reports=None):
        self.client, self.projects_dir, self.keep, self.store = client, Path(projects_dir), keep, store
        self.defaults = defaults or {}
        self.public_catalog = public_catalog        # callable -> catalog dict
        self.public_reports = public_reports        # PublicReports
        self.jobs = {}
        self._lock = threading.Lock()

    def start(self, req):
        job = Job(req)
        with self._lock:
            self.jobs[job.id] = job
            for old in sorted(self.jobs.values(), key=lambda j: j.created)[:-self.keep]:
                self.jobs.pop(old.id, None)
        threading.Thread(target=self._run, args=(job,), daemon=True, name=f"wilder-job-{job.id}").start()
        return job

    def get(self, jid):
        return self.jobs.get(jid)

    def _run(self, job):
        if job.req.get("public"):
            return self._run_public(job)
        req = job.req
        job.state, job.started = "running", now_iso()
        try:
            ids = [clean(x) for x in (req.get("jobs") or []) if clean(x)]
            if not ids:
                raise WilderError("jobs (a list of JobIDs) is required", 400)
            job.step("lookup", "Look up jobs on the Wilderlab account", "running")
            job.message = "Looking up " + ", ".join(ids) + "…"
            for jid in ids:
                self.client.job(jid)
            job.step("lookup", state="done", detail=f"{len(ids)} job(s)")
            for jid in ids:
                job.step(f"records_{jid}", f"Records · job {jid}")
            job.step("taxa", "Taxonomy (lineages)")
            if req.get("save"):
                job.step("save", "Save to data/projects/")

            def prog(key, label, state, done, total, detail):
                job.step(key, label, state, done, total, detail)
                if state == "running":
                    job.message = f"Downloading {label}…"

            payload = import_payload(self.client, ids, req.get("samples"), req.get("project"), self.defaults,
                                     progress=prog, cancel=lambda: job.cancelled)
            if req.get("save"):
                job.step("save", state="running")
                job.message = "Saving project files…"
                manifest = (self.projects_dir / "report_manifest.xlsx") if req.get("manifest") else None
                summ = pull_jobs(self.client, ids, payload["project"], self.projects_dir, req.get("samples"),
                                 self.defaults, None, None, manifest, bool(req.get("allowDuplicate")))
                payload["saved"] = {"dir": summ["dir"], "files": summ["files"], "notes": summ["notes"],
                                    "manifestAdded": summ.get("manifestAdded")}
                job.step("save", state="done", detail=summ["dir"])
            job.result = payload
            job.state, job.message = "done", f"Fetched {len(ids)} job(s)"
        except Cancelled:
            job.state, job.message = "cancelled", "Cancelled"
        except WilderError as e:
            job.state, job.error, job.message = "error", e.to_json(), str(e)
        except Exception as e:      # noqa: BLE001 — never leave a job hanging
            log.exception("import %s failed", job.id)
            job.state, job.error, job.message = "error", {"error": f"{type(e).__name__}: {e}", "status": 500}, str(e)
        finally:
            for s in job.steps:
                if s["state"] in ("running", "waiting") and job.state != "done":
                    s["state"] = "cancelled" if job.state == "cancelled" else ("error" if s["state"] == "running" else "waiting")
            job.finished = now_iso()


def _run_public(self, job):
    """Import job for public samples: fetch + parse each report, build the payload."""
    req = job.req
    job.state, job.started = "running", now_iso()
    try:
        refs = [clean(x) for x in req.get("public") or [] if clean(x)]
        if not refs:
            raise WilderError("public (a list of sample / batch ids or report keys) is required", 400)
        if len(refs) > PUBLIC_MAX_IMPORT:
            raise WilderError(f"at most {PUBLIC_MAX_IMPORT} public samples per import ({len(refs)} asked)", 400)
        if not self.public_catalog or not self.public_reports:
            raise WilderError("this bridge has no public catalog", 404)
        job.step("lookup", "Find the samples in the public catalog", "running")
        entries = resolve_public(self.public_catalog(), refs)
        job.step("lookup", state="done", detail=f"{len(entries)} report(s)")
        for e in entries:
            job.step(f"pub_{e['report']}", f"Report · {'batch' if e['kind'] == 'batch' else 'sample'} {e['id']}")
        if req.get("save"):
            job.step("save", "Save to data/projects/")

        def prog(key, label, state, done, total, detail):
            job.step(key, label, state, done, total, detail)
            if state == "running":
                job.message = f"Reading {label}…"

        reports = fetch_public(entries, self.public_reports, progress=prog, cancel=lambda: job.cancelled,
                               quick=bool(req.get("quick")))
        tax = self.client.taxonomy()
        payload = public_payload(entries, reports, tax, req.get("project") or "wilderlab-public", self.defaults)
        if req.get("save"):
            job.step("save", state="running")
            manifest = (self.projects_dir / "report_manifest.xlsx") if req.get("manifest") else None
            summ = pull_public(entries, self.public_reports, payload["project"], self.projects_dir, tax,
                               self.defaults, None, manifest, quick=bool(req.get("quick")))
            payload["saved"] = {"dir": summ["dir"], "files": summ["files"], "notes": summ["notes"],
                                "manifestAdded": summ.get("manifestAdded")}
            job.step("save", state="done", detail=summ["dir"])
        job.result = payload
        job.state, job.message = "done", f"Read {len(entries)} public report(s)"
    except Cancelled:
        job.state, job.message = "cancelled", "Cancelled"
    except WilderError as e:
        job.state, job.error, job.message = "error", e.to_json(), str(e)
    except Exception as e:      # noqa: BLE001
        log.exception("public import %s failed", job.id)
        job.state, job.error, job.message = "error", {"error": f"{type(e).__name__}: {e}", "status": 500}, str(e)
    finally:
        for s_ in job.steps:
            if s_["state"] in ("running", "waiting") and job.state != "done":
                s_["state"] = "cancelled" if job.state == "cancelled" else ("error" if s_["state"] == "running" else "waiting")
        job.finished = now_iso()


JobManager._run_public = _run_public
PUBLIC_MAX_IMPORT = int(os.getenv("WILDERLAB_PUBLIC_MAX", "200"))


# ---------------------------------------------------------------- bridge (HTTP)
def _local_origin(origin):
    if not origin or origin == "null":
        return False
    host = urllib.parse.urlparse(origin).hostname or ""
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost")


def load_bridge_token(path=None, create=True):
    p = Path(path) if path else CONF_DIR / "bridge_token"
    if p.is_file():
        t = p.read_text(encoding="utf-8").strip()
        if t:
            return t
    if not create:
        return None
    t = "-".join(secrets.token_hex(3) for _ in range(3))
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(t + "\n")
    except OSError as e:
        log.warning("bridge token not saved (%s) — it changes on every start", e)
    return t


class BridgeAPI:
    """Framework-neutral handler for `serve` and the Flask blueprint.
    handle() returns (status, content_type, body_bytes)."""

    def __init__(self, client=None, projects_dir=DEFAULT_PROJECTS, store=True, token=None,
                 allow_origins=(), defaults=None, public_catalog_path=None, public_reports=None):
        self.client = client or WilderClient(load_credentials())
        self.store = store
        self.token = token
        self.allow_origins = {o.rstrip("/") for o in allow_origins or ()}
        demo_pub = DEMO_DIR / "public"
        self.public_catalog_path = Path(public_catalog_path) if public_catalog_path else (
            demo_pub / "catalog.json" if self.client.demo else PUBLIC_CATALOG)
        self.public_reports = public_reports or PublicReports(
            cache_dir=None if self.client.demo else DEFAULT_CACHE,
            demo_dir=demo_pub / "reports" if self.client.demo else None)
        self._pub = None
        self.jobs = JobManager(self.client, projects_dir, store=store, defaults=defaults,
                               public_catalog=self.public_catalog, public_reports=self.public_reports)
        self.started = now_iso()

    def public_catalog(self):
        """The public catalog (re-read when the file changes)."""
        p = self.public_catalog_path
        mt = p.stat().st_mtime if p.is_file() else None
        if self._pub is None or self._pub[0] != mt:
            self._pub = (mt, load_public_catalog(p))
        return self._pub[1]

    @staticmethod
    def _json(status, obj):
        return status, "application/json", json.dumps(obj, default=str).encode("utf-8")

    def _authorised(self, origin, token):
        if self.client.demo or not self.token:
            return True
        if origin and origin.rstrip("/") in self.allow_origins:
            return True
        if origin and _local_origin(origin) and not token:
            return True       # pages served from this computer (api/run.sh, http.server)
        return bool(token) and hmac.compare_digest(str(token), self.token)

    def handle(self, method, path, query=None, body=None, origin=None, token=None):
        query = query or {}
        q1 = lambda k, d=None: (query.get(k) or [d])[0] if isinstance(query.get(k), list) else query.get(k, d)
        parts = [urllib.parse.unquote(p) for p in path.strip("/").split("/") if p]
        if parts[:2] == ["api", "wilderlab"]:
            parts = parts[2:]
        try:
            ok = self._authorised(origin, token)
            if method == "GET" and parts in ([], ["health"]):
                info = {"ok": True, "service": "wilder-bridge", "version": __version__,
                        "mode": "demo" if self.client.demo else "live", "tokenRequired": not ok,
                        "authorised": ok, "store": self.store, "started": self.started}
                try:
                    pc = self.public_catalog()
                    info["public"] = {"samples": len(pc["samples"]), "capturedAt": pc["capturedAt"]}
                except WilderError:
                    info["public"] = None
                if ok:
                    tax = self.client.taxonomy() if q1("taxa") in ("1", "true") else None
                    info.update({"credentials": self.client.has_credentials, "upstream": self.client.base,
                                 "taxa": ({"source": tax.source, "count": len(tax)} if tax is not None else None)})
                return self._json(200, info)
            # public Wilderlab Explore data needs no token (nothing private passes through)
            if parts[:1] == ["public"]:
                return self._public_route(method, parts[1:], q1)
            if method == "POST" and parts == ["imports"] and not ok:
                try:
                    req = json.loads((body or b"{}").decode("utf-8") or "{}")
                except ValueError:
                    return self._json(400, {"error": "request body must be JSON"})
                if isinstance(req, dict) and req.get("public") and not req.get("jobs") and not req.get("save"):
                    job = self.jobs.start({k: req[k] for k in ("public", "project", "quick") if k in req})
                    return self._json(202, {"job": job.to_json()})
            if len(parts) >= 2 and parts[0] == "imports" and not ok:
                job = self.jobs.get(parts[1])
                if job and job.req.get("public") and not job.req.get("save"):
                    ok = True
            if not ok:
                return self._json(401, {"error": "this bridge needs its token — paste the token printed by "
                                                 "`python wilder_client.py serve` (also in ~/.wilderlab/bridge_token)",
                                        "tokenRequired": True})
            if method == "GET" and parts == ["jobs"]:
                return self._json(200, {"jobs": [public_fields(j) | {"summary": j["summary"]} for j in self.client.catalog()],
                                        "mode": "demo" if self.client.demo else "live"})
            if method == "GET" and len(parts) == 3 and parts[0] == "jobs" and parts[2] == "preview":
                return self._json(200, self.client.preview(parts[1], q1("project"), self.jobs.defaults))
            if method == "GET" and len(parts) == 3 and parts[0] == "jobs" and parts[2] == "faire":
                jb = self.client.job(parts[1])
                ss = self.client.samples(parts[1])
                recs = {parts[1]: self.client.records(parts[1])}
                pid = q1("project") or default_project_id(jb)
                f = build_faire(pid, [jb], ss, recs, self.jobs.defaults)
                return self._json(200, {"project": pid, "names": faire_names(pid), "files": faire_texts(f),
                                        "completeness": f["completeness"]})
            if method == "POST" and parts == ["imports"]:
                try:
                    req = json.loads((body or b"{}").decode("utf-8") or "{}")
                except ValueError:
                    return self._json(400, {"error": "request body must be JSON"})
                if not isinstance(req, dict) or not (req.get("jobs") or req.get("public")):
                    return self._json(400, {"error": "jobs (a list of JobIDs) or public (sample ids) is required"})
                if req.get("save") and not self.store:
                    return self._json(403, {"error": "this bridge runs with --no-store: it doesn't write anything to disk"})
                if req.get("save") and self.client.demo:
                    return self._json(403, {"error": "the demo bridge doesn't save — use `wilder_client.py --demo pull`"})
                job = self.jobs.start(req)
                return self._json(202, {"job": job.to_json()})
            if len(parts) >= 2 and parts[0] == "imports":
                job = self.jobs.get(parts[1])
                if not job:
                    return self._json(404, {"error": f"no import {parts[1]} (the bridge may have restarted)"})
                if method == "DELETE" and len(parts) == 2:
                    job.cancelled = True
                    return self._json(200, {"job": job.to_json()})
                if method == "GET" and len(parts) == 2:
                    return self._json(200, {"job": job.to_json()})
                if method == "GET" and len(parts) == 3 and parts[2] == "result":
                    if job.state != "done":
                        return self._json(409, {"error": f"import is {job.state}", "job": job.to_json()})
                    return self._json(200, {"job": job.to_json(), "result": job.result})
            return self._json(404, {"error": f"unknown endpoint {method} /api/wilderlab/{'/'.join(parts)}"})
        except WilderError as e:
            return self._json(e.status if 400 <= (e.status or 0) < 600 else 502, e.to_json())
        except Exception as e:      # noqa: BLE001
            log.exception("bridge error")
            return self._json(500, {"error": f"{type(e).__name__}: {e}"})


def _public_route(self, method, parts, q1):
    if method != "GET":
        return self._json(405, {"error": "public routes are read-only"})
    if parts == ["catalog"]:
        cat = self.public_catalog()
        return self._json(200, compact_public_catalog(cat) | {"demo": self.client.demo})
    if parts == ["search"]:
        near = None
        if q1("near"):
            a, b = (float(x) for x in q1("near").split(","))
            near = (a, b)
        bbox = tuple(float(x) for x in q1("bbox").split(",")) if q1("bbox") else None
        hits = search_public(self.public_catalog(), near, float(q1("km", 25)), bbox, q1("q"), q1("analysis"),
                             None, None, int(q1("limit", 500)))
        return self._json(200, {"samples": hits})
    if len(parts) == 2 and parts[0] == "reports":
        e = resolve_public(self.public_catalog(), [parts[1]])[0]
        rep_ = self.public_reports.get(e["report"])
        return self._json(200, {"entry": e, "report": rep_})
    return self._json(404, {"error": f"unknown public endpoint /{'/'.join(parts)}"})


BridgeAPI._public_route = _public_route


def make_handler(api):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"wilder-bridge/{__version__}"

        def log_message(self, fmt, *args):
            log.debug("%s - %s", self.address_string(), fmt % args)

        def _cors(self):
            origin = self.headers.get("Origin")
            self.send_header("Access-Control-Allow-Origin", origin if origin else "*")
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Bridge-Token")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "600")

        def _send(self, status, ctype, data):
            self.send_response(status)
            self._cors()
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _dispatch(self, method):
            u = urllib.parse.urlparse(self.path)
            body = None
            if method == "POST":
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(min(n, 1 << 20)) if n else b""
            if not u.path.startswith("/api/wilderlab") and u.path not in ("/", "/health"):
                return self._send(404, "application/json", b'{"error":"not found"}')
            st, ct, data = api.handle(method, u.path, urllib.parse.parse_qs(u.query), body,
                                      self.headers.get("Origin"), self.headers.get("X-Bridge-Token"))
            log.info("%s %s -> %s", method, u.path[:120], st)
            self._send(st, ct, data)

        def do_GET(self):
            self._dispatch("GET")

        def do_HEAD(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_DELETE(self):
            self._dispatch("DELETE")
    return Handler


def serve(host=BRIDGE_HOST, port=BRIDGE_PORT, client=None, projects_dir=DEFAULT_PROJECTS, ready=None,
          store=True, token=None, allow_origins=(), defaults=None):
    api = BridgeAPI(client, projects_dir, store=store, token=token, allow_origins=allow_origins, defaults=defaults)
    httpd = ThreadingHTTPServer((host, port), make_handler(api))
    httpd.daemon_threads = True
    if ready:
        ready(httpd)
    print(f"Wilderlab bridge on http://{host}:{httpd.server_address[1]}/api/wilderlab  "
          f"({'DEMO account' if api.client.demo else 'live API' if api.client.cred else 'NO CREDENTIALS'})", flush=True)
    if api.token and not api.client.demo:
        print(f"Bridge token (paste once into the report's Wilderlab dialog): {api.token}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


# ---------------------------------------------------------------- CLI
def _cli_progress(key, label, state, done, total, detail):
    if state == "running":
        sys.stderr.write(f"\r  ↓ {label[:52]:<52}")
    elif state == "done":
        sys.stderr.write(f"\r  ✓ {label[:52]:<52} {detail or ''}\n")
    sys.stderr.flush()


def _print_completeness(c, out=sys.stdout):
    s = c["summary"]
    out.write(f"  FAIRe: {s['mandatoryFilled']}/{s['mandatoryTotal']} mandatory and "
              f"{s['hrFilled']}/{s['hrTotal']} highly-recommended terms filled for every row\n")
    for sheet in ("sampleMetadata", "experimentRunMetadata", "projectMetadata"):
        miss = [m["term"] + (f" ({m['rows']} row{'s' if m['rows'] != 1 else ''})" if sheet == "sampleMetadata" else "")
                for m in c[sheet]["M"]["missing"]]
        if miss:
            out.write(f"    {sheet}: missing M → {', '.join(miss)}\n")


def _cli_public(args, client, defaults, out):
    if args.action == "snippet":
        out.write(PUBLIC_EXPORT_SNIPPET + "\n")
        return 0
    cat_path = Path(args.catalog) if args.catalog else (DEMO_DIR / "public" / "catalog.json" if client.demo else PUBLIC_CATALOG)
    if args.action == "catalog" and args.import_file:
        cat = normalize_public_catalog(json.loads(Path(args.import_file).read_text(encoding="utf-8")))
        if not cat["samples"]:
            raise WilderError(f"{args.import_file}: no public samples found in it", 400)
        p = save_public_catalog(cat, cat_path)
        out.write(f"✓ {len(cat['samples'])} public samples/batches → {p}\n")
        return 0
    cat = load_public_catalog(cat_path)
    reps = PublicReports(cache_dir=None if client.demo else DEFAULT_CACHE,
                         demo_dir=DEMO_DIR / "public" / "reports" if client.demo else None)
    near = tuple(float(x) for x in args.near.split(",")) if args.near else None
    bbox = tuple(float(x) for x in args.bbox.split(",")) if args.bbox else None
    if args.action == "catalog":
        from collections import Counter
        c = Counter((e["kind"], e["analysis"]) for e in cat["samples"])
        out.write(f"{len(cat['samples'])} public samples/batches, captured {cat['capturedAt']} from {cat['source']}\n")
        for (k, a), n in sorted(c.items()):
            out.write(f"  {k:<6} {a or '-':<14} {n}\n")
        out.write(f"  license: {PUBLIC_LICENSE}\n")
        return 0
    if args.action == "prefetch":
        if args.workers or args.time_budget or args.max or not args.mirror:
            st = prefetch_public(cat, reps, workers=args.workers or 6, time_budget=args.time_budget,
                                 max_new=args.max, out=out)
            out.write(f"✓ {st['fetched']} report(s) read ({st['bytes'] / 1e9:.2f} GB), {st['failed']} failed, "
                      f"{st['missing'] - st['fetched'] - st['failed']} still to do\n")
        if args.mirror:
            keys = export_public_mirror(cat, reps, args.mirror)
            out.write(f"✓ mirror: {len(keys)} of {len(cat['samples'])} reports → {args.mirror}\n")
        return 0
    if args.action == "search" or (args.action == "pull" and args.all):
        hits = search_public(cat, near, args.km, bbox, args.text, args.analysis, True if args.gold else None,
                             None, args.limit)
        if args.action == "search":
            if args.json:
                json.dump(hits, out, indent=1)
                return 0
            for e in hits:
                d = f"  {_km(near[0], near[1], e['lat'], e['lon']):6.1f} km" if near else ""
                out.write(f"{'B' if e['kind'] == 'batch' else ' '}{e['id']:<10} {e['lat']:>10.5f} {e['lon']:>11.5f}  "
                          f"{e['analysis'] or '-':<13} {e['reps']}×{'  gold' if e['gold'] else '      '}{d}  {e['reference']}\n")
            out.write(f"{len(hits)} hit(s) (limit {args.limit})\n")
            return 0
        entries = hits
    else:
        if not args.ids:
            raise WilderError("give sample / batch ids, report keys or URLs (or --all with search options)", 400)
        entries = resolve_public(cat, args.ids)
    if args.action == "show":
        for e in entries:
            rep_ = reps.get(e["report"], progress=lambda d, t: sys.stderr.write(f"\r  ↓ {d / 1e6:.1f} MB"), quick=args.quick)
            sys.stderr.write("\r")
            tx = rep_["taxa"] or {"rows": [], "samples": []}
            out.write(f"{e['kind']} {e['id']}  {rep_['url']}\n")
            for k, v in rep_["info"].items():
                out.write(f"  {k}: {v}\n")
            out.write(f"  taxa: {len(tx['rows'])} ({sum(1 for r in tx['rows'] if r['rank'] == 'species')} species)"
                      f"{' · replicates: ' + ', '.join(c for c in tx['samples'] if c) if any(tx['samples']) else ''}"
                      f"  · read {rep_['bytesRead'] / 1e6:.1f} MB{' (cached)' if rep_.get('cached') else ''}\n")
            for r in tx["rows"][:8]:
                out.write(f"    {sum(r['counts'].values()):>8}  {r['name']}  ({r['group']})\n")
        return 0
    # pull
    dest = Path(args.out)
    manifest = (dest / "report_manifest.xlsx") if args.manifest == "__default__" else args.manifest
    if len(entries) > PUBLIC_MAX_IMPORT:
        raise WilderError(f"{len(entries)} reports — at most {PUBLIC_MAX_IMPORT} per pull (WILDERLAB_PUBLIC_MAX)", 400)
    summ = pull_public(entries, reps, args.project, dest, client.taxonomy(), defaults, load_overrides(args.overrides),
                       manifest, progress=_cli_progress, quick=args.quick)
    out.write(f"✓ {summ['project_id']}: {len(summ['samples'])} public samples → {summ['dir']}\n")
    _print_completeness(summ["faire"]["completeness"], out)
    if manifest:
        out.write(f"  manifest: {summ.get('manifestAdded', 0)} row(s) added to {manifest}\n")
    out.write(f"  license: {PUBLIC_LICENSE}\n")
    if args.build:
        target = REPO_ROOT / "reports" / f"{slug(args.project)}.html"
        build_report([args.project], dest, target, extra=[] if manifest else ["--include-unmanifested"])
        out.write(f"✓ report: {target}\n")
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="wilder_client.py", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog="examples:\n"
                                       "  python wilder_client.py login\n"
                                       "  python wilder_client.py jobs\n"
                                       "  python wilder_client.py show 601833\n"
                                       "  python wilder_client.py pull 601833 --project MyBay --manifest\n"
                                       "  python wilder_client.py --demo serve\n"
                                       "  python wilder_client.py demo\n")
    p.add_argument("--demo", action="store_true", help="use the synthetic demo account (no keys, no network)")
    p.add_argument("--credentials", help="JSON file with key / secret / xapikey")
    p.add_argument("--api-url", default=None, help=f"API endpoint (default {API_URL}; env WILDERLAB_API_URL)")
    p.add_argument("--taxa-file", help="Wilderlab taxa table (CSV/TSV: TaxID, ParentTaxID, Rank, Name, …) for lineages")
    p.add_argument("--faire-defaults", help="JSON (or scope/term/value TSV) with FAIRe values Wilderlab doesn't have")
    p.add_argument("--json", action="store_true", help="print JSON instead of text")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("login", help="store API keys in ~/.wilderlab/credentials.json (mode 600)")
    s.add_argument("--check", action="store_true", help="only test the stored keys")
    sub.add_parser("jobs", help="list the account's jobs with sample counts")
    s = sub.add_parser("show", help="one job: samples, dates, extent, FAIRe gaps")
    s.add_argument("job")
    s.add_argument("--samples", action="store_true", help="also list every sample")
    s = sub.add_parser("pull", help="download job(s) into data/projects/<project>/ (+ FAIRe sheets)")
    s.add_argument("jobs", nargs="+", help="JobID(s)")
    s.add_argument("--project", help="project folder / id (default wilderlab-<JobID>); may be an existing project")
    s.add_argument("--samples", help="comma-separated UIDs, or @file, to keep only those samples")
    s.add_argument("--out", default=str(DEFAULT_PROJECTS), help="projects folder (default data/projects)")
    s.add_argument("--overrides", help="per-sample FAIRe values (TSV/CSV keyed by samp_name, ClientSampleID or UID)")
    s.add_argument("--faire", help="use this existing FAIRe sample sheet / MBON_Data workbook instead of synthesizing one")
    s.add_argument("--cruise", help="manifest 'cruise' value for these samples")
    s.add_argument("--allow-duplicate", action="store_true", help="add a job that is already in the project as a portal export")
    s.add_argument("--manifest", nargs="?", const="__default__",
                   help="also add rows to report_manifest.xlsx (default <out>/report_manifest.xlsx)")
    s.add_argument("--build", action="store_true", help="then build reports/<project>.html")
    s = sub.add_parser("pull-all", help="every job on the account (one project per job unless --project)")
    s.add_argument("--project", help="put every job into this one project")
    s.add_argument("--out", default=str(DEFAULT_PROJECTS))
    s.add_argument("--only", help="comma-separated JobIDs")
    s.add_argument("--exclude", help="comma-separated JobIDs to leave out")
    s.add_argument("--manifest", nargs="?", const="__default__")
    s.add_argument("--build", action="store_true", help="then build reports/wilderlab.html")
    s = sub.add_parser("faire", help="write only the synthesized FAIRe TSVs for job(s)")
    s.add_argument("jobs", nargs="+")
    s.add_argument("--project")
    s.add_argument("--overrides")
    s.add_argument("-o", "--outdir", default=".")
    sub.add_parser("faire-defaults", help="print a starter defaults JSON for --faire-defaults")
    s = sub.add_parser("public", help="public samples from wilderlab.co/explore (no API key needed)",
                       description="Public Wilderlab Explore samples: catalog snapshot, search, reports, pull.")
    s.add_argument("action", choices=["catalog", "search", "show", "pull", "prefetch", "snippet"],
                   help="catalog: show / --import the snapshot; search: filter it; show: read one report; "
                        "pull: reports -> data/projects/<project>/; prefetch: read + cache every catalog report "
                        "(and --mirror DIR for a static site); snippet: print the browser export snippet")
    s.add_argument("ids", nargs="*", help="sample / batch ids (B74766 for a batch), report keys or report URLs")
    s.add_argument("--import", dest="import_file", help="(catalog) a JSON exported from explore.wilderlab.co")
    s.add_argument("--catalog", help=f"catalog file (default {PUBLIC_CATALOG}; env WILDERLAB_PUBLIC_CATALOG)")
    s.add_argument("--near", help="(search) LAT,LON")
    s.add_argument("--km", type=float, default=25.0, help="(search) radius for --near (default 25)")
    s.add_argument("--bbox", help="(search) SOUTH,WEST,NORTH,EAST")
    s.add_argument("--text", help="(search) id / reference contains")
    s.add_argument("--analysis", help="(search) Comprehensive / Basic / Other")
    s.add_argument("--gold", action="store_true", help="(search) gold standard six-replicate batches only")
    s.add_argument("--limit", type=int, default=50)
    s.add_argument("--all", action="store_true", help="(pull) every search hit (with the search options)")
    s.add_argument("--quick", action="store_true",
                   help="(show / pull) read only the taxon table: skips date, environment and volume, reads much less")
    s.add_argument("--project", default="wilderlab-public", help="(pull) project folder / id")
    s.add_argument("--out", default=str(DEFAULT_PROJECTS))
    s.add_argument("--overrides")
    s.add_argument("--manifest", nargs="?", const="__default__")
    s.add_argument("--build", action="store_true")
    s.add_argument("--workers", type=int, help="(prefetch) parallel downloads (default 6)")
    s.add_argument("--time-budget", type=float, help="(prefetch) stop starting new reports after this many seconds")
    s.add_argument("--max", type=int, help="(prefetch) read at most this many new reports")
    s.add_argument("--mirror", help="(prefetch) write the cached reports as <DIR>/<key>.json + index.json "
                                    "for a static site (alone: export only, no downloads)")
    s = sub.add_parser("serve", help="run the local bridge used by the report's Wilderlab dialog")
    s.add_argument("--host", default=BRIDGE_HOST)
    s.add_argument("--port", type=int, default=BRIDGE_PORT)
    s.add_argument("--projects-dir", default=str(DEFAULT_PROJECTS))
    s.add_argument("--no-store", action="store_true", help="never write to disk (no 'save to data/projects')")
    s.add_argument("--token", help="bridge token (default: ~/.wilderlab/bridge_token, created on first start)")
    s.add_argument("--no-token", action="store_true",
                   help="answer any page without a token (anyone who can open a page in your browser could "
                        "then read your Wilderlab results through the bridge)")
    s.add_argument("--allow-origin", action="append", default=[],
                   help="trusted report origin, e.g. https://<user>.github.io (repeatable)")
    s = sub.add_parser("demo", help="pull the synthetic demo account and build the demo report")
    s.add_argument("--out", default=str(DEMO_DIR / "projects"))
    s.add_argument("-o", "--output", default=str(REPO_ROOT / "examples" / "wilderlab_demo_report.html"))
    return p


def _client_from_args(args):
    if args.demo:
        return WilderClient(demo=True, taxa_file=args.taxa_file)
    return WilderClient(load_credentials(args.credentials), base=args.api_url, taxa_file=args.taxa_file)


def _samples_arg(v):
    if not v:
        return None
    if v.startswith("@"):
        return [ln.strip() for ln in Path(v[1:]).read_text(encoding="utf-8").splitlines() if ln.strip()]
    return [x.strip() for x in v.split(",") if x.strip()]


def main(argv=None):
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s | %(levelname)-7s | %(message)s", datefmt="%H:%M:%S")
    out = sys.stdout
    try:
        if args.cmd == "faire-defaults":
            json.dump(faire_defaults_template(), out, indent=2)
            out.write("\n")
            return 0
        if args.cmd == "login":
            if not args.check:
                cred = {"key": input("API access key id (key): ").strip(),
                        "secret": getpass.getpass("Secret access key (secret): ").strip(),
                        "xapikey": getpass.getpass("X-API-Key (xapikey): ").strip()}
                if not all(cred.values()):
                    raise WilderError("all three values are needed")
                out.write(f"saved {save_credentials(cred, args.credentials)}\n")
            c = WilderClient(load_credentials(args.credentials), base=args.api_url)
            js = c.jobs()
            out.write(f"✓ keys work — {len(js)} job(s) on this account\n")
            return 0
        client = _client_from_args(args)
        defaults = load_defaults(args.faire_defaults)
        if args.cmd == "jobs":
            jobs = client.catalog()
            if args.json:
                json.dump([public_fields(j) | {"summary": j["summary"]} for j in jobs], out, indent=1)
                return 0
            for j in jobs:
                sm = j["summary"]
                dr = f"{sm['dateRange'][0]} → {sm['dateRange'][1]}" if sm["dateRange"] else "no dates"
                out.write(f"{j['JobID']}  {j.get('JobReference') or '':<28} {sm['samples']:>4} samples "
                          f"({sm['controls']} controls, {sm['withCoords']} with coords)  {dr}  "
                          f"{j.get('AssayPanel') or ''}  [{j.get('JobStatus') or ''}]\n")
            out.write(f"{len(jobs)} job(s){' (demo account)' if client.demo else ''}\n")
        elif args.cmd == "show":
            pv = client.preview(args.job, defaults=defaults)
            if args.json:
                json.dump(pv if args.samples else {k: v for k, v in pv.items() if k != "samples"}, out, indent=1)
                return 0
            j, sm = pv["job"], pv["summary"]
            out.write(f"Job {j['JobID']}  {j.get('JobReference') or ''}\n  panel: {j.get('AssayPanel') or '-'}  "
                      f"status: {j.get('JobStatus') or '-'}  submitted: {j.get('SubmissionDate') or '-'}\n")
            out.write(f"  {sm['samples']} samples ({sm['controls']} controls, {sm['withCoords']} with coordinates)\n")
            if sm["dateRange"]:
                out.write(f"  dates: {sm['dateRange'][0]} → {sm['dateRange'][1]}\n")
            if sm["bbox"]:
                b = sm["bbox"]
                out.write(f"  extent: lat {b[0]:.4f}…{b[2]:.4f}, lon {b[1]:.4f}…{b[3]:.4f}\n")
            out.write("  environments: " + ", ".join(f"{k} ({v})" for k, v in sm["environments"].items()) + "\n")
            _print_completeness(pv["faire"]["completeness"], out)
            if args.samples:
                for s in pv["samples"]:
                    out.write(f"   {s['uid']}  {s['samp_name']:<24} {s['date'] or '-':<10} "
                              f"{s['lat'] if s['lat'] is not None else '-':>10} {s['lon'] if s['lon'] is not None else '-':>11} "
                              f"{s['environment'] or ''}{'  [control]' if s['control'] else ''}\n")
        elif args.cmd in ("pull", "pull-all"):
            dest = Path(args.out)
            manifest = (dest / "report_manifest.xlsx") if args.manifest == "__default__" else args.manifest
            if args.cmd == "pull":
                groups = [(args.project, args.jobs)]
            else:
                ids = [j["JobID"] for j in client.jobs()]
                only = set(_samples_arg(args.only) or [])
                excl = set(_samples_arg(args.exclude) or [])
                ids = [i for i in ids if (not only or i in only) and i not in excl]
                groups = [(args.project, ids)] if args.project else [(None, [i]) for i in ids]
            built = []
            for proj, ids in groups:
                summ = pull_jobs(client, ids, proj, dest, _samples_arg(getattr(args, "samples", None)), defaults,
                                 load_overrides(getattr(args, "overrides", None)), getattr(args, "faire", None),
                                 manifest, getattr(args, "allow_duplicate", False), getattr(args, "cruise", None),
                                 progress=_cli_progress)
                built.append(summ["project_id"])
                out.write(f"✓ {summ['project_id']}: {len(summ['samples'])} samples → {summ['dir']}\n")
                for f in summ["files"]["workbooks"] + summ["files"]["faire"]:
                    out.write(f"    {f}\n")
                _print_completeness(summ["faire"]["completeness"], out)
                for n in summ["notes"]:
                    out.write(f"  note: {n}\n")
                if manifest:
                    out.write(f"  manifest: {summ.get('manifestAdded', 0)} row(s) added to {manifest}\n")
            if args.build:
                if not manifest:
                    out.write("  (--build without --manifest: the report builder only loads manifest rows; "
                              "adding --include-unmanifested)\n")
                target = (REPO_ROOT / "reports" / (f"{slug(built[0])}.html" if len(built) == 1 else "wilderlab.html"))
                build_report(built, dest, target, extra=[] if manifest else ["--include-unmanifested"])
                out.write(f"✓ report: {target}\n")
        elif args.cmd == "faire":
            jobs, s_by, r_by = fetch_jobs(client, args.jobs)
            pid = args.project or default_project_id(jobs[0])
            samples = [s for j in jobs for s in s_by[j["JobID"]]]
            f = build_faire(pid, jobs, samples, r_by, defaults, load_overrides(args.overrides))
            od = Path(args.outdir)
            od.mkdir(parents=True, exist_ok=True)
            for kind, text in faire_texts(f).items():
                fp = od / faire_names(pid)[kind]
                fp.write_text(text, encoding="utf-8")
                out.write(f"✓ {fp}\n")
            _print_completeness(f["completeness"], out)
        elif args.cmd == "public":
            return _cli_public(args, client, defaults, out)
        elif args.cmd == "serve":
            token = None if (args.no_token or client.demo) else (args.token or os.getenv("WILDERLAB_BRIDGE_TOKEN")
                                                                  or load_bridge_token())
            serve(args.host, args.port, client, args.projects_dir, store=not args.no_store, token=token,
                  allow_origins=args.allow_origin, defaults=defaults)
        elif args.cmd == "demo":
            demo_client = WilderClient(demo=True)
            dest = Path(args.out)
            if dest.exists():
                shutil.rmtree(dest)
            dest.mkdir(parents=True)
            manifest = dest / "report_manifest.xlsx"
            dflt = load_defaults(args.faire_defaults or (DEMO_DIR / "faire_defaults.json"))
            ovr = load_overrides(DEMO_DIR / "sample_overrides.tsv") if (DEMO_DIR / "sample_overrides.tsv").is_file() else {}
            ids = [j["JobID"] for j in demo_client.jobs()]
            summ = pull_jobs(demo_client, ids, "WilderlabDemo", dest, None, dflt, ovr, None, manifest,
                             progress=_cli_progress)
            out.write(f"✓ demo project: {summ['dir']} ({len(summ['samples'])} samples, {len(ids)} jobs)\n")
            _print_completeness(summ["faire"]["completeness"], out)
            pub_cat = load_public_catalog(DEMO_DIR / "public" / "catalog.json")
            pub = PublicReports(cache_dir=None, demo_dir=DEMO_DIR / "public" / "reports")
            psumm = pull_public(pub_cat["samples"], pub, "WilderlabPublicDemo", dest, demo_client.taxonomy(), dflt,
                                None, manifest, progress=_cli_progress)
            out.write(f"✓ public demo project: {psumm['dir']} ({len(psumm['samples'])} samples from "
                      f"{len(pub_cat['samples'])} public reports)\n")
            icons = REPO_ROOT / "examples" / "icons"
            build_report(["WilderlabDemo", "WilderlabPublicDemo"], dest, args.output, title="Wilderlab demo — API + public samples (synthetic data)",
                         extra=["--wilder-demo", "--no-wilder-public-catalog"] + (["--icons-dir", str(icons)] if (icons / "manifest.json").is_file() else []))
            out.write(f"✓ report: {args.output}\n")
        return 0
    except WilderError as e:
        sys.stderr.write(f"error: {e}\n")
        return 2
    except subprocess.CalledProcessError as e:
        sys.stderr.write(f"error: report build failed ({e})\n")
        return 3


if __name__ == "__main__":
    sys.exit(main())
