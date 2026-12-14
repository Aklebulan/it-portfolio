import json
import unittest
from unittest.mock import patch

import world_data


class WorldDataTests(unittest.TestCase):
    def setUp(self):
        world_data._cache.clear()

    def test_rates_and_hourly_cache(self):
        payload = {'base': 'USD', 'date': '2026-12-14', 'rates': {'UGX': 3700, 'KES': 130, 'EUR': 0.9, 'GBP': 0.8}}
        with patch('world_data._read', return_value=json.dumps(payload).encode()) as read:
            a = world_data.get_world_data('rates')
            b = world_data.get_world_data('rates')
        self.assertEqual(a['rates']['UGX'], 3700)
        self.assertEqual(a, b)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(world_data.RATES_TTL_SECONDS, 3600)

    def test_rejects_invalid_rates(self):
        with patch('world_data._read', return_value=b'{"base":"USD","date":"2026-12-14","rates":{"UGX":-1}}'):
            with self.assertRaises(ValueError):
                world_data.get_world_data('rates')

    def test_news_is_not_a_fetchable_data_kind(self):
        with patch('world_data._read') as read:
            with self.assertRaisesRegex(ValueError, 'Unknown feed'):
                world_data.get_world_data('news')
        read.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'Unsafe source URL'):
            world_data._read('https://www.voanews.com/api/')

    def test_rates_redirects_require_allowed_https_provider_origin(self):
        import urllib.request
        handler = world_data._AllowedHTTPSRedirect()
        request = urllib.request.Request(world_data.RATES_URL)
        same_provider = handler.redirect_request(request, None, 302, 'Found', {}, 'https://canjean.com/api/latest.json')
        self.assertEqual(same_provider.full_url, 'https://canjean.com/api/latest.json')
        for target in (
            'https://attacker.example/collect',
            'http://canjean.com/api/feed',
            'https://canjean.com:8443/api/feed',
            'https://attacker@canjean.com/api/feed',
            'https://www.voanews.com/api/feed',
        ):
            with self.subTest(target=target), self.assertRaises(ValueError):
                handler.redirect_request(request, None, 302, 'Found', {}, target)

    def test_read_rejects_non_fixed_upstream(self):
        for url in ('http://canjean.com/api/rates/USD.json', 'https://attacker.test/feed',
                    'https://canjean.com:8443/api/rates/USD.json', 'https://www.voanews.com/api/'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                world_data._read(url)

    def test_unknown_kind_refused(self):
        with self.assertRaises(ValueError):
            world_data.get_world_data('other')


if __name__ == '__main__':
    unittest.main()
