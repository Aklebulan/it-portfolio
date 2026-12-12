#!/usr/bin/env python3
"""Steady Tasks: local-first to-do app using only Python's standard library."""
import json
import os
import sqlite3
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get('STEADY_DB', str(ROOT / 'tasks.sqlite3')))
MAX_BODY = 10000


def now_iso():
    """Return the current UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def utc_date(value):
    """Validate an offset-aware date string and normalise it to UTC.

    Raises ValueError when the date is invalid or lacks a timezone.
    """
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError('Deadline must be a valid date and time.')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError('missing timezone')
        return parsed.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    except (ValueError, OverflowError):
        raise ValueError('Deadline must be a valid date and time with timezone.')


def init_db():
    """Create the tasks table if the database is new."""
    with sqlite3.connect(DB_PATH) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            deadline TEXT NOT NULL,
            completed_at TEXT
        )''')


def clean_title(value):
    """Trim and validate a non-empty task title (at most 120 characters)."""
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 120:
        raise ValueError('Task name must be 1–120 characters.')
    return value.strip()


def row_dict(row):
    """Convert a selected SQLite row into the public task representation."""
    return dict(zip(('id', 'title', 'created_at', 'deadline', 'completed_at'), row))


class Handler(BaseHTTPRequestHandler):
    """Serve the local interface and validate task API requests."""
    def json_response(self, status, payload):
        """Send a UTF-8 JSON response with the supplied HTTP status."""
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_json(self):
        """Read a bounded JSON object after validating content type and origin."""
        origin = self.headers.get('Origin')
        if origin:
            o = urlsplit(origin)
            if o.scheme != 'http' or o.netloc != self.headers.get('Host'):
                raise ValueError('Request origin not allowed.')
        if self.headers.get_content_type() != 'application/json':
            raise ValueError('Expected JSON request.')
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length <= 0 or length > MAX_BODY:
                raise ValueError('Invalid request size.')
            result = json.loads(self.rfile.read(length))
            if not isinstance(result, dict):
                raise ValueError('Expected a JSON object.')
            return result
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError('Invalid request body.')

    def task_id(self):
        """Parse a valid positive SQLite task ID from the request path."""
        path = urlsplit(self.path).path
        parts = path.strip('/').split('/')
        if len(parts) != 3 or parts[:2] != ['api', 'tasks'] or not parts[2].isdigit():
            return None
        value = int(parts[2])
        return value if 0 < value < 2**63 else None

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/api/tasks':
            with sqlite3.connect(DB_PATH) as db:
                rows = db.execute('SELECT id,title,created_at,deadline,completed_at FROM tasks ORDER BY id DESC').fetchall()
            return self.json_response(200, {'tasks': [row_dict(r) for r in rows]})
        assets = {'/': ('index.html', 'text/html; charset=utf-8'), '/app.js': ('app.js', 'text/javascript; charset=utf-8'), '/style.css': ('style.css', 'text/css; charset=utf-8'), '/style-settings.css': ('style-settings.css', 'text/css; charset=utf-8'), '/style-trophies.css': ('style-trophies.css', 'text/css; charset=utf-8'), '/app-settings.js': ('app-settings.js', 'text/javascript; charset=utf-8'), '/app-render.js': ('app-render.js', 'text/javascript; charset=utf-8')}
        if path not in assets:
            return self.json_response(404, {'error': 'Not found.'})
        filename, mime = assets[path]
        data = (ROOT / 'static' / filename).read_bytes()
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if urlsplit(self.path).path != '/api/tasks':
            return self.json_response(404, {'error': 'Not found.'})
        try:
            data = self.read_json()
            title, deadline = clean_title(data.get('title')), utc_date(data.get('deadline'))
            if datetime.fromisoformat(deadline.replace('Z', '+00:00')) <= datetime.now(timezone.utc):
                raise ValueError('Choose a deadline in the future.')
            with sqlite3.connect(DB_PATH) as db:
                cur = db.execute('INSERT INTO tasks (title,created_at,deadline) VALUES (?,?,?)', (title, now_iso(), deadline))
                row = db.execute('SELECT id,title,created_at,deadline,completed_at FROM tasks WHERE id=?', (cur.lastrowid,)).fetchone()
            return self.json_response(201, {'task': row_dict(row)})
        except ValueError as e:
            return self.json_response(400, {'error': str(e)})

    def do_PATCH(self):
        task_id = self.task_id()
        if task_id is None:
            return self.json_response(404, {'error': 'Not found.'})
        try:
            data = self.read_json()
            if set(data) == {'completed'} and isinstance(data['completed'], bool):
                with sqlite3.connect(DB_PATH) as db:
                    cur = db.execute('UPDATE tasks SET completed_at=? WHERE id=?', (now_iso() if data['completed'] else None, task_id))
                    row = db.execute('SELECT id,title,created_at,deadline,completed_at FROM tasks WHERE id=?', (task_id,)).fetchone()
            elif set(data) == {'title', 'deadline'}:
                title, deadline = clean_title(data['title']), utc_date(data['deadline'])
                with sqlite3.connect(DB_PATH) as db:
                    cur = db.execute('UPDATE tasks SET title=?,deadline=? WHERE id=?', (title, deadline, task_id))
                    row = db.execute('SELECT id,title,created_at,deadline,completed_at FROM tasks WHERE id=?', (task_id,)).fetchone()
            else:
                raise ValueError('Invalid task update.')
            if not cur.rowcount:
                return self.json_response(404, {'error': 'Task not found.'})
            return self.json_response(200, {'task': row_dict(row)})
        except ValueError as e:
            return self.json_response(400, {'error': str(e)})

    def do_DELETE(self):
        task_id = self.task_id()
        if task_id is None:
            return self.json_response(404, {'error': 'Not found.'})
        try:
            self.read_json()
            with sqlite3.connect(DB_PATH) as db:
                cur = db.execute('DELETE FROM tasks WHERE id=?', (task_id,))
            return self.json_response(200 if cur.rowcount else 404, {'deleted': bool(cur.rowcount)})
        except ValueError as e:
            return self.json_response(400, {'error': str(e)})


if __name__ == '__main__':
    init_db()
    port = int(os.environ.get('PORT', '8000'))
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    print(f'Steady Tasks is running at http://127.0.0.1:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nStopped.')
    finally:
        server.server_close()
