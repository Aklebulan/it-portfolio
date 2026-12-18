import os
import re
import urllib.parse


def serve_static(handler, path, static):
    assets = {
        "/": ("index.html", "text/html; charset=utf-8"),
        "/app.js": ("app.js", "text/javascript; charset=utf-8"),
        "/app-auth.js": ("app-auth.js", "text/javascript; charset=utf-8"),
        "/app-settings.js": ("app-settings.js", "text/javascript; charset=utf-8"),
        "/push-settings.js": ("push-settings.js", "text/javascript; charset=utf-8"),
        "/service-worker.js": ("service-worker.js", "text/javascript; charset=utf-8"),
        "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json; charset=utf-8"),
        "/push-icon.svg": ("push-icon.svg", "image/svg+xml; charset=utf-8"),
        "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
        "/push-icon.png": ("apple-touch-icon.png", "image/png"),
        "/app-render.js": ("app-render.js", "text/javascript; charset=utf-8"),
        "/world-panel.js": ("world-panel.js", "text/javascript; charset=utf-8"),
        "/style.css": ("style.css", "text/css; charset=utf-8"),
        "/style-settings.css": ("style-settings.css", "text/css; charset=utf-8"),
        "/style-trophies.css": ("style-trophies.css", "text/css; charset=utf-8"),
        "/auth.css": ("auth.css", "text/css; charset=utf-8"),
    }
    if path not in assets:
        return handler.json_response(404, {"error": "Not found."})
    filename, mime = assets[path]
    try:
        body = (static / filename).read_bytes()
    except OSError:
        return handler.json_response(404, {"error": "Not found."})
    handler.send_response(200)
    handler.send_header("Content-Type", mime)
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("X-Frame-Options", "DENY")
    handler.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
    handler.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    connect_src = "'self'"
    try:
        configured_url = urllib.parse.urlsplit(os.environ.get("SUPABASE_URL", "").strip())
        configured_port = configured_url.port
    except ValueError:
        configured_url, configured_port = urllib.parse.urlsplit(""), None
    if configured_url.scheme == "https" and configured_url.hostname and re.fullmatch(r"[A-Za-z0-9.-]+", configured_url.hostname):
        host = configured_url.hostname
        if configured_port:
            host += ":" + str(configured_port)
        connect_src += " https://" + host
    challenge_origin = " https://challenges.cloudflare.com"
    policy = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
              "script-src 'self'" + challenge_origin + "; connect-src " + connect_src + challenge_origin +
              "; frame-src" + challenge_origin + "; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
    handler.send_header("Content-Security-Policy", policy)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)
