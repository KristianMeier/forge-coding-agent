"""fetch_url: off by default, always asks, refuses local/private addresses. No real network is used."""

from __future__ import annotations

import urllib.error
import urllib.request
from email.message import Message as Headers

import pytest

from forge.sandbox.policy import Mode, Policy
from forge.tools import ToolError, default_tools
from forge.tools.web import FetchUrl, _CheckedRedirects, check_url, html_to_text

PUBLIC = "93.184.215.14"


def resolver(table):
    return lambda host: table[host]


class FakeResponse:
    def __init__(self, body: bytes, ctype="text/html; charset=utf-8", url="https://docs.example.com/page"):
        self.body, self.url = body, url
        self.headers = Headers()
        self.headers["Content-Type"] = ctype

    def read(self, n=-1):
        return self.body[:n] if n >= 0 else self.body

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.requests = response, error, []

    def open(self, req, timeout=None):
        self.requests.append(req)
        if self.error:
            raise self.error
        return self.response


def tool(response=None, error=None, table=None):
    return FetchUrl(resolver=resolver(table or {"docs.example.com": [PUBLIC]}),
                    opener=FakeOpener(response, error))


# -- URL checks ----------------------------------------------------------------

@pytest.mark.parametrize("addr", ["127.0.0.1", "10.1.2.3", "192.168.1.10", "172.16.0.5", "169.254.169.254",
                                  "::1", "fe80::1", "fc00::1", "0.0.0.0", "100.64.0.1"])
def test_non_public_addresses_are_refused(addr):
    with pytest.raises(ToolError, match="non-public"):
        check_url("http://target.test/x", resolver({"target.test": [addr]}))


def test_one_private_address_among_public_ones_is_enough_to_refuse():
    with pytest.raises(ToolError):
        check_url("https://mixed.test/", resolver({"mixed.test": [PUBLIC, "10.0.0.1"]}))


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/x", "gopher://x", "javascript:alert(1)"])
def test_only_http_and_https(url):
    with pytest.raises(ToolError, match="only http"):
        check_url(url, resolver({}))


def test_credentials_in_url_are_refused():
    with pytest.raises(ToolError, match="credentials"):
        check_url("https://user:pw@docs.example.com/", resolver({"docs.example.com": [PUBLIC]}))


def test_public_url_passes():
    check_url("https://docs.example.com/page?q=1", resolver({"docs.example.com": [PUBLIC]}))


def test_redirect_to_private_address_is_refused():
    handler = _CheckedRedirects(resolver({"docs.example.com": [PUBLIC], "evil.test": ["169.254.169.254"]}))
    req = urllib.request.Request("https://docs.example.com/")
    with pytest.raises(ToolError, match="non-public"):
        handler.redirect_request(req, None, 302, "Found", {}, "http://evil.test/latest/meta-data/")


# -- fetching ---------------------------------------------------------------------

def test_html_page_becomes_text(ctx):
    html = (b"<html><head><title>t</title><style>p{}</style></head><body><script>steal()</script>"
            b"<h1>Changelog</h1><p>Version 2.0 removes <a href='https://x.example/old'>old API</a>.</p>"
            b"<p>&lt;tags&gt; are escaped</p></body></html>")
    out = tool(FakeResponse(html)).execute({"url": "https://docs.example.com/page"}, ctx)
    assert "# Changelog" in out and "Version 2.0 removes old API (https://x.example/old)." in out
    assert "steal()" not in out and "p{}" not in out and "<tags> are escaped" in out


def test_plain_text_and_json_pass_through(ctx):
    out = tool(FakeResponse(b'{"a": 1}', ctype="application/json")).execute(
        {"url": "https://docs.example.com/page"}, ctx)
    assert '{"a": 1}' in out


def test_binary_content_is_refused(ctx):
    with pytest.raises(ToolError, match="not text"):
        tool(FakeResponse(b"\x89PNG", ctype="image/png")).execute({"url": "https://docs.example.com/page"}, ctx)


def test_http_error_becomes_tool_error(ctx):
    err = urllib.error.HTTPError("https://docs.example.com/page", 404, "Not Found", Headers(), None)
    with pytest.raises(ToolError, match="HTTP 404"):
        tool(error=err).execute({"url": "https://docs.example.com/page"}, ctx)


def test_private_host_is_never_requested(ctx):
    t = tool(FakeResponse(b"secret"), table={"intranet.test": ["10.0.0.7"]})
    with pytest.raises(ToolError):
        t.execute({"url": "http://intranet.test/"}, ctx)
    assert t.opener.requests == []


def test_html_to_text_collapses_whitespace():
    assert html_to_text("<p>a   b</p>\n\n\n<p>c</p>") == "a b\n\nc"


# -- off by default, always asks ------------------------------------------------------

def test_fetch_url_is_off_by_default():
    assert "fetch_url" not in {t.name for t in default_tools()}
    assert "fetch_url" in {t.name for t in default_tools(web=True)}


@pytest.mark.parametrize("mode", list(Mode))
def test_fetch_url_always_asks(mode, repo):
    v = Policy(mode=mode).evaluate(FetchUrl(), {"url": "https://docs.example.com/"}, repo)
    assert v.action == "ask" and "network" in v.reason
