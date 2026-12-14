"""Fixed-source, cached currency-rates proxy. No user-controlled upstream URLs."""
import datetime
import json
import math
import threading
import time
import urllib.parse
import urllib.request

RATES_URL = 'https://canjean.com/api/rates/USD.json'
ALLOWED_SOURCE_HOSTS = frozenset(('canjean.com',))
_cache = {}
_lock = threading.Lock()
RATES_TTL_SECONDS = 3600  # Canjean says responses are cached hourly.
MAX_BYTES = 512 * 1024


class _AllowedHTTPSRedirect(urllib.request.HTTPRedirectHandler):
    """Permit HTTPS redirects only on an explicitly allowed source host."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old = urllib.parse.urlsplit(req.full_url)
        new = urllib.parse.urlsplit(newurl)
        try:
            old_port, new_port = old.port, new.port
        except ValueError as exc:
            raise ValueError('Unsafe rates redirect') from exc
        if (old.scheme != 'https' or old.hostname not in ALLOWED_SOURCE_HOSTS
                or new.scheme != 'https' or new.hostname != old.hostname
                or new.hostname not in ALLOWED_SOURCE_HOSTS
                or old_port not in (None, 443) or new_port not in (None, 443)
                or old.username or old.password or new.username or new.password):
            raise ValueError('Unsafe rates redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read(url):
    """Read from the hard-coded HTTPS rates provider, with bounded I/O."""
    parsed = urllib.parse.urlsplit(url)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError('Unsafe source URL') from exc
    if (url != RATES_URL or parsed.scheme != 'https'
            or parsed.hostname not in ALLOWED_SOURCE_HOSTS or port not in (None, 443)
            or parsed.username or parsed.password or parsed.fragment):
        raise ValueError('Unsafe source URL')
    req = urllib.request.Request(url, headers={'User-Agent': 'SteadyTasks/1.0 (currency rates panel)'})
    opener = urllib.request.build_opener(_AllowedHTTPSRedirect())
    with opener.open(req, timeout=8) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('Source response too large')
    return data


def _rates():
    obj = json.loads(_read(RATES_URL))
    if obj.get('base') != 'USD':
        raise ValueError('Invalid rates')
    rates = {}
    for code in ('UGX', 'EUR', 'GBP', 'KES'):
        value = obj.get('rates', {}).get(code)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value <= 0:
            raise ValueError('Invalid rate')
        rates[code] = value
    date = obj.get('date')
    if not isinstance(date, str):
        raise ValueError('Invalid date')
    datetime.date.fromisoformat(date)
    return {'base': 'USD', 'rates': rates, 'date': date, 'source': 'Canjean'}


def get_world_data(kind):
    if kind != 'rates':
        raise ValueError('Unknown feed')
    with _lock:
        now = time.monotonic()
        saved = _cache.get(kind)
        if saved and now - saved[0] < RATES_TTL_SECONDS:
            return saved[1]
        result = _rates()
        _cache[kind] = (time.monotonic(), result)
        return result
