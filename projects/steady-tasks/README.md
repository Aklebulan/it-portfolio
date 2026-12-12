# Steady Tasks

A calm, responsive to-do app built with Python 3, SQLite, HTML, CSS and JavaScript. This is an AI-assisted practice project for Trent's portfolio, not a completed client job. It uses fictional or user-entered tasks, not client records.

## Features

- Add tasks with a required deadline in local date and time.
- Live time elapsed since a task was added and a countdown to its deadline; overdue tasks show time overdue.
- A checkbox marks a task complete. Elapsed time freezes and the app indicates whether it was completed before or after its deadline. Unchecking it resumes the elapsed calculation from the original start time, so time while completed is included after reopening.
- Edit or delete tasks, search, filter by completion, and sort by deadline or newest first.
- Tasks persist in a SQLite database on the computer where the Python app runs. Nothing is sent to a cloud service by the app.
- Responsive settings include light/dark appearance and an optional completion sound. Settings, including the theme, are saved in this browser's `localStorage`, not in SQLite; they are browser-specific and do not sync to the cloud.
- You can choose a local JPEG, PNG or WebP background image up to 1 MiB. The image is kept in this browser's `localStorage`, not uploaded to the server.
- You can save an HTTPS Spotify, SoundCloud or Audiomack URL. The reward link is visible when a music URL is saved and at least one task is currently complete, including after reload. Opening it requires your click and an internet connection; it does not autoplay. There is no account integration or guarantee the service will play it.
- A streak counts consecutive local calendar days with at least one task currently marked complete. It is active when completion occurred today or yesterday; reopening or deleting completed tasks can shorten or reset it.
- A trophy is displayed once at least one task is currently complete. Before a three-day streak, its white marker is the starting state; the proposed streak tiers are bronze at 3 days, silver at 7, gold at 14, diamond at 30 and opal at 60. These are adjustable proposed defaults, not fixed achievements. Progress is recomputed from tasks currently marked complete, so unchecking or deleting tasks can lower or reset it.
- Users can enter a goal and self-rate effort from 1–5. Ratings 1–3 give a small coin reward; ratings 4–5 give a large one. These are self-reports, not measured achievement, and a goal does not prove effort or completion. Goal and rating data are saved in this browser's `localStorage`, not in SQLite or the cloud.
- Responsive design and no external packages.

## Run locally

Python 3.9 or newer is required. In the `projects/steady-tasks` folder run:

```bash
python3 app.py
```

Open `http://127.0.0.1:8000` on the **same computer**. Press Ctrl+C in the program window to stop the server. If the port is already in use, on Linux/macOS use `PORT=8001 python3 app.py` and open `http://127.0.0.1:8001`. On Windows, `python app.py` generally works instead of `python3 app.py`.

The app listens only on the local machine, has no login or multi-user isolation, and is not intended to be exposed to the internet. If Python runs on another machine or a remote server, the local URL refers to that machine, not a phone. The Python app must be running while the page is used. It does not send notifications or alarms; countdowns are calculated while the page is open and catch up when it is reopened.

## Data and testing

Tasks are stored in `tasks.sqlite3` next to `app.py`. The `.gitignore` prevents that file from being committed by default. The database is unencrypted; avoid sensitive information and back it up before updating or replacing app files. When replacing files, preserve `tasks.sqlite3` next to `app.py` or task data will be lost. Browser settings are stored separately in that browser's `localStorage`; they are browser-specific and are not included in a database backup or synced to the cloud. Times are saved in UTC and displayed in the local timezone of the viewing device. Editing a deadline can intentionally place it in the past. The elapsed time on a completed task records time from creation to completion, not active work time. Deletion cannot be undone.

Run automated tests: `python3 -m unittest discover -s tests -v`

## Documentation

See [DOCUMENTATION.md](DOCUMENTATION.md) for a detailed explanation of the architecture, data model, API, code, security and testing.

## License

MIT: free to use, modify and distribute under the terms in [LICENSE](LICENSE). No warranty is provided. The license applies to this project folder, not automatically to the other projects in this repository.
