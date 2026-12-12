# Steady Tasks: application and code documentation

## 1. Purpose and scope
Steady Tasks is a small, local-first task manager for a single user or trusted shared computer. It demonstrates a Python web service, a responsive interface, JSON requests, SQLite persistence, deadline calculations and basic test automation. It is a practice project created with AI assistance; it is not a completed client delivery. The application runs without third-party Python packages. See `README.md` for installation, use and licensing.

## 2. Features and expected behaviour
- A task has a title, creation timestamp, required deadline and optional completion timestamp. The creation timestamp is the timer's start.
- When a task is open, the interface refreshes elapsed time and the time to its deadline once per second. After the deadline, it shows time overdue.
- Marking a task complete records the completion timestamp. The elapsed display freezes at the completion time, and the interface compares that timestamp with the deadline. Reopening the task clears completion; elapsed time again covers the whole interval since creation, including time previously marked complete. This is not an activity stopwatch or proof of work.
- Tasks can be edited, deleted (after confirmation), searched, filtered by status and sorted by deadline or newest first. New deadlines must be in the future; editing an existing deadline may put it in the past.
- The server persists task records locally in SQLite, so tasks remain after restarting the server. The browser computes countdowns from stored timestamps: they catch up after a reload, but no alarm or notification is sent while the browser is closed.
- Responsive settings support light and dark appearance and an optional completion sound. Settings are saved in the current browser's `localStorage`, not in SQLite; they are browser-specific and do not sync to other browsers or the cloud.
- A user-selected background image is saved in browser `localStorage` as a data URL. Supported formats are JPEG, PNG and WebP; the image file is limited to 1 MiB and is not uploaded to the server.
- An optional HTTPS Spotify, SoundCloud or Audiomack URL can be saved. The reward link is visible whenever a music URL is saved and at least one task is currently complete, including after reload. The user must click it; it does not autoplay, and internet access is required. There is no account integration or guarantee that the external service will play it.
- The streak counts consecutive local calendar days on which at least one task is currently completed. It starts with a completion today or yesterday; without either, there is no active streak. Reopening or deleting completed tasks can shorten or reset the count.
- The trophy is displayed once at least one task is currently complete. Before a three-day streak, the white marker is the beginning state. Proposed default streak tiers are bronze at 3 days, silver at 7, gold at 14, diamond at 30 and opal at 60; these thresholds are adjustable later. Progress is recomputed from the current set of completed tasks, not kept as a permanent high-water mark, so unchecking or deleting tasks can reduce or reset it.
- The goal and effort feature lets the user enter a goal and self-rate effort from 1–5. Ratings of 1–3 yield a small coin reward and ratings of 4–5 a large coin reward. These are self-reports, not measured achievement; a stated goal does not prove effort or that the goal was met. Goal and rating data are stored in this browser's `localStorage`, separately from task records in SQLite, and are not synced to the cloud.

## 3. Architecture

```text
Browser (HTML, CSS, JavaScript)
    | fetch() over HTTP on loopback
    v
Python ThreadingHTTPServer + request handler (app.py)
    | parameterised SQL
    v
Local SQLite database (tasks.sqlite3)
```

The browser is responsible for presentation, user interactions, clock display and browser-local settings. The Python server validates input, exposes a small JSON API and stores task records. Each database operation opens a SQLite connection with a context manager; SQLite serialises conflicting writes. Static files are limited to an explicit allowlist. The server binds to `127.0.0.1` and is intended only for the computer running it, not deployment to the public internet. There is no sign-in, encryption, multi-user separation, remote access or cloud synchronisation. Browser settings, including the selected image, theme, optional completion sound/link, goal and effort rating, live in `localStorage`; they are separate from the SQLite task database and specific to that browser profile.

### Project structure

```text
steady-tasks/
  app.py                 HTTP server, input validation, SQLite access
  static/index.html      Accessible page structure and form
  static/style.css       Responsive visual styles
  static/app.js          Interface logic, API calls and live timers
  tests/test_app.py      HTTP lifecycle and input validation tests
  README.md              Setup, usage, constraints and test commands
  DOCUMENTATION.md       Architecture, API and code reference
  LICENSE                MIT terms for this project
  .gitignore             Excludes the local database and Python cache
```

## 4. Data model and time

The `tasks` table has `id` (integer primary key), `title` (text), `created_at` (UTC timestamp), `deadline` (UTC timestamp) and nullable `completed_at` (UTC timestamp). The browser converts the device-local date/time selected in the form to an ISO 8601 timestamp with an offset. The server requires a timezone and normalises it to UTC; the browser displays dates in the viewing device's timezone. The UI's countdowns use the device clock, so an incorrect clock affects the display.

## 5. HTTP API

All payloads and responses use UTF-8 JSON. Mutation requests must have `Content-Type: application/json`. An `Origin` header, if supplied, must be HTTP and match the request Host. This is a defence for local use, not a substitute for authentication in a network deployment.

| Method | Path | Purpose | Success |
| --- | --- | --- | --- |
| GET | `/api/tasks` | List tasks newest first | 200 `{ "tasks": [...] }` |
| POST | `/api/tasks` | Create a task | 201 `{ "task": {...} }` |
| PATCH | `/api/tasks/{id}` | Set completion or update title/deadline | 200 `{ "task": {...} }` |
| DELETE | `/api/tasks/{id}` | Delete a task | 200 `{ "deleted": true }` |

Create example:

```json
{ "title": "Practise Python", "deadline": "2030-01-01T15:00:00Z" }
```

A completion update is `{ "completed": true }` or `{ "completed": false }`. An edit must supply both fields, for example `{ "title": "Practise networking", "deadline": "2030-01-02T15:00:00Z" }`. A DELETE request carries an empty JSON object `{}`. The server accepts titles of 1–120 characters after trimming. Input validation failures return 400 and a JSON `error` message. Unknown endpoints or task IDs return 404; DELETE for a missing task returns `{ "deleted": false }`. The request body is limited to 10,000 bytes. Unexpected server failures are not guaranteed to return a JSON body.

### Record example

```json
{
  "id": 1,
  "title": "Practise Python",
  "created_at": "2029-12-30T12:00:00Z",
  "deadline": "2030-01-01T15:00:00Z",
  "completed_at": null
}
```

## 6. Code reference

### `app.py`
- `now_iso()` returns the current UTC timestamp; `utc_date(value)` parses and normalises an offset-aware deadline.
- `init_db()` creates the table if it does not yet exist. `clean_title(value)` enforces title length and whitespace rules; `row_dict(row)` maps a database row to API fields.
- `Handler.json_response()` writes JSON responses; `read_json()` checks request origin, content type, size and object shape; `task_id()` validates a numeric task URL.
- `do_GET()` serves the task list and allowlisted static assets. Static responses send a Content Security Policy: `default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; base-uri 'none'; frame-ancestors 'none'`. `data:` images allow the user-selected local background, and inline styles allow JavaScript to apply it through `body.style.backgroundImage`; `script-src 'self'` and the other restrictions remain in force. `do_POST()`, `do_PATCH()` and `do_DELETE()` implement creation, modification and deletion. SQL values are parameterised, rather than interpolated into SQL text.
- The main block starts a threaded server on the local loopback interface. `PORT` changes its port; `STEADY_DB` can override the database path for testing.

### `static/app.js`
- `api()` makes JSON HTTP requests and reports errors. `refresh()` reloads persisted tasks.
- `render()` filters and sorts records, creates DOM elements, and attaches checkbox/edit/delete handlers. User-provided titles are added with `textContent`, not interpreted as HTML.
- `updateTimes()` computes elapsed and remaining durations using stored timestamps; it runs each second. `duration()` converts milliseconds to days, hours, minutes and seconds.
- Form submission converts the local deadline to UTC using `Date.toISOString()`. Edit currently uses browser prompts. These are simple but less polished than an in-page form.

### Interface and accessibility
The layout uses semantic headings, explicit form labels, keyboard-focus indicators, live status messages and responsive CSS. Filters expose their state with `aria-pressed`. These choices improve accessibility but do not establish formal accessibility-standard conformance; a full audit and assistive-technology testing would be needed.

## 7. Testing

Run `python3 -m unittest discover -s tests -v` from this project folder. Tests start a temporary loopback server with an isolated SQLite database, then check create/list/complete/reopen/edit/delete, missing records, deadline and title validation, and mismatched origin rejection. Timer rendering, different timezones, keyboard access, screen readers, concurrent writes and visual layout need separate manual or automated browser testing. No performance or production security audit has been claimed.

## 8. Security and operational limitations

The app is designed for local use only. It has no authentication or authorisation and stores task content unencrypted on disk. Do not put secrets or sensitive client data in it, or expose it on a public network. CORS is not enabled; origin checks and JSON requests provide basic local-browser protection. The CSP permits `data:` images and `'unsafe-inline'` styles so a user-selected local image can be applied with `body.style.backgroundImage`. This is a narrow compatibility allowance for the local UI, not a secure boundary against untrusted code: inline styles are allowed for content on the trusted app origin. Keep the app on the local machine and use it only on a trusted computer/browser profile. Saved music links are ordinary outbound links, not account integrations or embedded guaranteed playback. There is no cloud sync or automated backup. Before updating or replacing app files, back up the unencrypted `tasks.sqlite3` database and preserve it beside the replacement `app.py`; browser settings remain in that same browser's `localStorage` and are not in the database backup. Existing settings do not transfer to another browser profile. The app does not send notifications or mobile sync. Browser prompts are used for edits.

## 9. Licence and attribution

The MIT licence in this project folder allows free use, modification and distribution when its conditions are met, without warranty. The documentation and code are AI-assisted practice work; Trent can run, inspect, understand and extend the project before describing his own contributions.
