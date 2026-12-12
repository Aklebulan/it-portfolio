# Steady Tasks

A calm, responsive to-do app built with Python 3, SQLite, HTML, CSS and JavaScript. This is an AI-assisted practice project for Trent's portfolio, not a completed client job. It uses fictional or user-entered tasks, not client records.

## Features

- Add tasks with a required deadline in local date and time.
- Live time elapsed since a task was added and a countdown to its deadline; overdue tasks show time overdue.
- A checkbox marks a task complete. Elapsed time freezes and the app indicates whether it was completed before or after its deadline. Unchecking it resumes the elapsed calculation from the original start time, so time while completed is included after reopening.
- Edit or delete tasks, search, filter by completion, and sort by deadline or newest first.
- Tasks persist in a SQLite database on the computer where the Python app runs. Nothing is sent to a cloud service by the app.
- Responsive design and no external packages.

## Run locally

Python 3.9 or newer is required. In the `projects/steady-tasks` folder run:

```bash
python3 app.py
```

Open `http://127.0.0.1:8000` on the **same computer**. Press Ctrl+C in the program window to stop the server. If the port is already in use, on Linux/macOS use `PORT=8001 python3 app.py` and open `http://127.0.0.1:8001`. On Windows, `python app.py` generally works instead of `python3 app.py`.

The app listens only on the local machine, has no login or multi-user isolation, and is not intended to be exposed to the internet. If Python runs on another machine or a remote server, the local URL refers to that machine, not a phone. The Python app must be running while the page is used. It does not send notifications or alarms; countdowns are calculated while the page is open and catch up when it is reopened.

## Data and testing

Tasks are stored in `tasks.sqlite3` next to `app.py`. The `.gitignore` prevents that file from being committed by default. The database is unencrypted; avoid sensitive information and back it up if needed. Times are saved in UTC and displayed in the local timezone of the viewing device. Editing a deadline can intentionally place it in the past. The elapsed time on a completed task records time from creation to completion, not active work time. Deletion cannot be undone.

Run automated tests: `python3 -m unittest discover -s tests -v`

## Documentation

See [DOCUMENTATION.md](DOCUMENTATION.md) for a detailed explanation of the architecture, data model, API, code, security and testing.

## License

MIT: free to use, modify and distribute under the terms in [LICENSE](LICENSE). No warranty is provided. The license applies to this project folder, not automatically to the other projects in this repository.
