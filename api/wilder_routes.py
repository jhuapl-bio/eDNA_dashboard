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
Wilderlab bridge for the Flask API: mounts wilder_client.BridgeAPI at
/api/wilderlab/* so the report's "Import from Wilderlab" dialog can use
`bash api/run.sh` (port 5050) as well as the standalone
`python wilder_client.py serve` (port 5052). See wilder_client.py for the routes.

Credentials come from WILDERLAB_KEY / WILDERLAB_SECRET / WILDERLAB_XAPIKEY or
~/.wilderlab/credentials.json; without them the bridge answers health checks and
explains how to log in. WILDERLAB_DEMO=1 serves the synthetic demo account.
Pages not served from this computer must send the bridge token
(WILDERLAB_BRIDGE_TOKEN, else ~/.wilderlab/bridge_token).
"""

import logging
import os
import sys

from flask import Blueprint, Response, request

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

import wilder_client as wc  # noqa: E402

log = logging.getLogger("mbon.api.wilder")
wilder_bp = Blueprint("wilder", __name__, url_prefix="/api/wilderlab")
_api = None


def _bridge():
    global _api
    if _api is None:
        demo = os.getenv("WILDERLAB_DEMO", "").lower() in ("1", "true", "yes")
        try:
            client = wc.WilderClient(demo=True) if demo else wc.WilderClient(wc.load_credentials())
        except wc.WilderError as e:
            log.warning("Wilderlab credentials not usable (%s) — the bridge will say so", e)
            client = wc.WilderClient(None)
        token = None if demo else (os.getenv("WILDERLAB_BRIDGE_TOKEN") or wc.load_bridge_token())
        origins = [o.strip() for o in os.getenv("WILDERLAB_ALLOW_ORIGINS", "").split(",") if o.strip()]
        _api = wc.BridgeAPI(client, wc.DEFAULT_PROJECTS, token=token, allow_origins=origins,
                            defaults=wc.load_defaults(os.getenv("WILDERLAB_FAIRE_DEFAULTS")))
        log.info("Wilderlab bridge ready (%s)", "demo account" if demo else
                 ("live API" if client.cred else "no credentials — run `python wilder_client.py login`"))
    return _api


@wilder_bp.route("", defaults={"sub": ""}, methods=["GET", "POST", "DELETE"])
@wilder_bp.route("/<path:sub>", methods=["GET", "POST", "DELETE"])
def wilder_bridge(sub):
    status, ctype, data = _bridge().handle(request.method, "/api/wilderlab/" + sub,
                                           request.args.to_dict(flat=False), request.get_data(),
                                           request.headers.get("Origin"), request.headers.get("X-Bridge-Token"))
    return Response(data, status=status, content_type=ctype)


@wilder_bp.after_request
def _private_network(resp):
    resp.headers["Access-Control-Allow-Private-Network"] = "true"
    return resp
