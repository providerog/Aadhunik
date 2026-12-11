"""Resolve the verification step on links.apps.mistral.run."""

import argparse
from hashlib import sha256
from html.parser import HTMLParser
from http.cookiejar import CookieJar
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, Request, build_opener


HOST = "links.apps.mistral.run"
MAX_PAGE_SIZE = 128 * 1024
MAX_ATTEMPTS = 2_000_000


class ResolutionError(Exception):
    """The link could not be resolved."""


class VerificationForm(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_form = False
        self.found_form = False
        self.fields = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form" and attrs.get("id") == "verify-form":
            if self.found_form or attrs.get("method", "").upper() != "POST" or attrs.get("action") != "/verify":
                raise ResolutionError("Unexpected verification form")
            self.found_form = self.in_form = True
        elif self.in_form and tag == "input" and attrs.get("name") in {"data", "challenge"}:
            name = attrs["name"]
            if name in self.fields:
                raise ResolutionError("Duplicate verification field")
            self.fields[name] = attrs.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.in_form = False


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_url(url):
    try:
        parsed = urlsplit(url)
        valid = (parsed.scheme == "https" and parsed.hostname == HOST
                 and parsed.port in (None, 443) and parsed.username is None
                 and parsed.password is None and not parsed.query and not parsed.fragment)
    except ValueError:
        valid = False
    if not valid or not re.fullmatch(r"/redirect/[A-Za-z0-9_-]{1,256}", parsed.path):
        raise ResolutionError("Expected an HTTPS links.apps.mistral.run/redirect/ URL")
    return parsed.path.rsplit("/", 1)[1]


def parse_challenge(page, slug):
    form = VerificationForm()
    form.feed(page)
    challenge = form.fields.get("challenge", "")
    if not form.found_form or form.fields.get("data") != slug or not 1 <= len(challenge) <= 512:
        raise ResolutionError("Unexpected verification fields")
    match = re.search(r'''\bconst\s+difficulty\s*=\s*['"]([0-9a-f]{1,4})['"]\s*;''', page)
    if not match:
        raise ResolutionError("Unsupported verification difficulty")
    return challenge, match.group(1)


def solve(challenge, slug, difficulty):
    deadline = time.monotonic() + 10
    for answer in range(MAX_ATTEMPTS):
        digest = sha256(f"{challenge}:{answer}:{slug}".encode()).hexdigest()
        if digest.startswith(difficulty):
            return answer
        if answer % 4096 == 0 and time.monotonic() > deadline:
            break
    raise ResolutionError("Verification challenge exceeded the work limit")


def resolve(url):
    """Return the next URL without visiting it. Only the Mistral step is handled."""
    slug = validate_url(url)
    opener = build_opener(HTTPCookieProcessor(CookieJar()), NoRedirect())
    try:
        with opener.open(Request(f"https://{HOST}/redirect/{slug}"), timeout=15) as response:
            page = response.read(MAX_PAGE_SIZE + 1)
        if len(page) > MAX_PAGE_SIZE:
            raise ResolutionError("Verification page is too large")
        challenge, difficulty = parse_challenge(page.decode("utf-8"), slug)
        answer = solve(challenge, slug, difficulty)
        payload = urlencode({"data": slug, "challenge": challenge, "answer": answer}).encode()
        try:
            response = opener.open(Request(f"https://{HOST}/verify", data=payload), timeout=15)
        except HTTPError as response:
            if response.code not in (301, 302, 303, 307, 308):
                raise ResolutionError(f"Verification failed (HTTP {response.code})") from response
            location = response.headers.get("Location")
            response.close()
        else:
            response.close()
            raise ResolutionError("Verification did not return a redirect")
    except (URLError, TimeoutError, UnicodeError) as exc:
        raise ResolutionError("Could not retrieve the verification page") from exc
    if not location:
        raise ResolutionError("Verification returned an empty redirect")
    try:
        destination = urljoin(f"https://{HOST}/verify", location)
        parsed = urlsplit(destination)
        valid = (parsed.scheme in ("http", "https") and parsed.hostname
                 and parsed.username is None and parsed.password is None)
    except ValueError:
        valid = False
    if not valid:
        raise ResolutionError("Verification returned an unsupported destination")
    return destination


def main():
    parser = argparse.ArgumentParser(description="Resolve a Mistral verification link to its next destination.")
    parser.add_argument("url")
    args = parser.parse_args()
    try:
        print(resolve(args.url))
    except ResolutionError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
