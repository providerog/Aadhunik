import socket
import unittest
from unittest.mock import MagicMock, patch

import shortener

URL = "https://short.example/path?x=1"
PUBLIC = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]


class ShortenerTests(unittest.TestCase):
    def fake_request(self, status, headers, body=b""):
        response = MagicMock()
        response.status = status
        response.getheader.side_effect = lambda key, default=None: headers.get(key, default)
        response.read.return_value = body
        conn = MagicMock()
        conn.getresponse.return_value = response
        return conn

    def resolve_with(self, conn):
        with patch.object(shortener.socket, "getaddrinfo", return_value=PUBLIC), \
             patch.object(shortener, "connect_public", return_value=MagicMock()), \
             patch.object(shortener.http.client, "HTTPSConnection", return_value=conn):
            return shortener.resolve(URL)

    def test_http_redirect_returns_location_without_fetching_destination(self):
        conn = self.fake_request(302, {"Location": "https://destination.example/next"})
        self.assertEqual(self.resolve_with(conn), "https://destination.example/next")
        conn.request.assert_called_once()
        conn.close.assert_called_once()

    def test_meta_refresh_and_header_refresh(self):
        conn = self.fake_request(200, {"Content-Type": "text/html; charset=utf-8"},
                                 b'<meta http-equiv="refresh" content="0; url=/next?a=1&amp;b=2">')
        self.assertEqual(self.resolve_with(conn), "https://short.example/next?a=1&b=2")
        conn = self.fake_request(200, {"Refresh": "5; url='https://destination.example/'"})
        self.assertEqual(self.resolve_with(conn), "https://destination.example/")

    def test_literal_javascript_redirect_without_executing_scripts(self):
        conn = self.fake_request(200, {"Content-Type": "text/html"}, b'<script>window.location.href = "https://destination.example/";</script>')
        self.assertEqual(self.resolve_with(conn), "https://destination.example/")
        conn = self.fake_request(200, {"Content-Type": "text/html"}, b'<script>if (false) location.href="https://destination.example/";</script>')
        with self.assertRaises(shortener.ResolutionError):
            self.resolve_with(conn)

    def test_unknown_page_and_unsafe_destination_fail(self):
        for conn in (self.fake_request(200, {"Content-Type": "text/html"}, b'<p>Wait for the timer</p>'),
                     self.fake_request(302, {"Location": "javascript:alert(1)"}),
                     self.fake_request(200, {"Content-Type": "text/html"}, b'<meta http-equiv="refresh" content="0;url=/a"><meta http-equiv="refresh" content="0;url=/b">')):
            with self.subTest(conn=conn), self.assertRaises(shortener.ResolutionError):
                self.resolve_with(conn)

    def test_block_invalid_and_private_hosts(self):
        for url in ("http://user@example.com/", "file:///etc/passwd", "https://example.com:8443/", "https://example.com/\r\nX:"):
            with self.subTest(url=url), self.assertRaises(shortener.ResolutionError):
                shortener.resolve(url)
        for host in ("127.0.0.1", "169.254.169.254", "10.0.0.1", "::1", "::ffff:127.0.0.1"):
            family = socket.AF_INET6 if ":" in host else socket.AF_INET
            with self.subTest(host=host), patch.object(shortener.socket, "getaddrinfo", return_value=[(family, socket.SOCK_STREAM, 6, "", (host, 443))]):
                with self.assertRaises(shortener.ResolutionError):
                    shortener.resolve(URL)
        with patch.object(shortener.socket, "getaddrinfo", return_value=PUBLIC + [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]):
            with self.assertRaises(shortener.ResolutionError):
                shortener.resolve(URL)

    def test_connect_uses_checked_address(self):
        sock = MagicMock()
        with patch.object(shortener.socket, "socket", return_value=sock):
            self.assertIs(shortener.connect_public(PUBLIC, "short.example", False), sock)
        sock.connect.assert_called_once_with(("93.184.216.34", 443))

    def test_other_mistral_paths_use_generic_resolver(self):
        url = "https://links.apps.mistral.run/example"
        with patch.object(shortener, "generic_resolve", return_value="https://example.com/") as generic:
            self.assertEqual(shortener.resolve(url), "https://example.com/")
        generic.assert_called_once_with(url)

    def test_mask_shield_launch_resolves_verification_without_visiting_final_url(self):
        url = "https://links.apps.mistral.run/example"
        target = "https://links.apps.mistral.run/redirect/example"
        page = f'<script>function openSecureRoute(){{const target="{target}";window.location.href=target}}openSecureRoute();</script>'.encode()
        conn = self.fake_request(200, {"Content-Type": "text/html"}, page)
        with patch.object(shortener.socket, "getaddrinfo", return_value=PUBLIC), \
             patch.object(shortener, "connect_public", return_value=MagicMock()), \
             patch.object(shortener.http.client, "HTTPSConnection", return_value=conn), \
             patch.object(shortener.mistral_redirect, "resolve", return_value="https://destination.example/") as resolver:
            self.assertEqual(shortener.resolve(url), "https://destination.example/")
        resolver.assert_called_once_with(target)
        conn.request.assert_called_once()

    def test_mask_shield_rejects_unrelated_or_ambiguous_targets(self):
        url = "https://links.apps.mistral.run/example"
        for target in ("https://evil.example/redirect/example", "https://links.apps.mistral.run/redirect/other"):
            page = f'<script>function openSecureRoute(){{const target="{target}";window.location.href=target}}</script>'
            with self.subTest(target=target):
                self.assertIsNone(shortener.mask_shield_target(url, page))
        page = '<script>function openSecureRoute(){const target="https://links.apps.mistral.run/redirect/example";const target="https://links.apps.mistral.run/redirect/example";window.location.href=target}</script>'
        self.assertIsNone(shortener.mask_shield_target(url, page))
        self.assertIsNone(shortener.mask_shield_target("https://other.example/example", page))

    def test_mistral_go_rejection_is_reported_without_affecting_other_pages(self):
        page = '<title>Mask Shield • Error</title><h1 class="title">Access Blocked</h1>'
        url = "https://links.apps.mistral.run/go/example"
        conn = self.fake_request(200, {"Content-Type": "text/html"}, page.encode())
        with patch.object(shortener.socket, "getaddrinfo", return_value=PUBLIC), \
             patch.object(shortener, "connect_public", return_value=MagicMock()), \
             patch.object(shortener.http.client, "HTTPSConnection", return_value=conn):
            with self.assertRaisesRegex(shortener.ResolutionError, "cannot resolve this step yet"):
                shortener.resolve(url)
        self.assertFalse(shortener.mask_shield_blocked("https://other.example/go/example", page))
        self.assertFalse(shortener.mask_shield_blocked("https://links.apps.mistral.run/other", page))
        self.assertFalse(shortener.mask_shield_blocked(url, "<title>Other</title><h1>Access Blocked</h1>"))

    def test_mistral_resolver_is_preserved(self):
        url = "https://links.apps.mistral.run/redirect/example"
        with patch.object(shortener.mistral_redirect, "resolve", return_value="https://example.com/") as resolver:
            self.assertEqual(shortener.resolve(url), "https://example.com/")
            resolver.assert_called_once_with(url)


if __name__ == "__main__":
    unittest.main()
