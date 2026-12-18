# Steady Tasks — hosted edition

A separate, hosted build of Steady Tasks. It preserves the existing task-list UI, deadlines, filters, streak/trophy displays, theme, background image, sounds and music-link settings. Tasks sync to Supabase and are private to the signed-in account. The original desktop release is not modified.

## Architecture and security

- Python standard-library HTTP server, bound to `0.0.0.0:$PORT` for Render; no Python package dependencies. It caps active request workers at 32 and applies a 10-second socket read timeout to request lines, headers, and bodies; overload receives a fast 503 instead of spawning more threads.
- Supabase Auth email/password signup/signin/confirmation and refresh. The browser uses only the Supabase **publishable/anon key**. Username resolution and reservation require a server-only `SUPABASE_SERVICE_ROLE_KEY`; it is never returned by `/api/config` or sent to the browser.
- The backend validates each access token using Supabase Auth's `/auth/v1/user` endpoint, then forwards that same user JWT to Supabase PostgREST. The database RLS policies are the final ownership boundary. Client-supplied owner IDs are ignored.
- Supabase table RLS and explicit grants restrict reads/writes to the authenticated owner. Task IDs are UUIDs.
- Same-origin task API, bounded JSON input, strict field validation, no credential or bearer-token logging, `no-store`, CSP, and common browser security headers.
- Theme, selected background, sound, reward URL, and trophy goal/effort remain in this browser's local storage, as in the existing app. They are **not synced to the account** and won't follow the user to another browser/device. Clearing browser storage removes these preferences; it does not remove cloud tasks.

## Local setup

1. Create a **new, empty** Supabase project for this app.
2. In Supabase SQL Editor, run `supabase/migrations/202612120001_tasks.sql`, then `supabase/migrations/202612140001_account_usernames.sql`. Do not run the tasks migration against an existing app's `public.tasks` table: it replaces that table's RLS policies. Review and test migrations in a separate project first.
3. In Supabase project settings, copy the project URL and publishable key (legacy `anon` key is also accepted).
4. Set these environment variables, then start the app:

   ```sh
   export SUPABASE_URL='https://YOUR-PROJECT.supabase.co'
   export SUPABASE_PUBLISHABLE_KEY='YOUR-PUBLISHABLE-KEY'
   export SUPABASE_SERVICE_ROLE_KEY='YOUR-SUPABASE-SERVICE-ROLE-KEY'
   export UPSTASH_REDIS_REST_URL='https://YOUR-REDIS.upstash.io'
   export UPSTASH_REDIS_REST_TOKEN='YOUR-REDIS-REST-TOKEN'
   python app.py
   ```

   Open `http://localhost:10000` (or the port shown). The service-role secret is server-only: do not put it in frontend config or commit it.

5. In Supabase Auth → URL Configuration, allow the exact local callback URL `http://localhost:10000/` for local sign-up confirmation. For deployment, also allow the Render service's `https://<service>.onrender.com/` URL.
6. For public sign-ups, configure a custom SMTP provider in Supabase Auth → SMTP Settings and verify its sender/domain. Supabase's built-in email delivery is restricted to project-team recipients and is not sufficient for general public registrations. Keep email confirmation enabled; do not disable it as a workaround. Test confirmation and password-reset/email delivery before sharing publicly.

## Render deployment (not deployed by this package)

- In Render, create a new **Web Service**, connect the `Aklebulan/it-portfolio` GitHub repository, and set **Root Directory** to `projects/steady-tasks-web`. Set the build command to `python -m compileall -q app.py`, start command to `python app.py`, and select the **Free** plan. Alternatively, use a Blueprint configured to locate this folder's `render.yaml`.
- Set Supabase and Upstash Redis variables, plus `TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY`, and `USERNAME_CHALLENGE_HOSTNAME` (the exact public hostname). Username sign-in/setup remain disabled unless service credentials, live HTTPS Redis, the username table/RPC, trusted source IP, and all Turnstile settings are present. The private Turnstile secret stays server-side; `/api/config` exposes only the public widget key. Every username sign-in needs a fresh Turnstile response, verified by the server against Cloudflare Siteverify with expected hostname and action `username_login`; missing, invalid, expired, or unverifiable challenges fail closed. Email/password auth is not gated by these username-only controls.
- The limiter uses a 15-minute window: at most 10 attempts per username+source-IP pair and 600 per source IP, with no global or account-wide counter. This avoids cross-IP account lockout. Turnstile adds friction against distributed guessing but cannot mathematically prevent determined humans, CAPTCHA-solving services, or stolen credentials; monitor and tune it. Source-IP budgets are shared behind NAT/VPN, so large shared networks may hit the per-source ceiling.
- Client-IP trust is deployment-specific and is not established by this code review. `LOGIN_CLIENT_IP_MODE=socket` is only for direct client-to-app exposure. Proxy modes (`proxy_header`, or Render's fixed `CF-Connecting-IP` header via `render_cf_connecting_ip`) additionally require `LOGIN_TRUSTED_PROXY_CIDRS` to contain the verified TCP-peer ranges of the proxies that overwrite the selected header. The app checks the peer against that allowlist before trusting exactly one literal IP header; missing CIDRs, wildcard all-address ranges, untrusted peers, duplicate/list/invalid values fail closed. Render's public edge header alone is not proof: private-network requests can bypass Cloudflare, so don't enable username sign-in until the actual ingress path and peer ranges/header-overwrite behavior are verified. Do not invent CIDRs or trust arbitrary caller-supplied forwarding headers. Render supplies `PORT`; the server binds to `0.0.0.0` and that port.
- Run the SQL migration in the Supabase project first. Allow the final Render HTTPS URL in Supabase Auth redirect URLs. Use HTTPS only for the public service.
- `GET /api/config` is the Render health check; it returns the URL, publishable key, VAPID public key, and (when fully configured) the public Turnstile site key. These are client-facing values; it never returns server secrets.

## Tests

Run `python -m unittest discover -s tests -v` and `python tests/e2e_username.py`. Tests use mocked Supabase responses and local HTTP/Chromium; they do not need live credentials or make live DB/auth calls. Existing broad E2E flow: `python tests/e2e_playwright.py`.

## News source and reuse limits

- The panel does not fetch, cache, or republish news headlines. VOA's current terms say exclusively VOA-produced material is public domain, but also say the site may include third-party copyrighted material (including Associated Press) that may not be copied or redistributed. An RSS byline is not proof of rights, so the app offers direct links to VOA News and its RSS directory instead of copying titles, dates, summaries, or article media. Terms: `https://learningenglish.voanews.com/p/6021.html`.
- Currency rates continue through the fixed HTTPS Canjean endpoint and are cached for one hour as Canjean recommends; the panel links/credits Canjean. Rates are indicative, not trading quotes.

## Current limitations / before public launch

- Live Supabase, email confirmation/SMTP, actual database policies, the Redis REST limiter, and Render deployment have not been exercised. Review/apply the migrations in a non-production project and test with multiple verified accounts before release. The API independently checks Supabase's verified-email timestamps before username setup/login; also confirm Supabase Auth's email-confirmation setting is enabled in the actual project. Username claiming uses an authenticated RPC plus a case-insensitive unique database constraint; username login fails closed if the service key, distributed limiter, or lookup is unavailable.
- Access and refresh tokens are held in browser local storage to support direct Supabase Auth REST flows. Same-origin script injection could expose them; this build avoids third-party scripts, uses a restrictive CSP, and renders dynamic text safely, but local-storage tokens are inherently more exposed than HttpOnly server sessions.
- Username login requires reachable Redis and a proven IP-source configuration; missing or untrusted configuration fails closed. Lua limiter behavior is covered by mocks only, not live Redis. Per-source limits can still inconvenience users behind shared NAT/VPN addresses, while a distributed botnet can rotate IPs to evade the per-source ceiling. Proxy-header mode additionally depends on deployment evidence that the configured proxy CIDRs are correct and the dedicated header is overwritten rather than passed through from the caller. Configure and verify that trust chain before enabling username login; consider a managed bot challenge/WAF for distributed abuse. Email-password login remains independent and continues through Supabase Auth.
- The service is designed for Supabase-hosted HTTPS projects, not arbitrary Postgres URLs. Keep credentials in Render environment settings and never expose the service-role key to browser code, logs, or repository history.
