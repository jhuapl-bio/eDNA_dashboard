// Wilderlab public-report relay — a Cloudflare Worker.
//
// Wilderlab's public eDNA sample reports (wilderlab.co/explore) live on S3, which sends no
// CORS headers, so a web page (e.g. the GitHub Pages report) can't read them itself. This
// Worker relays GET / HEAD (with Range) for exactly those report files, adds CORS for the
// origins you allow, and keeps nothing: no cache, no storage, no logging of contents. The
// page reads the last few MB of each report through it and parses them in the browser.
//
// Routes:  GET /health                       -> {"ok":true,"service":"wilder-relay",...}
//          GET|HEAD /reports/<16 hex>.html   -> the report (Range passed through)
// Settings (wrangler.toml [vars] or the Cloudflare dashboard):
//   ALLOWED_ORIGINS  comma-separated origins allowed to call it from a browser ("*" = any)
//   UPSTREAM         report store base (default Wilderlab's public S3 prefix)
// Reports are CC BY-NC 4.0 — © Wilderlab NZ Ltd.

const UPSTREAM_DEFAULT = "https://s3.ap-southeast-2.amazonaws.com/wilderlab.openwaters/reports/";
const REPORT = /^\/reports\/([0-9a-f]{16})\.html$/;
const PASS = ["Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Last-Modified", "ETag"];

function corsHeaders(request, env) {
  const origin = request.headers.get("Origin") || "";
  const allowed = String(env.ALLOWED_ORIGINS || "").split(",").map((s) => s.trim().replace(/\/+$/, "")).filter(Boolean);
  const ok = !origin || allowed.includes("*") || allowed.includes(origin);
  const h = { "Cache-Control": "no-store", "X-Relay-Stores": "nothing" };
  if (origin && ok) {
    Object.assign(h, {
      "Access-Control-Allow-Origin": origin,
      "Vary": "Origin",
      "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
      "Access-Control-Allow-Headers": "Range",
      "Access-Control-Expose-Headers": "Content-Length, Content-Range, Accept-Ranges",
      "Access-Control-Max-Age": "86400",
    });
  }
  return { ok, headers: h };
}

function json(obj, status, headers) {
  return new Response(JSON.stringify(obj), { status, headers: { ...headers, "Content-Type": "application/json" } });
}

export default {
  async fetch(request, env = {}) {
    const url = new URL(request.url);
    const cors = corsHeaders(request, env);
    if (request.method === "OPTIONS") return new Response(null, { status: cors.ok ? 204 : 403, headers: cors.headers });
    if (!cors.ok) return json({ error: "origin not allowed — add it to ALLOWED_ORIGINS" }, 403, cors.headers);
    if (url.pathname === "/" || url.pathname === "/health") {
      return json({ ok: true, service: "wilder-relay", version: 1, stores: "nothing",
                    license: "Wilderlab public reports: CC BY-NC 4.0 — © Wilderlab NZ Ltd" }, 200, cors.headers);
    }
    if (request.method !== "GET" && request.method !== "HEAD") return json({ error: "method not allowed" }, 405, cors.headers);
    const m = REPORT.exec(url.pathname);
    if (!m) return json({ error: "not a public report path (/reports/<16 hex>.html)" }, 404, cors.headers);
    const fwd = {};
    const range = request.headers.get("Range");
    if (range) {
      if (!/^bytes=\d*-\d*$/.test(range)) return json({ error: "unsupported Range" }, 416, cors.headers);
      fwd.Range = range;
    }
    let up;
    try {
      up = await fetch(String(env.UPSTREAM || UPSTREAM_DEFAULT) + m[1] + ".html",
                       { method: request.method, headers: fwd, cf: { cacheTtl: 0, cacheEverything: false } });
    } catch (e) {
      return json({ error: "report store unreachable" }, 502, cors.headers);
    }
    const out = new Headers(cors.headers);
    for (const k of PASS) { const v = up.headers.get(k); if (v) out.set(k, v); }
    return new Response(request.method === "HEAD" ? null : up.body, { status: up.status, headers: out });
  },
};
