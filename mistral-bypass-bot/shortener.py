"""Resolve Mistral links and common HTTP or HTML redirects without following them."""

import http.client
import ipaddress
import re
import socket
import ssl
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit

import mistral_redirect
from mistral_redirect import ResolutionError

MAX_URL_LENGTH = 4096
MAX_PAGE_SIZE = 128 * 1024
TIMEOUT = 10
REDIRECT_CODES = {301, 302, 303, 307, 308}


def parse_url(url, *, for_fetch=False):
    if not isinstance(url, str) or not url or len(url) > MAX_URL_LENGTH:
        raise ResolutionError("Enter a valid HTTP or HTTPS link")
    if any(ord(char) <= 32 or ord(char) == 127 for char in url):
        raise ResolutionError("Links cannot contain spaces or control characters")
    try:
        parsed = urlsplit(url)
        port = parsed.port
        valid = (parsed.scheme in ("http", "https") and parsed.hostname
                 and parsed.username is None and parsed.password is None)
        if for_fetch:
            valid = valid and port in (None, 80 if parsed.scheme == "http" else 443)
            valid = valid and "%" not in parsed.hostname
        if not valid:
            raise ValueError
        parsed.hostname.encode("idna")
    except (ValueError, UnicodeError) as exc:
        raise ResolutionError("Enter a valid HTTP or HTTPS link on a standard port") from exc
    return parsed


def public_addresses(host, port):
    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ResolutionError("Could not look up the link's host") from exc
    if not addresses:
        raise ResolutionError("Could not look up the link's host")
    for family, socktype, proto, _, address in addresses:
        try:
            ip = ipaddress.ip_address(address[0])
            if getattr(ip, "ipv4_mapped", None):
                ip = ip.ipv4_mapped
        except ValueError as exc:
            raise ResolutionError("The host has an invalid network address") from exc
        if not ip.is_global:
            raise ResolutionError("The link must point to a public internet host")
    return addresses


def connect_public(addresses, host, use_tls):
    # Connect to the checked numeric address directly, preventing a second DNS lookup.
    for family, socktype, proto, _, address in addresses:
        sock = socket.socket(family, socktype, proto)
        try:
            sock.settimeout(TIMEOUT)
            sock.connect(address)
            if use_tls:
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
            return sock
        except OSError:
            sock.close()
    raise ResolutionError("Could not connect to the link's host")


def refresh_target(value):
    if not value:
        return None
    match = re.fullmatch(r'\s*\d+(?:\.\d+)?\s*;\s*url\s*=\s*(.*?)\s*', value, re.I)
    if not match:
        return None
    target = match.group(1)
    if len(target) >= 2 and target[0] == target[-1] and target[0] in "\"'":
        target = target[1:-1]
    return target or None


class RefreshParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.targets = []
        self.script = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and (attrs.get("http-equiv") or "").lower() == "refresh":
            target = refresh_target(attrs.get("content"))
            if target:
                self.targets.append(target)
        elif tag == "script" and not attrs.get("src") and (attrs.get("type") or "").lower() in ("", "text/javascript", "application/javascript"):
            self.script = []

    def handle_data(self, data):
        if self.script is not None:
            self.script.append(data)

    def handle_endtag(self, tag):
        if tag != "script" or self.script is None:
            return
        script = "".join(self.script)
        self.script = None
        # Only a single literal assignment is recognized; arbitrary scripts never run.
        match = re.fullmatch(r'''\s*(?:window\.)?location(?:\.href)?\s*=\s*(["'])([^"'\\\r\n]+)\1\s*;?\s*''', script)
        if match:
            self.targets.append(match.group(2))


class MaskShieldParser(HTMLParser):
    """Read the fixed launch script without executing page JavaScript."""

    def __init__(self):
        super().__init__()
        self.script = None
        self.targets = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and not attrs.get("src") and (attrs.get("type") or "").lower() in ("", "text/javascript", "application/javascript"):
            self.script = []

    def handle_data(self, data):
        if self.script is not None:
            self.script.append(data)

    def handle_endtag(self, tag):
        if tag != "script" or self.script is None:
            return
        script = "".join(self.script)
        self.script = None
        if not (re.search(r"\bfunction\s+openSecureRoute\s*\(", script)
                and re.search(r"\bwindow\.location\.href\s*=\s*target\b", script)):
            return
        self.targets.extend(match[1] for match in re.findall(
            r'''\bconst\s+target\s*=\s*(["'])([^"'\\\r\n]+)\1\s*;''', script
        ))


class MaskShieldErrorParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.current = None
        self.text = {"title": [], "h1": []}

    def handle_starttag(self, tag, attrs):
        if tag in self.text:
            self.current = tag

    def handle_data(self, data):
        if self.current:
            self.text[self.current].append(data)

    def handle_endtag(self, tag):
        if tag == self.current:
            self.current = None


def mask_shield_blocked(source, page):
    parsed = urlsplit(source)
    if (parsed.scheme != "https" or parsed.hostname != mistral_redirect.HOST
            or not re.fullmatch(r"/go/[A-Za-z0-9_-]{1,256}", parsed.path)):
        return False
    parser = MaskShieldErrorParser()
    parser.feed(page)
    return ("".join(parser.text["title"]).strip() == "Mask Shield • Error"
            and "".join(parser.text["h1"]).strip() == "Access Blocked")


def mask_shield_target(source, page):
    parsed = urlsplit(source)
    slug = re.fullmatch(r"/([A-Za-z0-9_-]{1,256})", parsed.path)
    if (parsed.scheme != "https" or parsed.hostname != mistral_redirect.HOST
            or parsed.port not in (None, 443) or parsed.query or parsed.fragment or not slug):
        return None
    parser = MaskShieldParser()
    parser.feed(page)
    expected = f"https://{mistral_redirect.HOST}/redirect/{slug.group(1)}"
    return expected if parser.targets == [expected] else None


def destination_url(source, target):
    if not target or any(ord(char) <= 32 or ord(char) == 127 for char in target):
        raise ResolutionError("The redirect destination is invalid")
    destination = urljoin(source, target)
    parse_url(destination)
    if destination == source:
        raise ResolutionError("The link redirects to itself")
    return destination


def generic_resolve(url):
    parsed = parse_url(url, for_fetch=True)
    host = parsed.hostname
    port = 443 if parsed.scheme == "https" else 80
    addresses = public_addresses(host, port)
    connection_type = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = connection_type(host, port, timeout=TIMEOUT)
    try:
        conn.sock = connect_public(addresses, host, parsed.scheme == "https")
        path = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
        if parsed.query:
            path += "?" + quote(parsed.query, safe="/%?:@!$&'()*+,;=-._~")
        conn.request("GET", path, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/html,*/*;q=0.8", "Connection": "close"})
        response = conn.getresponse()
        if response.status in REDIRECT_CODES:
            return destination_url(url, response.getheader("Location"))
        if response.status != 200:
            raise ResolutionError(f"The site returned HTTP {response.status}")
        target = refresh_target(response.getheader("Refresh"))
        if target:
            return destination_url(url, target)
        content_type = response.getheader("Content-Type", "").lower()
        if "text/html" not in content_type and "application/xhtml+xml" not in content_type:
            raise ResolutionError("No automatic redirect found on this link")
        page = response.read(MAX_PAGE_SIZE + 1)
        if len(page) > MAX_PAGE_SIZE:
            raise ResolutionError("The page is too large to analyze")
        page = page.decode("utf-8", errors="replace")
        if mask_shield_blocked(url, page):
            raise ResolutionError("Mistral rejected this /go/ link. Please send a fresh original link from before the /go/ step.")
        target = mask_shield_target(url, page)
        if target:
            return mistral_redirect.resolve(target)
        parser = RefreshParser()
        parser.feed(page)
        if len(parser.targets) == 1:
            return destination_url(url, parser.targets[0])
        raise ResolutionError("No supported automatic redirect found; this site may need its own method")
    except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
        raise ResolutionError("Could not retrieve the link") from exc
    finally:
        conn.close()


def resolve(url):
    parsed = parse_url(url, for_fetch=True)
    if parsed.hostname == mistral_redirect.HOST and parsed.path.startswith("/redirect/"):
        return mistral_redirect.resolve(url)
    return generic_resolve(url)
