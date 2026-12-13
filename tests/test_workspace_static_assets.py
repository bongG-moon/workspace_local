"""Exercise production static routing instead of the browser fixture's file server.

The app stub has no state directory, CLI, settings, database or update workers.
Only the real loopback HTTP handler and bundled public assets are exercised.
"""
from html.parser import HTMLParser
import threading
from types import SimpleNamespace
import unittest
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from local_app.server import ASSETS, Server


class EntryAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'script' and attrs.get('src'):
            self.assets[attrs['src']] = 'text/javascript'
        elif tag == 'link' and 'stylesheet' in attrs.get('rel', '').split():
            self.assets[attrs['href']] = 'text/css'


class WorkspaceStaticAssetsTests(unittest.TestCase):
    def setUp(self):
        appearance = SimpleNamespace(snapshot=lambda: {'theme': 'light', 'effective': 'light'})
        self.server = Server(SimpleNamespace(token='isolated-static-test', appearance=appearance), 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.opener = build_opener(ProxyHandler({}))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)

    def get(self, path, headers=None):
        return self.opener.open(Request(self.server.origin + path, headers=headers or {}), timeout=5)

    def test_every_entry_script_and_stylesheet_is_served_by_production_http(self):
        with self.get('/') as response:
            self.assertEqual(response.status, 200)
            parser = EntryAssets()
            parser.feed(response.read().decode('utf-8'))
        self.assertIn('/conversation-nav.js', parser.assets)
        self.assertIn('/conversation-nav.css', parser.assets)
        for stem in ('message-search', 'message-targets', 'bookmark-picker', 'bookmark-references'):
            for ext in ('js', 'css'):
                self.assertIn(f'/{stem}.{ext}', parser.assets)
        self.assertGreater(len(parser.assets), 50)
        for url, mime in parser.assets.items():
            with self.subTest(asset=url):
                parsed = urlsplit(url)
                self.assertFalse(parsed.scheme or parsed.netloc, 'Entry assets must remain local')
                self.assertTrue(parsed.path.startswith('/'))
                with self.get(url) as response:
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.headers.get_content_type(), mime)
                    self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
                    self.assertEqual(response.read(), (ASSETS / parsed.path.lstrip('/')).read_bytes())

    def test_navigation_assets_keep_same_origin_and_explicit_route_limits(self):
        for path in ('/conversation-nav.js', '/conversation-nav.css'):
            with self.subTest(asset=path), self.assertRaises(HTTPError) as caught:
                self.get(path, {'Origin': 'https://unrelated.example'})
            self.assertEqual(caught.exception.code, 403)
        with self.assertRaises(HTTPError) as caught:
            self.get('/conversation-nav-private.js')
        self.assertEqual(caught.exception.code, 404)


if __name__ == '__main__':
    unittest.main()
