"""deploy/wilder-relay/worker.js (Cloudflare Worker) run under Node with a stubbed upstream fetch:
only public report paths are relayed, Range passes through, CORS only for allowed origins,
and nothing is cacheable."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

WORKER = Path(__file__).resolve().parents[1] / "deploy" / "wilder-relay" / "worker.js"

SCRIPT = r"""
import worker from "./worker.mjs";
const calls = [];
globalThis.fetch = async (url, init) => {
  calls.push({ url, range: (init.headers || {}).Range || null, method: init.method });
  return new Response(init.method === "HEAD" ? null : "abcdef",
    { status: (init.headers || {}).Range ? 206 : 200,
      headers: { "Content-Length": "6", "Content-Range": "bytes 0-5/100", "Content-Type": "text/html", "Set-Cookie": "x=1" } });
};
const env = { ALLOWED_ORIGINS: "https://site.example, http://localhost:8000" };
const go = async (path, opts = {}) => {
  const r = await worker.fetch(new Request("https://relay.example" + path, opts), env);
  const h = {}; r.headers.forEach((v, k) => (h[k] = v));
  return { status: r.status, headers: h, body: r.body ? await r.text() : "" };
};
const out = {
  health: await go("/health"),
  report: await go("/reports/0123456789abcdef.html", { headers: { Origin: "https://site.example", Range: "bytes=-3" } }),
  head: await go("/reports/0123456789abcdef.html", { method: "HEAD" }),
  badOrigin: await go("/reports/0123456789abcdef.html", { headers: { Origin: "https://evil.example" } }),
  badPath: await go("/reports/../x.html"),
  otherUrl: await go("/https://example.com/"),
  post: await go("/reports/0123456789abcdef.html", { method: "POST", body: "x" }),
  preflight: await go("/reports/0123456789abcdef.html", { method: "OPTIONS", headers: { Origin: "http://localhost:8000" } }),
  calls,
};
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    d = tmp_path_factory.mktemp("relay")
    shutil.copy(WORKER, d / "worker.mjs")
    (d / "t.mjs").write_text(SCRIPT, encoding="utf-8")
    r = subprocess.run([node, "t.mjs"], cwd=d, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_health_and_relay(result):
    assert json.loads(result["health"]["body"])["stores"] == "nothing"
    rep = result["report"]
    assert rep["status"] == 206 and rep["body"] == "abcdef"
    assert rep["headers"]["access-control-allow-origin"] == "https://site.example"
    assert rep["headers"]["cache-control"] == "no-store" and "set-cookie" not in rep["headers"]
    assert "Content-Range" in rep["headers"]["access-control-expose-headers"]
    assert result["calls"][0] == {"url": "https://s3.ap-southeast-2.amazonaws.com/wilderlab.openwaters/reports/0123456789abcdef.html",
                                  "range": "bytes=-3", "method": "GET"}
    assert result["head"]["status"] == 200 and result["head"]["body"] == ""


def test_refuses_everything_else(result):
    assert result["badOrigin"]["status"] == 403
    assert result["badPath"]["status"] == 404 and result["otherUrl"]["status"] == 404
    assert result["post"]["status"] == 405
    assert result["preflight"]["status"] == 204
    assert result["preflight"]["headers"]["access-control-allow-headers"] == "Range"
    assert len(result["calls"]) == 2          # only the GET + HEAD of a report reached upstream
