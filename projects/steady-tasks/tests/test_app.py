import importlib.util
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from http.server import ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('steady_app', ROOT / 'app.py')
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)

class AppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        app.DB_PATH = Path(cls.temp.name) / 'test.sqlite3'
        app.init_db()
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = 'http://127.0.0.1:' + str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close(); cls.thread.join(); cls.temp.cleanup()

    def request(self, path, method='GET', payload=None, headers=None):
        data = None if payload is None else json.dumps(payload).encode()
        hdr = {'Content-Type':'application/json'} if payload is not None else {}
        hdr.update(headers or {})
        req = urllib.request.Request(self.base+path, data=data, headers=hdr, method=method)
        try:
            with urllib.request.urlopen(req, timeout=3) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_lifecycle_and_storage(self):
        due = (datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
        status, body = self.request('/api/tasks', 'POST', {'title':'Read Python', 'deadline':due})
        self.assertEqual(status, 201)
        task = body['task']; self.assertIsNone(task['completed_at']); self.assertTrue(task['created_at'])
        task_id = task['id']
        self.assertTrue(any(t['id']==task_id for t in self.request('/api/tasks')[1]['tasks']))
        status, body = self.request(f'/api/tasks/{task_id}','PATCH', {'completed':True})
        self.assertEqual(status, 200); self.assertTrue(body['task']['completed_at'])
        status, body = self.request(f'/api/tasks/{task_id}','PATCH', {'completed':False})
        self.assertIsNone(body['task']['completed_at'])
        status, body = self.request(f'/api/tasks/{task_id}','PATCH', {'title':'Read Python again','deadline':due})
        self.assertEqual(body['task']['title'],'Read Python again')
        self.assertEqual(self.request(f'/api/tasks/{task_id}','DELETE',{})[0],200)
        self.assertEqual(self.request(f'/api/tasks/{task_id}','DELETE',{})[0],404)

    def test_validation_and_origin(self):
        future = (datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
        past = (datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
        self.assertEqual(self.request('/api/tasks','POST',{'title':'','deadline':future})[0],400)
        self.assertEqual(self.request('/api/tasks','POST',{'title':'x','deadline':past})[0],400)
        self.assertEqual(self.request('/api/tasks','POST',{'title':'x','deadline':'2026-12-20T12:00'})[0],400)
        self.assertEqual(self.request('/api/tasks','POST',{'title':'x','deadline':future},{'Origin':'https://evil.example'})[0],400)
        self.assertEqual(self.request('/api/tasks/999999','PATCH',{'completed':True})[0],404)

if __name__ == '__main__':
    unittest.main()
