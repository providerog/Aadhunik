import io
import unittest
from email.message import Message
from hashlib import sha256
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs

import mistral_redirect as resolver


URL = "https://links.apps.mistral.run/redirect/test123"


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class FakeOpener:
    def __init__(self, location="https://example.com/next"):
        self.calls = []
        self.location = location

    def open(self, request, timeout):
        self.calls.append(request)
        if len(self.calls) == 1:
            return FakeResponse(b'''<form id="verify-form" method="POST" action="/verify">
                <input name="data" value="test123">
                <input name="challenge" value="abc">
                </form><script>const difficulty = "00";</script>''')
        fields = parse_qs(request.data.decode())
        proof = f"{fields['challenge'][0]}:{fields['answer'][0]}:{fields['data'][0]}"
        assert sha256(proof.encode()).hexdigest().startswith("00")
        headers = Message()
        headers["Location"] = self.location
        raise HTTPError(request.full_url, 302, "Found", headers, io.BytesIO())


class MistralRedirectTests(unittest.TestCase):
    def test_resolves_without_following_destination(self):
        opener = FakeOpener()
        with patch.object(resolver, "build_opener", return_value=opener):
            self.assertEqual(resolver.resolve(URL), "https://example.com/next")
        self.assertEqual([r.full_url for r in opener.calls], [URL, "https://links.apps.mistral.run/verify"])

    def test_rejects_invalid_input_urls(self):
        for url in ("https://links.apps.mistral.run.evil.test/redirect/test123",
                    "https://links.apps.mistral.run@evil.test/redirect/test123",
                    "http://links.apps.mistral.run/redirect/test123",
                    URL + "?x=1", "https://links.apps.mistral.run:444/redirect/test123"):
            with self.subTest(url=url), self.assertRaises(resolver.ResolutionError):
                resolver.resolve(url)

    def test_rejects_unexpected_fields_and_difficulty(self):
        for page in (
            '<form id="verify-form" method="POST" action="/verify"><input name="data" value="other"><input name="challenge" value="abc"></form><script>const difficulty = "00";</script>',
            '<form id="verify-form" method="POST" action="https://evil.test/"><input name="data" value="test123"><input name="challenge" value="abc"></form><script>const difficulty = "00";</script>',
            '<form id="verify-form" method="POST" action="/verify"><input name="data" value="test123"><input name="challenge" value="abc"></form><script>const difficulty = "00000";</script>',
        ):
            with self.subTest(page=page), self.assertRaises(resolver.ResolutionError):
                resolver.parse_challenge(page, "test123")

    def test_rejects_non_http_destination(self):
        for destination in ("javascript:alert(1)", "http://[invalid", "https://@example.com"):
            with self.subTest(destination=destination):
                with patch.object(resolver, "build_opener", return_value=FakeOpener(destination)):
                    with self.assertRaises(resolver.ResolutionError):
                        resolver.resolve(URL)


if __name__ == "__main__":
    unittest.main()
