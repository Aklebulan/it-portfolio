#!/usr/bin/env python3
"""Browser-level mocked coverage for verified username setup and login."""
import asyncio
import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
EMAIL = "legacy.private@example.test"

async def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = dict(os.environ, PORT=str(port), SUPABASE_URL="https://mock.supabase.co", SUPABASE_PUBLISHABLE_KEY="mock-public-key", TURNSTILE_SITE_KEY="mock-site-key", TURNSTILE_SECRET_KEY="mock-secret", USERNAME_CHALLENGE_HOSTNAME="127.0.0.1")
    server = subprocess.Popen([sys.executable, str(ROOT / "app.py")], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    base = f"http://127.0.0.1:{port}"
    for _ in range(80):
        try:
            import urllib.request
            urllib.request.urlopen(base + "/api/config", timeout=0.2).close()
            break
        except Exception:
            if server.poll() is not None:
                raise RuntimeError(server.stderr.read().decode())
            await asyncio.sleep(0.1)
    else:
        server.terminate()
        raise RuntimeError("server failed to start")

    claimed = {EMAIL: None}
    readiness = {"ready": False}  # Render-like configuration: no username secrets/migration yet.
    username_login_bodies = []
    errors = []

    async def route_all(route):
        req = route.request
        path = urlparse(req.url).path
        try:
            if path == "/api/auth/username-readiness":
                await route.fulfill(json=dict(readiness))
                return
            if path == "/api/auth/username":
                if req.method == "GET":
                    who = req.headers.get("authorization", "").removeprefix("Bearer ")
                    user_email = EMAIL if who in ("email-session", "username-session") else None
                    await route.fulfill(json={"username": claimed.get(user_email)})
                else:
                    body = json.loads(req.post_data or "{}")
                    claimed[EMAIL] = body["username"]
                    await route.fulfill(json={"username": body["username"]})
                return
            if path == "/api/auth/username-login":
                body = json.loads(req.post_data or "{}")
                username_login_bodies.append(body)
                if body.get("username", "").lower() != "trent_one" or body.get("password") != "mock-password-123":
                    await route.fulfill(status=401, json={"error": "That username and password were not accepted."})
                else:
                    await route.fulfill(json={"access_token": "username-session", "refresh_token": "username-refresh", "expires_in": 3600, "user": {"id": "legacy-user"}})
                return
            if path == "/auth/v1/token":
                body = json.loads(req.post_data or "{}")
                if body.get("email") != EMAIL or body.get("password") != "mock-password-123":
                    await route.fulfill(status=400, json={"message": "invalid credentials"})
                else:
                    await route.fulfill(json={"access_token": "email-session", "refresh_token": "email-refresh", "expires_in": 3600, "user": {"id": "legacy-user", "email": EMAIL}})
                return
            if path == "/auth/v1/user":
                token = req.headers.get("authorization", "").removeprefix("Bearer ")
                if token in ("email-session", "username-session"):
                    await route.fulfill(json={"id": "legacy-user", "email": EMAIL, "email_confirmed_at": "2026-01-01T00:00:00Z"})
                else:
                    await route.fulfill(status=401, json={"message": "invalid token"})
                return
            if path == "/api/tasks":
                await route.fulfill(json={"tasks": []})
                return
            if path == "/api/world/rates":
                await route.fulfill(json={"base": "USD", "date": "2026-12-14", "rates": {}, "source": "mock"})
                return
            await route.continue_()
        except Exception as exc:
            errors.append(f"{req.method} {req.url}: {exc}")
            raise

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True, executable_path="/usr/bin/chromium", args=["--no-sandbox"])
            context = await browser.new_context()
            await context.route("**/*", route_all)
            page = await context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.goto(base, wait_until="domcontentloaded")
            await page.locator("#auth-email").fill(EMAIL)
            await page.locator("#auth-password").fill("mock-password-123")
            await page.locator("#auth-submit").click()
            await page.locator("#app-content").wait_for(state="visible")
            assert await page.locator("#username-setup").is_hidden(), "unconfigured username feature must not gate email-auth users"
            assert await page.locator("#account-label").inner_text() == "Signed in"
            assert EMAIL not in await page.locator("body").inner_text(), "active email-auth UI must not display the email"
            await page.locator("#sign-out").click()

            # Simulate all username prerequisites and the migration becoming ready.
            readiness["ready"] = True
            await page.locator("#auth-email").fill(EMAIL)
            await page.locator("#auth-password").fill("mock-password-123")
            await page.locator("#auth-submit").click()
            await page.locator("#username-setup").wait_for(state="visible")
            assert await page.locator("#app-content").is_hidden(), "verified account setup appears only after readiness passes"
            await page.locator("#new-username").fill("Trent_One")
            await page.locator("#username-submit").click()
            await page.locator("#app-content").wait_for(state="visible")
            await page.wait_for_timeout(150)
            assert claimed[EMAIL] == "Trent_One"
            assert await page.locator("#welcome-message").inner_text() == "Welcome, Trent_One"
            assert await page.locator("#account-label").inner_text() == "Signed in"
            assert EMAIL not in await page.locator("body").inner_text(), "username setup completion must not reveal the email"

            username_context = await browser.new_context()
            await username_context.add_init_script("window.turnstile={render:(el,opts)=>{queueMicrotask(()=>opts.callback('mock-turnstile-token'));return 1;},reset:()=>{}};")
            await username_context.route("**/*", route_all)
            username_page = await username_context.new_page()
            await username_page.goto(base, wait_until="domcontentloaded")
            await username_page.locator("#auth-email").fill("trent_one")
            await username_page.locator("#auth-password").fill("mock-password-123")
            await username_page.locator("#auth-submit").click()
            await username_page.locator("#app-content").wait_for(state="visible")
            await username_page.wait_for_timeout(150)
            assert len(username_login_bodies) == 1
            assert username_login_bodies[0] == {"username": "trent_one", "password": "mock-password-123", "challenge_token": "mock-turnstile-token"}
            assert await username_page.locator("#account-label").inner_text() == "Signed in", "username login must use a neutral account label"
            assert await username_page.locator("#welcome-message").inner_text() == "Welcome, Trent_One"
            assert EMAIL not in await username_page.locator("body").inner_text(), "username login UI must not reveal private email"
            await username_page.evaluate("""() => { const key = 'steady-tasks-hosted-auth-v1'; const session = JSON.parse(localStorage.getItem(key)); delete session.auth_method; localStorage.setItem(key, JSON.stringify(session)); }""")
            await username_page.reload(wait_until="domcontentloaded")
            await username_page.locator("#app-content").wait_for(state="visible")
            assert await username_page.locator("#account-label").inner_text() == "Signed in", "legacy username session must keep neutral account label after reload"
            assert await username_page.locator("#welcome-message").inner_text() == "Welcome, Trent_One"
            assert EMAIL not in await username_page.locator("body").inner_text(), "restored username session must not reveal private email"
            await username_page.close()
            await username_context.close()

            email_context = await browser.new_context()
            await email_context.route("**/*", route_all)
            email_page = await email_context.new_page()
            await email_page.goto(base, wait_until="domcontentloaded")
            await email_page.locator("#auth-email").fill(EMAIL)
            await email_page.locator("#auth-password").fill("mock-password-123")
            await email_page.locator("#auth-submit").click()
            await email_page.locator("#app-content").wait_for(state="visible")
            assert await email_page.locator("#account-label").inner_text() == "Signed in", "email auth must use a neutral account label"
            assert await email_page.locator("#welcome-message").inner_text() == "Welcome, Trent_One"
            assert EMAIL not in await email_page.locator("body").inner_text(), "email sign-in must not display the email"
            await email_page.reload(wait_until="domcontentloaded")
            await email_page.locator("#app-content").wait_for(state="visible")
            assert await email_page.locator("#welcome-message").inner_text() == "Welcome, Trent_One", "email-auth session restoration must retain username display"
            assert EMAIL not in await email_page.locator("body").inner_text(), "restored email-auth session must not display the email"
            await email_context.close()
            assert not errors, "browser errors: " + " | ".join(errors)
            await browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
    print("PASS: legacy verified account prompted, username claimed, username login hid email UI, email login retained")

if __name__ == "__main__":
    asyncio.run(main())
