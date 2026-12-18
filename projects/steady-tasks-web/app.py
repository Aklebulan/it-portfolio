#!/usr/bin/env python3
"""Steady Tasks hosted edition: same-origin API backed by Supabase Auth and RLS."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from app_static import serve_static
from world_data import get_world_data

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
MAX_BODY = 10_000
TIMEOUT = 8
ID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-8][0-9a-fA-F]{3}-[89aAbB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$")
TASK_FIELDS = "id,title,created_at,deadline,completed_at"
USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{2,19}$")
LOGIN_WINDOW_SECONDS = 900
LOGIN_USERNAME_MAX_ATTEMPTS = 10
LOGIN_SOURCE_MAX_ATTEMPTS = 600
UNKNOWN_USERNAME_USER_ID = "00000000-0000-4000-8000-000000000000"
USERNAME_FAILURE_MIN_SECONDS = 0.20
MAX_CONCURRENT_REQUESTS = 32
REQUEST_READ_TIMEOUT_SECONDS = 10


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


class RejectUpstreamRedirects(urllib.request.HTTPRedirectHandler):
    """Never forward authentication headers or request bodies to a redirect target."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def upstream(method: str, url: str, headers: dict, payload=None):
    body = None if payload is None else json.dumps(payload, separators=(",", ":")).encode()
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.build_opener(RejectUpstreamRedirects()).open(req, timeout=TIMEOUT) as response:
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
        try:
            if 300 <= exc.code < 400:
                raise ApiError(503, "The storage service returned an unexpected redirect.") from None
            raw = exc.read(4096)
            try:
                detail = json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError):
                detail = {}
            return exc.code, detail
        finally:
            exc.close()
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ApiError(503, "The storage service is temporarily unavailable.")


def openapi_declares_argument(document, operation, argument_name):
    """Recognize the RPC input in OpenAPI 2 or 3 request-body layouts."""
    def has_property(schema):
        if not isinstance(schema, dict):
            return False
        properties = schema.get("properties")
        if isinstance(properties, dict) and argument_name in properties:
            return True
        ref = schema.get("$ref")
        if isinstance(ref, str):
            pieces = ref.strip("#/").split("/")
            if len(pieces) >= 2 and pieces[0] in ("definitions", "schemas"):
                components = document.get("components", {}) if isinstance(document, dict) else {}
                container = document.get("definitions", {}) if pieces[0] == "definitions" else (components.get("schemas", {}) if isinstance(components, dict) else {})
                target = container.get(pieces[1]) if isinstance(container, dict) else None
                return isinstance(target, dict) and isinstance(target.get("properties"), dict) and argument_name in target["properties"]
        return False

    parameters = operation.get("parameters", []) if isinstance(operation, dict) else []
    for parameter in parameters if isinstance(parameters, list) else []:
        if not isinstance(parameter, dict):
            continue
        if parameter.get("name") == argument_name or has_property(parameter.get("schema")):
            return True
    request_body = operation.get("requestBody") if isinstance(operation, dict) else None
    content = request_body.get("content") if isinstance(request_body, dict) else None
    if isinstance(content, dict):
        return any(has_property(media.get("schema")) for media in content.values() if isinstance(media, dict))
    return False


def bearer_user_record(token: str):
    base, key = config()
    status, data = upstream("GET", base + "/auth/v1/user", {
        "apikey": key, "Authorization": "Bearer " + token, "Accept": "application/json"
    })
    if status in (401, 403):
        raise ApiError(401, "Your session has expired. Sign in again.")
    if status < 200 or status >= 300 or not isinstance(data, dict) or not isinstance(data.get("id"), str):
        raise ApiError(503, "Could not verify your session. Please try again.")
    return base, key, data


def bearer_user(token: str):
    base, key, data = bearer_user_record(token)
    return base, key, data["id"]


def private_service_key():
    """Load a server-only Supabase secret; never include it in browser config."""
    secret = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ.get("SUPABASE_SECRET_KEY") or "").strip()
    if not secret or secret.startswith(("sb_publishable_", "sbp_")) or len(secret) > 4096:
        raise ApiError(503, "Username sign-in is not configured yet.")
    try:
        import base64
        segment = secret.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
        if not isinstance(claims, dict) or claims.get("role") != "service_role":
            raise ApiError(503, "Username sign-in is not configured yet.")
    except ApiError:
        raise
    except (IndexError, ValueError, AttributeError, json.JSONDecodeError, UnicodeDecodeError):
        # New sb_secret_* keys are opaque but server-only; legacy JWTs must
        # carry the service_role claim so an unrelated key cannot be accepted.
        if not secret.startswith("sb_secret_"):
            raise ApiError(503, "Username sign-in is not configured yet.")
    return secret


def clean_username(value):
    if not isinstance(value, str) or not USERNAME_RE.fullmatch(value):
        raise ApiError(400, "Choose a username using 3–20 letters, numbers, or underscores; it must start with a letter.")
    return value


def login_ip_trust_config():
    """Validate explicit source-IP trust settings; there is no implicit mode."""
    mode = os.environ.get("LOGIN_CLIENT_IP_MODE", "").strip().lower()
    if mode == "socket":
        return mode, None, []
    if mode == "render_cf_connecting_ip":
        # The header alone is not proof that a request came through Render's
        # public Cloudflare edge: private-network requests can bypass that edge
        # and supply the header themselves. Require an operator-verified peer
        # allowlist just as for any other reverse proxy.
        header = "CF-Connecting-IP"
    elif mode == "proxy_header":
        header = os.environ.get("LOGIN_TRUSTED_CLIENT_IP_HEADER", "").strip()
        if not header or not re.fullmatch(r"[A-Za-z0-9-]{1,64}", header):
            raise ApiError(503, "Username sign-in is not configured yet.")
    else:
        raise ApiError(503, "Username sign-in is not configured yet.")
    cidr_text = os.environ.get("LOGIN_TRUSTED_PROXY_CIDRS", "").strip()
    if not cidr_text:
        raise ApiError(503, "Username sign-in is not configured yet.")
    try:
        trusted_networks = [ipaddress.ip_network(item.strip(), strict=False)
                            for item in cidr_text.split(",") if item.strip()]
    except ValueError:
        raise ApiError(503, "Username sign-in is not configured yet.") from None
    if not trusted_networks:
        raise ApiError(503, "Username sign-in is not configured yet.")
    # A list of narrower networks can still cover an entire address family.
    for version in (4, 6):
        family = [network for network in trusted_networks if network.version == version]
        if any(network.prefixlen == 0 for network in ipaddress.collapse_addresses(family)):
            raise ApiError(503, "Username sign-in is not configured yet.")
    return mode, header, trusted_networks


def canonical_login_ip(address):
    """Use one identity for IPv4 and its IPv4-mapped IPv6 spelling."""
    parsed = ipaddress.ip_address(address)
    return parsed.ipv4_mapped if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped else parsed


def trusted_login_client_ip(handler):
    """Resolve source only from the TCP peer or a verified trusted proxy.

    `socket` is correct only when the app is directly exposed. Proxy modes trust
    a selected header only from configured proxy CIDRs; that proxy must overwrite
    the header with one canonical IP, not append values. Caller-provided
    X-Forwarded-For or other headers are never a fallback.
    """
    mode, header, trusted_networks = login_ip_trust_config()
    if not handler.client_address:
        raise ApiError(503, "Username sign-in is temporarily unavailable.")
    if mode == "socket":
        address = handler.client_address[0]
    else:
        try:
            peer = canonical_login_ip(handler.client_address[0])
        except ValueError:
            raise ApiError(503, "Username sign-in is temporarily unavailable.") from None
        if not any(peer in network for network in trusted_networks):
            raise ApiError(503, "Username sign-in is temporarily unavailable.")
        # HTTPMessage.get() returns only the first value, so reject repeated
        # fields explicitly rather than trusting one of several possible values.
        values = handler.headers.get_all(header, [])
        if len(values) != 1:
            raise ApiError(503, "Username sign-in is temporarily unavailable.")
        address = values[0]
        # Dedicated proxy headers must be a single literal address. Reject lists,
        # ports, whitespace, hostnames, and ambiguous forwarding chains.
        if not address or address != address.strip() or "," in address:
            raise ApiError(503, "Username sign-in is temporarily unavailable.")
    try:
        return str(canonical_login_ip(address))
    except ValueError:
        raise ApiError(503, "Username sign-in is temporarily unavailable.") from None


def username_challenge_config():
    """Require complete Turnstile settings before username auth is enabled."""
    site_key = os.environ.get("TURNSTILE_SITE_KEY", "").strip()
    secret = os.environ.get("TURNSTILE_SECRET_KEY", "").strip()
    hostname = os.environ.get("USERNAME_CHALLENGE_HOSTNAME", "").strip().lower()
    if (not site_key or len(site_key) > 256 or not secret or len(secret) > 2048
            or not hostname or len(hostname) > 253
            or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", hostname)
            or ".." in hostname):
        raise ApiError(503, "Username sign-in is not configured yet.")
    return site_key, secret, hostname


def verify_username_challenge(token, client_ip):
    """Verify a single-use Cloudflare Turnstile assertion server-side."""
    _site_key, secret, expected_hostname = username_challenge_config()
    if not isinstance(token, str) or not token or len(token) > 2048:
        raise ApiError(401, "Complete the security check and try again.")
    payload = urllib.parse.urlencode({
        "secret": secret,
        "response": token,
        "remoteip": client_ip,
    }).encode("ascii")
    request = urllib.request.Request(
        "https://challenges.cloudflare.com/turnstile/v0/siteverify",
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            raw = response.read(65537)
            if len(raw) > 65536 or response.status != 200:
                raise ApiError(503, "Username sign-in is temporarily unavailable.")
            result = json.loads(raw)
    except ApiError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, UnicodeDecodeError):
        raise ApiError(503, "Username sign-in is temporarily unavailable.") from None
    if (not isinstance(result, dict) or result.get("success") is not True
            or result.get("hostname") != expected_hostname
            or result.get("action") != "username_login"):
        raise ApiError(401, "Complete the security check and try again.")
    return True


def distributed_login_rate_limited(username, client_ip):
    """Atomically limit per (username, trusted source IP) and per source IP.

    There is deliberately no shared all-customer bucket: exhausting a source
    cannot lock out unrelated visitors. IP and username fragments are HMACed so
    Redis keys do not expose user-submitted identifiers or network addresses.
    """
    endpoint = os.environ.get("UPSTASH_REDIS_REST_URL", "").strip().rstrip("/")
    token = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "").strip()
    try:
        parsed = urllib.parse.urlsplit(endpoint)
        parsed.port
    except ValueError:
        parsed = None
    if (not token or len(token) > 4096 or parsed is None or parsed.scheme != "https"
            or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ApiError(503, "Username sign-in is not configured yet.")
    try:
        client_ip = str(canonical_login_ip(client_ip))
    except ValueError:
        raise ApiError(503, "Username sign-in is temporarily unavailable.") from None
    source_digest = hmac.new(token.encode(), ("source-ip:" + client_ip).encode(), hashlib.sha256).hexdigest()
    name_digest = hmac.new(token.encode(), ("username:" + username.lower()).encode(), hashlib.sha256).hexdigest()
    pair_digest = hmac.new(token.encode(), (source_digest + ":" + name_digest).encode(), hashlib.sha256).hexdigest()
    # One Lua execution keeps both counters atomic. Repair missing TTLs so a
    # persistent key cannot permanently block a source or username/source pair.
    script = (
        "local pair_count=redis.call('INCR',KEYS[1]); "
        "if pair_count==1 or redis.call('TTL',KEYS[1])<0 then redis.call('EXPIRE',KEYS[1],ARGV[1]) end; "
        "local source_count=redis.call('INCR',KEYS[2]); "
        "if source_count==1 or redis.call('TTL',KEYS[2])<0 then redis.call('EXPIRE',KEYS[2],ARGV[1]) end; "
        "return {pair_count,source_count}"
    )
    status, result = upstream("POST", endpoint, {
        "Authorization": "Bearer " + token, "Content-Type": "application/json", "Accept": "application/json"
    }, ["EVAL", script, "2", "steady:username-login:pair:" + pair_digest,
        "steady:username-login:source:" + source_digest, str(LOGIN_WINDOW_SECONDS)])
    counts = result.get("result") if isinstance(result, dict) else None
    if (status != 200 or not isinstance(counts, list) or len(counts) != 2
            or any(type(count) is not int or count < 1 for count in counts)):
        raise ApiError(503, "Username sign-in is temporarily unavailable.")
    pair_count, source_count = counts
    return pair_count > LOGIN_USERNAME_MAX_ATTEMPTS or source_count > LOGIN_SOURCE_MAX_ATTEMPTS


def username_feature_config():
    """Verify username prerequisites and the deployed schema before enabling it.

    This is deliberately independent of the email-auth/task paths. A failed or
    incomplete probe disables only username features; callers must not treat it
    as evidence that an authenticated account or its tasks are invalid.
    """
    base, public_key = config()
    service_key = private_service_key()
    # Do not advertise setup/readiness if login cannot apply its abuse controls.
    login_ip_trust_config()
    username_challenge_config()
    redis_url = os.environ.get("UPSTASH_REDIS_REST_URL", "").strip().rstrip("/")
    redis_token = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "").strip()
    try:
        parsed = urllib.parse.urlsplit(redis_url)
        parsed.port
    except ValueError:
        parsed = None
    if (not redis_token or len(redis_token) > 4096 or parsed is None
            or parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise ApiError(503, "Username sign-in is not configured yet.")

    redis_headers = {"Authorization": "Bearer " + redis_token,
                     "Content-Type": "application/json", "Accept": "application/json"}
    status, pong = upstream("POST", redis_url, redis_headers, ["PING"])
    if status != 200 or not isinstance(pong, dict) or pong.get("result") != "PONG":
        raise ApiError(503, "Username sign-in is temporarily unavailable.")

    admin_headers = {"apikey": service_key, "Authorization": "Bearer " + service_key,
                     "Accept": "application/openapi+json"}
    # A zero-row select verifies the server credential can use the migrated
    # table without reading or exposing any account mapping.
    status, rows = upstream("GET", base + "/rest/v1/account_usernames?select=user_id&limit=0",
                            admin_headers)
    if status != 200 or rows != []:
        raise ApiError(503, "Username sign-in is not available yet.")
    # PostgREST's schema document is the read-only way to confirm the write RPC
    # is in its deployed schema cache. Never call the RPC with a claimable value.
    status, schema = upstream("GET", base + "/rest/v1/", admin_headers)
    paths = schema.get("paths") if isinstance(schema, dict) else None
    table_path = paths.get("/account_usernames") if isinstance(paths, dict) else None
    rpc_path = paths.get("/rpc/claim_account_username") if isinstance(paths, dict) else None
    rpc_post = rpc_path.get("post") if isinstance(rpc_path, dict) else None
    if (status != 200 or not isinstance(table_path, dict) or not isinstance(table_path.get("get"), dict)
            or not openapi_declares_argument(schema, rpc_post, "requested_username")):
        raise ApiError(503, "Username sign-in is not available yet.")
    return base, public_key, service_key


def username_feature_ready(token):
    """Return a non-disclosing readiness bit for a verified signed-in user."""
    _base, _key, user = bearer_user_record(token)
    if not (user.get("email_confirmed_at") or user.get("confirmed_at")):
        return {"ready": False}
    try:
        username_feature_config()
    except ApiError:
        return {"ready": False}
    return {"ready": True}


def username_status(token):
    base, key, user = bearer_user_record(token)
    if not (user.get("email_confirmed_at") or user.get("confirmed_at")):
        raise ApiError(403, "Confirm your email before setting a username.")
    username_feature_config()
    path = "account_usernames?select=username&user_id=eq." + urllib.parse.quote(user["id"], safe="")
    status, rows = upstream("GET", base + "/rest/v1/" + path, {
        "apikey": key, "Authorization": "Bearer " + token, "Accept": "application/json"
    })
    if status in (401, 403):
        raise ApiError(401, "Your session is no longer valid. Sign in again.")
    if status < 200 or status >= 300 or not isinstance(rows, list) or len(rows) > 1:
        raise ApiError(503, "Could not check your username right now. Please try again.")
    if rows and not isinstance(rows[0].get("username"), str):
        raise ApiError(503, "Username data is unavailable. Please try again.")
    return {"username": rows[0]["username"] if rows else None}


def claim_username(token, requested):
    clean_username(requested)
    base, key, user = bearer_user_record(token)
    if not (user.get("email_confirmed_at") or user.get("confirmed_at")):
        raise ApiError(403, "Confirm your email before setting a username.")
    username_feature_config()
    status, result = upstream("POST", base + "/rest/v1/rpc/claim_account_username", {
        "apikey": key, "Authorization": "Bearer " + token, "Accept": "application/json",
        "Content-Type": "application/json", "Prefer": "return=representation"
    }, {"requested_username": requested})
    if status in (401, 403):
        raise ApiError(401, "Your session is no longer valid. Sign in again.")
    if status in (400, 409):
        raise ApiError(409, "That username is unavailable. Choose another one.")
    if status < 200 or status >= 300 or not isinstance(result, str) or result != requested:
        # A successful HTTP status alone does not prove that the RPC returned
        # the expected claim. The row may have been created despite a malformed
        # response, so the client should refresh its username status before retry.
        raise ApiError(503, "Could not confirm your username. Refresh and check before trying again.")
    return {"username": result}


def username_login(handler, obj):
    username = clean_username(obj.get("username"))
    password = obj.get("password")
    if not isinstance(password, str) or not password or len(password) > 256:
        raise ApiError(400, "Enter a valid username and password.")
    # Resolve a trusted network source before Redis or any account lookup. If
    # deployment has not established proxy trust, fail closed rather than using
    # the shared proxy peer or an untrusted forwarded header.
    client_ip = trusted_login_client_ip(handler)
    if distributed_login_rate_limited(username, client_ip):
        raise ApiError(429, "Too many sign-in attempts. Wait before trying again.")
    verify_username_challenge(obj.get("challenge_token"), client_ip)
    # Fail closed for this feature if any secret, limiter, table, or RPC
    # prerequisite is absent. The email-auth/task paths do not use this gate.
    base, public_key, service_key = username_feature_config()
    failure_started = time.monotonic()
    admin_headers = {"apikey": service_key, "Authorization": "Bearer " + service_key, "Accept": "application/json"}
    lookup = "account_usernames?select=user_id&username_key=eq." + urllib.parse.quote(username.lower(), safe="")
    status, rows = upstream("GET", base + "/rest/v1/" + lookup, admin_headers)
    if status != 200 or not isinstance(rows, list) or len(rows) > 1:
        raise ApiError(503, "Username sign-in is temporarily unavailable.")
    user_id = rows[0].get("user_id") if rows else None
    if rows and (not isinstance(user_id, str) or not ID_RE.fullmatch(user_id)):
        raise ApiError(503, "Username sign-in is temporarily unavailable.")
    known_username = bool(rows)
    # An absent name still performs an Admin API lookup. This narrows the
    # deterministic work/timing gap, but does not claim network constant-time.
    lookup_id = user_id if known_username else UNKNOWN_USERNAME_USER_ID
    status, user = upstream("GET", base + "/auth/v1/admin/users/" + lookup_id, admin_headers)
    if not known_username and status == 404:
        user = {}
    elif status != 200 or not isinstance(user, dict):
        raise ApiError(503, "Username sign-in is temporarily unavailable.")
    if isinstance(user.get("user"), dict):
        user = user["user"]
    email = None
    if known_username and (user.get("email_confirmed_at") or user.get("confirmed_at")):
        email = user.get("email") if isinstance(user.get("email"), str) else None
    # Only a resolved, confirmed account may receive the submitted password.
    # Unknown and unverified names get fresh dummy credentials; never let a
    # pre-existing/colliding synthetic Auth account authenticate the request.
    verified_identity = bool(email)
    auth_email = email if verified_identity else "unknown-" + secrets.token_hex(16) + "@invalid.invalid"
    auth_password = password if verified_identity else secrets.token_urlsafe(32)
    status, result = upstream("POST", base + "/auth/v1/token?grant_type=password", {
        "apikey": public_key, "Content-Type": "application/json", "Accept": "application/json"
    }, {"email": auth_email, "password": auth_password})
    if (not verified_identity or status < 200 or status >= 300 or not isinstance(result, dict)
            or not result.get("access_token") or not result.get("refresh_token")):
        # A short floor reduces small deterministic timing differences. Network
        # variance can still leak timing, so distributed limits remain required.
        remaining = USERNAME_FAILURE_MIN_SECONDS - (time.monotonic() - failure_started)
        if remaining > 0:
            time.sleep(remaining)
        raise ApiError(401, "That username and password were not accepted.")
    # The resolved address is never returned as a JSON field; the access token
    # remains a standard Supabase user JWT required by the current RLS client.
    result = dict(result)
    if isinstance(result.get("user"), dict):
        result["user"] = {k: v for k, v in result["user"].items() if k != "email"}
    result.pop("email", None)
    return result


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
                vapid_public_key = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
                if not re.fullmatch(r"[A-Za-z0-9_-]{80,100}", vapid_public_key):
                    vapid_public_key = ""
                try:
                    challenge_site_key, _secret, _hostname = username_challenge_config()
                except ApiError:
                    challenge_site_key = ""
                return self.json_response(200, {"supabaseUrl": base, "publishableKey": key,
                                                "vapidPublicKey": vapid_public_key,
                                                "usernameChallengeSiteKey": challenge_site_key})
            except ApiError as exc:
                return self.json_response(exc.status, {"error": exc.message})
        if path == "/api/auth/username-readiness":
            return self.run_api(lambda: username_feature_ready(self.access_token()))
        if path == "/api/auth/username":
            return self.run_api(lambda: username_status(self.access_token()))
        if path == "/api/tasks":
            return self.run_api(lambda: self.list_tasks())
        if path == "/api/world/rates":
            try:
                return self.json_response(200, get_world_data(path.rsplit('/', 1)[-1]))
            except Exception:
                return self.json_response(503, {"error": "Information temporarily unavailable. Please try again later."})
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
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/auth/username-login":
            return self.run_api(lambda: username_login(self, self.read_json()))
        if path == "/api/auth/username":
            return self.run_api(lambda: claim_username(self.access_token(), self.read_json().get("username")))
        if path != "/api/tasks":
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
    """Threaded HTTP server with finite request concurrency and socket reads."""
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, server_address, RequestHandlerClass, bind_and_activate=True,
                 *, max_concurrent_requests=MAX_CONCURRENT_REQUESTS,
                 read_timeout=REQUEST_READ_TIMEOUT_SECONDS):
        if type(max_concurrent_requests) is not int or max_concurrent_requests < 1:
            raise ValueError("max_concurrent_requests must be a positive integer")
        if not isinstance(read_timeout, (int, float)) or read_timeout <= 0:
            raise ValueError("read_timeout must be positive")
        self._request_slots = threading.BoundedSemaphore(max_concurrent_requests)
        self.read_timeout = float(read_timeout)
        super().__init__(server_address, RequestHandlerClass, bind_and_activate=bind_and_activate)

    def get_request(self):
        request, client_address = super().get_request()
        try:
            # A stalled request line, headers, or body cannot occupy a worker forever.
            request.settimeout(self.read_timeout)
        except OSError:
            self.shutdown_request(request)
            raise
        return request, client_address

    def process_request(self, request, client_address):
        if not self._request_slots.acquire(blocking=False):
            # Fail fast rather than creating an unbounded queue of worker threads.
            try:
                request.settimeout(1.0)
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Connection: close\r\nContent-Length: 0\r\n"
                    b"Retry-After: 1\r\n\r\n"
                )
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._request_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_slots.release()

    def handle_error(self, request, client_address):
        # Client disconnects/timeouts are expected under the enforced read limit.
        error = sys.exc_info()[1]
        if isinstance(error, OSError):
            return
        # Keep traceback/request details (including headers) out of hosted logs.
        print("Steady Tasks: request handler failed", file=sys.stderr, flush=True)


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
