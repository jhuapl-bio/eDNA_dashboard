"""A stand-in for the Wilderlab API (connect.wilderlab.co.nz/edna/) for tests.

Serves the synthetic demo account (examples/wilderlab_demo/api/*.csv) the way the
real API does — JSON {"message": "<csv>"} — and checks every request the way API
Gateway would: an AWS SigV4 Authorization header for MOCK_KEY / MOCK_SECRET
(region ap-southeast-2, service execute-api) plus the X-API-Key header.

    with MockWilderlab() as m:
        client = WilderClient(MOCK_CRED, base=m.url)
"""
import json
import re
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import wilder_client as wc

MOCK_KEY = "AKIDMOCKWILDERLAB01"
MOCK_SECRET = "mock/secret+key/for+tests/0000000000000"
MOCK_XAPIKEY = "mock-x-api-key-0000"
MOCK_CRED = {"key": MOCK_KEY, "secret": MOCK_SECRET, "xapikey": MOCK_XAPIKEY}
DEMO_API = Path(wc.DEMO_DIR) / "api"


class MockWilderlab:
    def __init__(self, api_dir=DEMO_API, check_signature=True):
        self.api_dir = Path(api_dir)
        self.check = check_signature
        self.requests = []
        mock = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, obj):
                body = json.dumps(obj).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                u = urllib.parse.urlsplit(self.path)
                q = dict(urllib.parse.parse_qsl(u.query))
                mock.requests.append({"path": u.path, "query": q, "headers": dict(self.headers)})
                if u.path != "/edna/":
                    return self._send(404, {"message": "Not Found"})
                if self.headers.get("X-API-Key") != MOCK_XAPIKEY:
                    return self._send(403, {"message": "Forbidden"})
                if mock.check:
                    auth = self.headers.get("Authorization") or ""
                    amz = self.headers.get("x-amz-date") or ""
                    url = f"https://{self.headers.get('Host')}{self.path}"
                    want = wc.sigv4_headers("GET", url, MOCK_KEY, MOCK_SECRET, amz_date=amz)["Authorization"]
                    if not amz or auth != want:
                        return self._send(403, {"message": "The request signature we calculated does not match the signature you provided."})
                tb = q.get("query")
                if tb not in ("jobs", "samples", "records"):
                    return self._send(400, {"message": f"unknown query {tb}"})
                if tb == "records":
                    if not re.fullmatch(r"\d{6}", q.get("JobID", "")):
                        return self._send(400, {"message": "JobID required"})
                    p = mock.api_dir / f"records_{q['JobID']}.csv"
                else:
                    p = mock.api_dir / f"{tb}.csv"
                text = p.read_text(encoding="utf-8") if p.is_file() else ""
                return self._send(200, {"message": text})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/edna/"
        self._t = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
