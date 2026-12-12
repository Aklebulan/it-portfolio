# Steady Tasks — hosted edition

A separate, hosted build of Steady Tasks. It preserves the existing task-list UI, deadlines, filters, streak/trophy displays, theme, background image, sounds and music-link settings. Tasks sync to Supabase and are private to the signed-in account. The original desktop release is not modified.

## Architecture and security

- Python standard-library HTTP server, bound to `0.0.0.0:$PORT` for Render; no Python package dependencies.
- Supabase Auth email/password signup/signin/confirmation and refresh. The browser uses only the Supabase **publishable/anon key**; no service-role key is used or accepted.
- The backend validates each access token using Supabase Auth's `/auth/v1/user` endpoint, then forwards that same user JWT to Supabase PostgREST. The database RLS policies are the final ownership boundary. Client-supplied owner IDs are ignored.
- Supabase table RLS and explicit grants restrict reads/writes to the authenticated owner. Task IDs are UUIDs.
- Same-origin task API, bounded JSON input, strict field validation, no credential or bearer-token logging, `no-store`, CSP, and common browser security headers.
- Theme, selected background, sound, reward URL, and trophy goal/effort remain in this browser's local storage, as in the existing app. They are **not synced to the account** and won't follow the user to another browser/device. Clearing browser storage removes these preferences; it does not remove cloud tasks.

## Local setup

1. Create a **new, empty** Supabase project for this app.
2. In Supabase SQL Editor, run `supabase/migrations/202612120001_tasks.sql`. Do not run it against an existing app's `public.tasks` table: it replaces that table's RLS policies.
3. In Supabase project settings, copy the project URL and publishable key (legacy `anon` key is also accepted).
4. Set these environment variables, then start the app:

   ```sh
   export SUPABASE_URL='https://YOUR-PROJECT.supabase.co'
   export SUPABASE_PUBLISHABLE_KEY='YOUR-PUBLISHABLE-KEY'
   python app.py
   ```

   Open `http://localhost:10000` (or the port shown). No secret key belongs in the browser or repository.

5. In Supabase Auth → URL Configuration, allow the exact local callback URL `http://localhost:10000/` for local sign-up confirmation. For deployment, also allow the Render service's `https://<service>.onrender.com/` URL.
6. For public sign-ups, configure a custom SMTP provider in Supabase Auth → SMTP Settings and verify its sender/domain. Supabase's built-in email delivery is restricted to project-team recipients and is not sufficient for general public registrations. Keep email confirmation enabled; do not disable it as a workaround. Test confirmation and password-reset/email delivery before sharing publicly.

## Render deployment (not deployed by this package)

- In Render, create a new **Web Service**, connect the `Aklebulan/it-portfolio` GitHub repository, and set **Root Directory** to `projects/steady-tasks-web`. Set the build command to `python -m compileall -q app.py`, start command to `python app.py`, and select the **Free** plan. Alternatively, use a Blueprint configured to locate this folder's `render.yaml`.
- In Render Environment, set `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY`; these values are intentionally not committed. Render supplies `PORT`; the server binds to `0.0.0.0` and that port.
- Run the SQL migration in the Supabase project first. Allow the final Render HTTPS URL in Supabase Auth redirect URLs. Use HTTPS only for the public service.
- `GET /api/config` is the Render health check; it returns only the URL and publishable key (both public client configuration), never a service-role credential.

## Tests

Run `python -m unittest discover -s tests -v`. The suite uses mocked Supabase Auth/PostgREST responses and a real local HTTP server; it does not require live credentials or make network calls. It covers authentication enforcement, origin rejection, per-user JWT forwarding, create/list/update/delete request construction, owner-ID spoofing resistance, input validation and error handling.

## Current limitations / before public launch

- Live Supabase, email confirmation/SMTP, actual database policies, and Render deployment have not been exercised without project credentials. RLS correctness is represented by the checked-in migration; run it and test with two separate user accounts before inviting users.
- Access and refresh tokens are held in browser local storage to support direct Supabase Auth REST flows. Same-origin script injection could expose them; this build avoids third-party scripts, uses a restrictive CSP, and renders dynamic text safely, but local-storage tokens are inherently more exposed than HttpOnly server sessions.
- No password-reset UI, OAuth sign-in, admin UI, account deletion flow, quotas, analytics, or application-level rate limiting is included. Supabase Auth's own email protections apply; consider edge rate limits and resource quotas before broad public promotion.
- The service is designed for Supabase-hosted HTTPS projects, not arbitrary Postgres URLs. Keep credentials in Render's environment settings and never use a Supabase service-role/secret key here.
