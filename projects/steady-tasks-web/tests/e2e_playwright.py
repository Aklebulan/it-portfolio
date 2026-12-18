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
    usernames = {}
    tasks = {}
    signup_requests = []
    resend_requests = []
    resend_rate_limit = {"enabled": False}
    world_requests = {"news": 0, "rates": 0}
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
                if path.endswith("/signup"):
                    payload = json.loads(request.post_data or "{}")
                    signup_requests.append((payload, urlparse(url).query))
                    await route.fulfill(json={"id": "pending-user", "email": payload["email"]})
                    return
                if path.endswith("/resend"):
                    payload = json.loads(request.post_data or "{}")
                    resend_requests.append((payload, urlparse(url).query))
                    if resend_rate_limit["enabled"]:
                        await route.fulfill(status=429, json={"error_description": "token-leak-marker"})
                    else:
                        await route.fulfill(json={})
                    return
                if path.endswith("/token"):
                    payload = json.loads(request.post_data or "{}")
                    grant = urlparse(url).query
                    if "grant_type=password" in grant:
                        email = payload["email"].lower()
                        token = "token:" + email
                        users[token] = email
                        usernames.setdefault(email, email.split("@", 1)[0])
                        await route.fulfill(json={"access_token": token, "refresh_token": "refresh:" + email, "expires_in": 3600, "expires_at": int(time.time()) + 3600, "token_type": "bearer", "user": {"id": "user-" + email, "email": email}})
                        return
                    if "grant_type=refresh_token" in grant:
                        refresh_started.set()
                        if delayed_refresh["enabled"]:
                            await asyncio.sleep(0.7)
                        email = payload["refresh_token"].removeprefix("refresh:")
                        token = "renewed:" + email
                        users[token] = email
                        usernames.setdefault(email, email.split("@", 1)[0])
                        await route.fulfill(json={"access_token": token, "refresh_token": "refresh:" + email, "expires_in": 3600, "expires_at": int(time.time()) + 3600, "token_type": "bearer", "user": {"id": "user-" + email, "email": email}})
                        return
                    await route.fulfill(status=400, json={"error": "unexpected auth grant"})
                    return
                if path.endswith("/user"):
                    token = request.headers.get("authorization", "").removeprefix("Bearer ")
                    if token in users:
                        email = users[token]
                        await route.fulfill(json={"id": "user-" + email, "email": email, "email_confirmed_at": "2026-12-01T00:00:00Z"})
                    else:
                        await route.fulfill(status=401, json={"message": "invalid token"})
                    return
                if path.endswith("/logout"):
                    await route.fulfill(status=204, body="")
                    return
            if path == "/api/auth/username-readiness":
                await route.fulfill(json={"ready": True})
                return
            if path == "/api/auth/username":
                token = request.headers.get("authorization", "").removeprefix("Bearer ")
                email = users.get(token)
                if not email:
                    await route.fulfill(status=401, json={"error": "unauthorized"})
                    return
                if request.method == "GET":
                    await route.fulfill(json={"username": usernames.get(email)})
                else:
                    payload = json.loads(request.post_data or "{}")
                    usernames[email] = payload["username"]
                    await route.fulfill(json={"username": payload["username"]})
                return
            if path == "/api/world/rates":
                world_requests["rates"] += 1
                await route.fulfill(json={"base": "USD", "date": "2026-12-14", "rates": {"UGX": 3700, "EUR": 0.9, "GBP": 0.8, "KES": 130}, "source": "Canjean"})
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

        # Signup confirmation stays pending until the provider returns a session.
        await page.locator("#auth-mode").click()
        await page.locator("#auth-email").fill("new-user@example.test")
        await page.locator("#auth-password").fill("mock-password-123")
        await page.locator("#auth-submit").click()
        await page.get_by_text("Check your inbox and spam/junk folder", exact=False).wait_for()
        assert await page.locator("#auth-resend").is_visible()
        assert await page.locator("#auth-email").input_value() == "new-user@example.test"
        assert await page.locator("#auth-password").input_value() == ""
        assert await page.evaluate("localStorage.getItem('steady-tasks-hosted-auth-v1')") is None
        assert len(signup_requests) == 1
        assert signup_requests[0][0]["email"] == "new-user@example.test"
        assert signup_requests[0][0]["password"] == "mock-password-123"
        assert "redirect_to=http%3A%2F%2F127.0.0.1" in signup_requests[0][1]

        await page.locator("#auth-resend").click()
        await page.get_by_text("If this address has a pending confirmation", exact=False).wait_for()
        assert len(resend_requests) == 1
        resend_body, resend_query = resend_requests[0]
        assert resend_body == {"type": "signup", "email": "new-user@example.test"}
        assert "redirect_to=http%3A%2F%2F127.0.0.1" in resend_query
        assert await page.locator("#auth-resend").is_disabled()

        callback_page = await context.new_page()
        await callback_page.goto(base + "/#error=access_denied&error_description=secret-marker", wait_until="domcontentloaded")
        await callback_page.get_by_text("That email link could not be completed", exact=False).wait_for()
        assert await callback_page.evaluate("location.hash") == ""
        assert "secret-marker" not in await callback_page.locator("#auth-message").inner_text()
        assert await callback_page.locator("#auth-resend").is_visible()
        await callback_page.locator("#auth-email").fill("new-user@example.test")
        resend_rate_limit["enabled"] = True
        await callback_page.locator("#auth-resend").click()
        await callback_page.get_by_text("Too many requests", exact=False).wait_for()
        assert "token-leak-marker" not in await callback_page.locator("#auth-message").inner_text()
        resend_rate_limit["enabled"] = False
        await callback_page.close()

        # Confirmation tokens are consumed into the existing session store, then removed from the URL.
        users["callback-access"] = "confirmed@example.test"
        confirmation_page = await context.new_page()
        await confirmation_page.goto(base + "/#access_token=callback-access&refresh_token=callback-refresh&expires_in=3600", wait_until="domcontentloaded")
        await confirmation_page.locator("#username-setup").wait_for(state="visible")
        await confirmation_page.locator("#new-username").fill("confirmed_user")
        await confirmation_page.locator("#username-submit").click()
        await confirmation_page.locator("#app-content").wait_for(state="visible")
        assert await confirmation_page.evaluate("location.hash") == ""
        assert "callback-access" not in await confirmation_page.evaluate("location.href")
        assert "callback-refresh" not in await confirmation_page.evaluate("location.href")
        assert await confirmation_page.locator("#account-label").inner_text() == "Signed in"
        assert await confirmation_page.locator("#welcome-message").inner_text() == "Welcome, confirmed_user"
        assert "confirmed@example.test" not in await confirmation_page.locator("body").inner_text()
        await confirmation_page.close()

        await page.locator("#auth-mode").click()
        async def sign_in(email):
            await page.locator("#auth-email").fill(email)
            await page.locator("#auth-password").fill("mock-password-123")
            await page.locator("#auth-submit").click()
            await page.locator("#app-content").wait_for(state="visible")
            assert await page.locator("#account-label").inner_text() == "Signed in"
            assert email not in await page.locator("body").inner_text(), "active account UI must not display email"
            await page.wait_for_function("document.querySelectorAll('#task-list article').length >= 0")
            await page.wait_for_timeout(80)

        await sign_in("trent-a@example.test")
        await page.locator("#world-panel").wait_for(state="visible")
        news_link = page.get_by_role("link", name="Visit VOA News")
        await news_link.wait_for()
        assert await news_link.get_attribute("href") == "https://www.voanews.com/"
        assert await news_link.get_attribute("target") == "_blank"
        assert await news_link.get_attribute("rel") == "noopener noreferrer"
        assert await page.locator("#world-panel a[href='https://www.voanews.com/rssfeeds']").count() == 1
        assert await page.locator("#world-panel a[href='https://learningenglish.voanews.com/p/6021.html']").count() == 1
        assert "Headlines are not copied into this app" in await page.locator("#world-panel").inner_text()
        assert "third-party copyrighted work" in await page.locator("#world-panel").inner_text()
        legacy_news_api_status = await page.evaluate("async () => (await fetch('/api/world/news')).status")
        assert legacy_news_api_status == 404, "legacy news proxy must be unavailable"
        assert await page.locator("#world-rates-status").inner_text() == "Reference rates dated 2026-12-14."
        assert await page.locator("#world-rates-list").get_by_text("UGX: 3,700", exact=True).count() == 1
        assert world_requests["news"] == 0 and world_requests["rates"] > 0, "panel must request rates only, never copied news"
        await page.locator("#world-amount").fill("2")
        assert await page.locator("#world-rates-list").get_by_text("UGX: 7,400", exact=True).count() == 1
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
        news_before_optout = world_requests["news"]
        rates_before_optout = world_requests["rates"]
        await page.locator("#world-enabled").uncheck()
        await page.locator("#world-panel").wait_for(state="hidden")
        assert await page.evaluate("localStorage.getItem('steady-tasks-world-enabled')") == "false"
        await page.wait_for_timeout(200)
        assert world_requests["news"] == news_before_optout and world_requests["rates"] == rates_before_optout, "opted-out panel must stop requesting world data"
        await page.locator("#world-enabled").check()
        await page.locator("#world-panel").wait_for(state="visible")
        await page.get_by_role("link", name="Visit VOA News").wait_for()
        await page.wait_for_timeout(100)
        assert world_requests["news"] == 0 and world_requests["rates"] > rates_before_optout, "re-enabling the panel should resume rates without requesting news"
        await page.locator("#reminders-enabled").check()
        assert await page.locator("#reminder-tone").input_value() == "soft-chime", "enabling reminders should choose a default tone"
        assert await page.evaluate("localStorage.getItem('steady-tasks-reminder-tone')") == "soft-chime", "default tone should be saved per device"
        await page.locator("#reminder-tone").select_option("double-chime")
        assert await page.evaluate("localStorage.getItem('steady-tasks-reminder-tone')") == "double-chime"
        await page.locator("#reminder-preview").click()
        await page.locator("#settings-message").wait_for()
        assert "Preview" in await page.locator("#settings-message").inner_text() or "could not play" in await page.locator("#settings-message").inner_text()
        await page.evaluate("""() => {
          const original = tasks;
          tasks = [{id: 'e2e-reminder', title: 'E2E deadline reminder', deadline: new Date(Date.now() - 1000).toISOString(), completed_at: null}];
          checkDueReminders();
          checkDueReminders();
          tasks = original;
        }""")
        await page.get_by_text("Deadline reached: E2E deadline reminder", exact=True).wait_for()
        assert await page.locator(".reminder-notice").count() == 1, "due task should notify only once"
        await page.get_by_role("button", name="Dismiss deadline reminder for E2E deadline reminder").click()
        assert await page.locator(".reminder-notice").count() == 0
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
        assert await page.locator("#account-label").inner_text() == "Signed in"
        assert "trent-b@example.test" not in await page.locator("body").inner_text()
        assert await page.locator("#task-list article").count() == 0
        await page.wait_for_timeout(850)
        assert await page.locator("#app-content").is_visible(), "stale account 401 incorrectly signed out new user"
        assert await page.locator("#account-label").inner_text() == "Signed in"
        assert "trent-b@example.test" not in await page.locator("body").inner_text()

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
        print("PASS: signup pending, resend payload/cooldown, generic rate-limit handling, callback error sanitization, and confirmation-token URL cleanup")
        print("PASS: sign-in, task create, settings open, theme toggle, completion, logout/account switch, stale 401 isolation, refresh-vs-sign-out race")
        print("PASS: mocked news/rates rendering, amount conversion, and saved world-panel toggle")
        print("PASS: no uncaught browser or mocked-route errors")
        await browser.close()

    server.terminate()
    server.wait(timeout=5)


if __name__ == "__main__":
    asyncio.run(main())
