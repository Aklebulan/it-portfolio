#!/usr/bin/env python3
"""Mocked browser E2E coverage for the hosted Steady Tasks edition."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
SESSION_KEY = "steady-tasks-hosted-auth-v1"


async def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = dict(os.environ, PORT=str(port), SUPABASE_URL="https://mock.supabase.co", SUPABASE_PUBLISHABLE_KEY="mock-public-key")
    server = subprocess.Popen([sys.executable, str(ROOT / "app.py")], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    base = f"http://127.0.0.1:{port}"
    for _ in range(80):
        try:
            import urllib.request
            urllib.request.urlopen(base + "/api/config", timeout=0.2).close()
            break
        except Exception:
            if server.poll() is not None:
                raise RuntimeError("app server exited before startup: " + server.stderr.read().decode())
            await asyncio.sleep(0.1)
    else:
        server.terminate()
        raise RuntimeError("app server did not start")

    users = {}
    tasks = {}
    old_tasklist_started = asyncio.Event()
    refresh_started = asyncio.Event()
    errors = []
    stale_get_delay = {"enabled": False}
    delayed_refresh = {"enabled": False}

    async def route_all(route):
        request = route.request
        url = request.url
        path = urlparse(url).path
        try:
            if path.startswith("/auth/v1/"):
                if path.endswith("/token"):
                    payload = json.loads(request.post_data or "{}")
                    grant = urlparse(url).query
                    if "grant_type=password" in grant:
                        email = payload["email"].lower()
                        token = "token:" + email
                        users[token] = email
                        await route.fulfill(json={"access_token": token, "refresh_token": "refresh:" + email, "expires_in": 3600, "expires_at": int(time.time()) + 3600, "token_type": "bearer", "user": {"id": "user-" + email, "email": email}})
                        return
                    if "grant_type=refresh_token" in grant:
                        refresh_started.set()
                        if delayed_refresh["enabled"]:
                            await asyncio.sleep(0.7)
                        email = payload["refresh_token"].removeprefix("refresh:")
                        token = "renewed:" + email
                        users[token] = email
                        await route.fulfill(json={"access_token": token, "refresh_token": "refresh:" + email, "expires_in": 3600, "expires_at": int(time.time()) + 3600, "token_type": "bearer", "user": {"id": "user-" + email, "email": email}})
                        return
                    await route.fulfill(status=400, json={"error": "unexpected auth grant"})
                    return
                if path.endswith("/user"):
                    token = request.headers.get("authorization", "").removeprefix("Bearer ")
                    if token in users:
                        email = users[token]
                        await route.fulfill(json={"id": "user-" + email, "email": email})
                    else:
                        await route.fulfill(status=401, json={"message": "invalid token"})
                    return
                if path.endswith("/logout"):
                    await route.fulfill(status=204, body="")
                    return
            if path == "/api/tasks":
                token = request.headers.get("authorization", "").removeprefix("Bearer ")
                if stale_get_delay["enabled"] and token == "token:trent-a@example.test":
                    old_tasklist_started.set()
                    await asyncio.sleep(0.7)
                    await route.fulfill(status=401, json={"error": "old session expired"})
                    return
                email = users.get(token)
                if not email:
                    await route.fulfill(status=401, json={"error": "unauthorized"})
                    return
                tasks.setdefault(email, [])
                if request.method == "GET":
                    await route.fulfill(json={"tasks": tasks[email]})
                    return
                if request.method == "POST":
                    body = json.loads(request.post_data or "{}")
                    item = {"id": f"task-{len(tasks[email]) + 1}", "title": body["title"], "created_at": datetime.now(timezone.utc).isoformat(), "deadline": body["deadline"], "completed_at": None}
                    tasks[email].append(item)
                    await route.fulfill(status=201, json={"task": item})
                    return
            if path.startswith("/api/tasks/"):
                token = request.headers.get("authorization", "").removeprefix("Bearer ")
                email = users.get(token)
                if not email:
                    await route.fulfill(status=401, json={"error": "unauthorized"})
                    return
                task_id = path.rsplit("/", 1)[-1]
                item = next((x for x in tasks.setdefault(email, []) if x["id"] == task_id), None)
                if not item:
                    await route.fulfill(status=404, json={"error": "not found"})
                    return
                body = json.loads(request.post_data or "{}")
                if request.method == "PATCH":
                    if "completed" in body:
                        item["completed_at"] = datetime.now(timezone.utc).isoformat() if body["completed"] else None
                    item.update({k: v for k, v in body.items() if k not in ("completed",)})
                    await route.fulfill(json={"task": item})
                    return
                if request.method == "DELETE":
                    tasks[email].remove(item)
                    await route.fulfill(status=204, body="")
                    return
            await route.continue_()
        except Exception as exc:
            errors.append(f"route {request.method} {url}: {exc}")
            raise

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, executable_path="/usr/bin/chromium", args=["--no-sandbox"])
        context = await browser.new_context()
        await context.route("**/*", route_all)
        page = await context.new_page()
        page.on("pageerror", lambda err: errors.append("pageerror: " + str(err)))
        await page.goto(base, wait_until="domcontentloaded")
        await page.get_by_role("heading", name="Welcome back").wait_for()
        assert await page.locator("#app-content").is_hidden()

        async def sign_in(email):
            await page.locator("#auth-email").fill(email)
            await page.locator("#auth-password").fill("mock-password-123")
            await page.locator("#auth-submit").click()
            await page.locator("#app-content").wait_for(state="visible")
            await page.locator("#account-label").get_by_text(email).wait_for()
            await page.wait_for_function("document.querySelectorAll('#task-list article').length >= 0")
            await page.wait_for_timeout(80)

        await sign_in("trent-a@example.test")
        await page.locator("#title").fill("Playwright E2E task")
        due = await page.evaluate("() => { const d = new Date(Date.now() + 3600000); const p = n => String(n).padStart(2,'0'); return `${d.getFullYear()}-${p(d.getMonth()+1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`; }")
        await page.locator("#deadline").fill(due)
        await page.get_by_role("button", name="Add task").click()
        await page.get_by_text("Playwright E2E task", exact=True).wait_for()

        await page.get_by_role("button", name="Settings").click()
        assert await page.locator("#settings-panel").is_visible(), "settings gear did not open panel"
        theme = await page.locator("html").get_attribute("data-theme")
        await page.locator("#theme-toggle").click()
        expected = "light" if theme == "dark" else "dark"
        assert await page.locator("html").get_attribute("data-theme") == expected
        assert await page.locator("#theme-toggle").get_attribute("aria-pressed") == str(expected == "dark").lower()
        await page.locator("#settings-close").click()
        assert await page.locator("#settings-panel").is_hidden()

        checkbox = page.get_by_role("checkbox", name="Mark Playwright E2E task done")
        await checkbox.check()
        await page.get_by_text("Playwright E2E task", exact=True).wait_for()
        await page.get_by_role("checkbox", name="Mark Playwright E2E task not done").wait_for()
        assert await page.locator("#done-count").inner_text() == "1"

        # A delayed old-account 401 must neither sign out the new user nor paint old data.
        stale_get_delay["enabled"] = True
        await page.evaluate("() => { window.refresh(); return true; }")
        await asyncio.wait_for(old_tasklist_started.wait(), 3)
        await page.locator("#sign-out").click()
        await page.locator("#auth-gate").wait_for(state="visible")
        await sign_in("trent-b@example.test")
        assert await page.locator("#account-label").inner_text() == "trent-b@example.test"
        assert await page.locator("#task-list article").count() == 0
        await page.wait_for_timeout(850)
        assert await page.locator("#app-content").is_visible(), "stale account 401 incorrectly signed out new user"
        assert await page.locator("#account-label").inner_text() == "trent-b@example.test"

        # Exercise a real refresh in flight, then sign out before Supabase responds.
        delayed_refresh["enabled"] = True
        await page.evaluate("""() => {
          const k = 'steady-tasks-hosted-auth-v1';
          const saved = JSON.parse(localStorage.getItem(k)); saved.expires_at = 0;
          localStorage.setItem(k, JSON.stringify(saved));
        }""")
        await page.reload(wait_until="domcontentloaded")
        await asyncio.wait_for(refresh_started.wait(), 3)
        # Boot intentionally hides account controls; reveal only the sign-out control
        # to simulate a sign-out racing a pending refresh without changing auth state.
        await page.evaluate("() => { const b = document.querySelector('#sign-out'); b.hidden = false; b.click(); }")
        await page.locator("#auth-gate").wait_for(state="visible")
        assert await page.evaluate("localStorage.getItem('steady-tasks-hosted-auth-v1')") is None
        await page.wait_for_timeout(900)
        assert await page.evaluate("localStorage.getItem('steady-tasks-hosted-auth-v1')") is None, "late refresh resurrected the signed-out session"
        assert await page.locator("#auth-gate").is_visible()
        assert await page.locator("#app-content").is_hidden()
        assert not errors, "browser/route errors: " + " | ".join(errors)
        print("PASS: sign-in, task create, settings open, theme toggle, completion, logout/account switch, stale 401 isolation, refresh-vs-sign-out race")
        print("PASS: no uncaught browser or mocked-route errors")
        await browser.close()

    server.terminate()
    server.wait(timeout=5)


if __name__ == "__main__":
    asyncio.run(main())
