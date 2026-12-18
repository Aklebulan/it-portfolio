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
- In Render Environment, set `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `UPSTASH_REDIS_REST_URL`, and `UPSTASH_REDIS_REST_TOKEN`; secrets are not committed. Username login and username setup remain disabled until the server verifies the private key, a live HTTPS Redis `PING`, the account-username table, and the claim RPC in PostgREST's schema cache. This feature gate does not block email sign-in or existing tasks. A single Redis Lua operation atomically increments a hashed per-username counter (limit: 10) and a shared global counter (limit: 600) in the same 15-minute fixed window. Once a username has crossed its limit, further attempts against that same name are still blocked but do not consume the shared global budget; the first 10 attempts per name still count globally, so high-cardinality sprays remain capped. No visitor-IP bucket is used because Render's socket peer may be shared by all visitors; forwarded-IP headers are untrusted and ignored. The global bucket can still temporarily block all username sign-ins if a spray across many names exhausts it, so tune its ceiling to observed legitimate traffic; email sign-in and existing tasks remain independent. Do not add IP-scoped buckets until the exact proxy chain and trusted-hop configuration are established; blindly trusting X-Forwarded-For permits spoofing, while treating Render's peer as a visitor address collapses all users together. Restrict both credentials to the Render server environment. Render supplies `PORT`; the server binds to `0.0.0.0` and that port.
- Run the SQL migration in the Supabase project first. Allow the final Render HTTPS URL in Supabase Auth redirect URLs. Use HTTPS only for the public service.
- `GET /api/config` is the Render health check; it returns only the URL and publishable key (both public client configuration), never a service-role credential.

## Tests

Run `python -m unittest discover -s tests -v` and `python tests/e2e_username.py`. Tests use mocked Supabase responses and local HTTP/Chromium; they do not need live credentials or make live DB/auth calls. Existing broad E2E flow: `python tests/e2e_playwright.py`.

## News source and reuse limits

- The panel does not fetch, cache, or republish news headlines. VOA's current terms say exclusively VOA-produced material is public domain, but also say the site may include third-party copyrighted material (including Associated Press) that may not be copied or redistributed. An RSS byline is not proof of rights, so the app offers direct links to VOA News and its RSS directory instead of copying titles, dates, summaries, or article media. Terms: `https://learningenglish.voanews.com/p/6021.html`.
- Currency rates continue through the fixed HTTPS Canjean endpoint and are cached for one hour as Canjean recommends; the panel links/credits Canjean. Rates are indicative, not trading quotes.

## Current limitations / before public launch

- Live Supabase, email confirmation/SMTP, actual database policies, the Redis REST limiter, and Render deployment have not been exercised. Review/apply the migrations in a non-production project and test with multiple verified accounts before release. The API independently checks Supabase's verified-email timestamps before username setup/login; also confirm Supabase Auth's email-confirmation setting is enabled in the actual project. Username claiming uses an authenticated RPC plus a case-insensitive unique database constraint; username login fails closed if the service key, distributed limiter, or lookup is unavailable.
- Access and refresh tokens are held in browser local storage to support direct Supabase Auth REST flows. Same-origin script injection could expose them; this build avoids third-party scripts, uses a restrictive CSP, and renders dynamic text safely, but local-storage tokens are inherently more exposed than HttpOnly server sessions.
- Username login requires a reachable shared Redis REST rate limiter; its atomic Lua behavior is covered by mocks but has not been verified against live Redis. Failures block username login instead of falling back to per-process or proxy-header-based limits. A username-specific counter still lets anyone who knows a username block that name for the remainder of the 15-minute window; removing that targeted denial-of-service risk without allowing distributed guessing requires a trustworthy client identity or an additional abuse-control layer (for example a managed WAF/bot challenge), neither of which is configured here. The shared 600-attempt ceiling also remains a choke point: a spray across many names can temporarily deny username login to everyone. Calibrate it to observed legitimate volume and monitor 429s before public launch. No spoofable client-IP headers are used; email-password login is unchanged and continues through Supabase Auth.
- The service is designed for Supabase-hosted HTTPS projects, not arbitrary Postgres URLs. Keep credentials in Render environment settings and never expose the service-role key to browser code, logs, or repository history.
