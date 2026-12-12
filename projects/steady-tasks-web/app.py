#!/usr/bin/env python3
"""Steady Tasks hosted edition: same-origin API backed by Supabase Auth and RLS."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from app_static import serve_static

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
MAX_BODY = 10_000
TIMEOUT = 8
ID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-8][0-9a-fA-F]{3}-[89aAbB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$")
TASK_FIELDS = "id,title,created_at,deadline,completed_at"


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        self.status, self.message = status, message


def config():
    """Load only public Supabase config; credentials are never embedded in source."""
    base = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = (os.environ.get("SUPABASE_PUBLISHABLE_KEY") or os.environ.get("SUPABASE_ANON_KEY") or "").strip()
    try:
        parsed = urllib.parse.urlsplit(base)
        parsed.port
    except ValueError:
        raise ApiError(503, "The hosted app is not configured yet.")
    if parsed.scheme != "https" or not parsed.hostname or parsed.path not in ("", "/") or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ApiError(503, "The hosted app is not configured yet.")
    if not key or len(key) > 2048 or key.startswith("sb_secret_"):
        raise ApiError(503, "The hosted app is not configured yet.")
    # Prevent accidentally exposing a legacy JWT service-role key via /api/config.
    try:
        import base64
        segment = key.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
        if isinstance(claims, dict) and claims.get("role") == "service_role":
            raise ApiError(503, "The hosted app requires a public Supabase key, not a secret key.")
    except (IndexError, ValueError, json.JSONDecodeError, UnicodeDecodeError):
        pass
    return base, key


def upstream(method: str, url: str, headers: dict, payload=None):
    body = None if payload is None else json.dumps(payload, separators=(",", ":")).encode()
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
            raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                raise ApiError(503, "The storage service returned an oversized response.")
            if response.status == 204 or not raw:
                return response.status, None
            try:
                return response.status, json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise ApiError(503, "The storage service returned an invalid response.")
    except urllib.error.HTTPError as exc:
        raw = exc.read(4096)
        try:
            detail = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            detail = {}
        return exc.code, detail
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ApiError(503, "The storage service is temporarily unavailable.")


def bearer_user(token: str):
    base, key = config()
    status, data = upstream("GET", base + "/auth/v1/user", {
        "apikey": key, "Authorization": "Bearer " + token, "Accept": "application/json"
    })
    if status in (401, 403):
        raise ApiError(401, "Your session has expired. Sign in again.")
    if status < 200 or status >= 300 or not isinstance(data, dict) or not isinstance(data.get("id"), str):
        raise ApiError(503, "Could not verify your session. Please try again.")
    return base, key, data["id"]


def database(method: str, base: str, key: str, token: str, path: str, payload=None, prefer=None):
    headers = {"apikey": key, "Authorization": "Bearer " + token, "Accept": "application/json"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if prefer:
        headers["Prefer"] = prefer
    status, data = upstream(method, base + "/rest/v1/" + path, headers, payload)
    if status in (401, 403):
        raise ApiError(401, "Your session is no longer valid. Sign in again.")
    if status < 200 or status >= 300:
        # Do not forward Postgres errors or internal details to clients.
        raise ApiError(503, "Could not save your task right now. Please try again.")
    return data


def clean_title(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 120:
        raise ApiError(400, "Task name must be 1–120 characters.")
    return value.strip()


def clean_deadline(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ApiError(400, "Deadline must be a valid date and time with timezone.")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None or dt.utcoffset() is None:
            raise ValueError
        dt = dt.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ApiError(400, "Deadline must be a valid date and time with timezone.")
    if dt <= datetime.now(timezone.utc):
        raise ApiError(400, "Choose a deadline in the future.")
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


class Handler(BaseHTTPRequestHandler):
    server_version = "SteadyTasks"
    sys_version = ""

    def log_message(self, fmt, *args):
        # BaseHTTPRequestHandler logs the raw request target, including query
        # strings. Avoid leaking user-supplied secrets from accidental URLs.
        return

    def json_response(self, status, payload):
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_json(self):
        origin = self.headers.get("Origin")
        if origin:
            try:
                parsed = urllib.parse.urlsplit(origin)
            except ValueError:
                raise ApiError(403, "Request origin not allowed.")
            if parsed.scheme not in ("https", "http") or parsed.netloc != self.headers.get("Host") or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
                raise ApiError(403, "Request origin not allowed.")
        if self.headers.get_content_type() != "application/json":
            raise ApiError(400, "Expected JSON request.")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            raise ApiError(400, "Invalid request size.")
        try:
            obj = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ApiError(400, "Invalid request body.")
        if not isinstance(obj, dict):
            raise ApiError(400, "Expected a JSON object.")
        return obj

    def access_token(self):
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            raise ApiError(401, "Please sign in to continue.")
        token = header[7:].strip()
        if not token or len(token) > 8192 or any(c.isspace() for c in token):
            raise ApiError(401, "Please sign in to continue.")
        return token

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/config":
            try:
                base, key = config()
                return self.json_response(200, {"supabaseUrl": base, "publishableKey": key})
            except ApiError as exc:
                return self.json_response(exc.status, {"error": exc.message})
        if path == "/api/tasks":
            return self.run_api(lambda: self.list_tasks())
        return serve_static(self, path, STATIC)

    def run_api(self, operation, success_status=200):
        try:
            return self.json_response(success_status, operation())
        except ApiError as exc:
            return self.json_response(exc.status, {"error": exc.message})
        except Exception:
            return self.json_response(500, {"error": "Unexpected server error. Please try again."})

    def list_tasks(self):
        token = self.access_token()
        base, key, _user_id = bearer_user(token)
        query = "tasks?select=" + TASK_FIELDS + "&order=created_at.desc"
        rows = database("GET", base, key, token, query)
        if not isinstance(rows, list):
            raise ApiError(503, "The storage service returned invalid task data.")
        return {"tasks": rows}

    def route_id(self):
        path = urllib.parse.urlsplit(self.path).path
        prefix, sep, task_id = path.partition("/api/tasks/")
        return task_id if sep and prefix == "" and ID_RE.fullmatch(task_id) else None

    def do_POST(self):
        if urllib.parse.urlsplit(self.path).path != "/api/tasks":
            return self.json_response(404, {"error": "Not found."})
        return self.run_api(self.create_task, 201)

    def create_task(self):
        obj = self.read_json()
        token = self.access_token()
        base, key, user_id = bearer_user(token)
        title, deadline = clean_title(obj.get("title")), clean_deadline(obj.get("deadline"))
        row = database("POST", base, key, token, "tasks?select=" + TASK_FIELDS,
                       {"user_id": user_id, "title": title, "deadline": deadline}, "return=representation")
        if not isinstance(row, list) or len(row) != 1:
            raise ApiError(503, "The storage service did not confirm the saved task.")
        return {"task": row[0]}

    def do_PATCH(self):
        task_id = self.route_id()
        if not task_id:
            return self.json_response(404, {"error": "Not found."})
        return self.run_api(lambda: self.update_task(task_id))

    def update_task(self, task_id):
        obj = self.read_json()
        token = self.access_token()
        base, key, _user_id = bearer_user(token)
        if set(obj) == {"completed"} and isinstance(obj["completed"], bool):
            payload = {"completed_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if obj["completed"] else None}
        elif set(obj) == {"title", "deadline"}:
            payload = {"title": clean_title(obj["title"]), "deadline": clean_deadline(obj["deadline"])}
        else:
            raise ApiError(400, "Invalid task update.")
        path = "tasks?id=eq." + task_id + "&select=" + TASK_FIELDS
        row = database("PATCH", base, key, token, path, payload, "return=representation")
        if not isinstance(row, list) or not row:
            raise ApiError(404, "Task not found.")
        return {"task": row[0]}

    def do_DELETE(self):
        task_id = self.route_id()
        if not task_id:
            return self.json_response(404, {"error": "Not found."})
        return self.run_api(lambda: self.delete_task(task_id))

    def delete_task(self, task_id):
        token = self.access_token()
        base, key, _user_id = bearer_user(token)
        path = "tasks?id=eq." + task_id + "&select=id"
        rows = database("DELETE", base, key, token, path, None, "return=representation")
        if not isinstance(rows, list) or not rows:
            raise ApiError(404, "Task not found.")
        return {"deleted": True}

    def do_OPTIONS(self):
        return self.json_response(405, {"error": "Method not allowed."})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    port = int(os.environ.get("PORT", "10000"))
    server = Server(("0.0.0.0", port), Handler)
    print(f"Steady Tasks hosted server listening on 0.0.0.0:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
