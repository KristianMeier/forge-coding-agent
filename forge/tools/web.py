"""fetch_url: read a web page as text. Optional and off by default (``--web``).

The request runs on the host, not in the sandbox (the sandbox has no network),
so the tool guards against being used to reach the user's own network: only
http(s), no credentials in the URL, and every host - including every redirect
target - must resolve to public addresses only (no localhost, private ranges,
link-local such as cloud metadata at 169.254.169.254). The policy layer asks
the user before every fetch, in every mode.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import urllib.error
import urllib.request
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.parse import urlsplit

from .base import Permission, Tool, ToolContext, ToolError, cap_output, obj_schema

MAX_BYTES = 2_000_000
MAX_CHARS = 40_000
TIMEOUT = 20
USER_AGENT = "forge-coding-agent/0.1"

Resolver = Callable[[str], list[str]]


def resolve_host(host: str) -> list[str]:
    try:
        return sorted({info[4][0] for info in socket.getaddrinfo(host, None)})
    except socket.gaierror as e:
        raise ToolError(f"cannot resolve host '{host}': {e}") from None


def check_url(url: str, resolver: Resolver = resolve_host) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise ToolError("only http:// and https:// URLs can be fetched")
    if parts.username or parts.password:
        raise ToolError("URLs with credentials are refused")
    host = parts.hostname
    if not host:
        raise ToolError("the URL has no host")
    for addr in resolver(host):
        ip = ipaddress.ip_address(addr.split("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise ToolError(f"'{host}' resolves to a non-public address ({ip}); refused")


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, resolver: Resolver) -> None:
        self.resolver = resolver

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        check_url(newurl, self.resolver)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "template"}
    BLOCK = {"p", "div", "br", "li", "tr", "section", "article", "header", "footer", "pre", "table",
             "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0
        self.href: str | None = None

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n")
            if tag.startswith("h") and len(tag) == 2:
                self.out.append("#" * int(tag[1]) + " ")
        elif tag == "a":
            self.href = dict(attrs).get("href")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK:
            self.out.append("\n")
        elif tag == "a" and self.href:
            if self.href.startswith("http"):
                self.out.append(f" ({self.href})")
            self.href = None

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(html: str) -> str:
    p = _TextExtractor()
    p.feed(html)
    text = "".join(p.out)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


class FetchUrl(Tool):
    name = "fetch_url"
    description = (
        "Fetch a public web page (docs, an issue, a changelog) and return it as plain text. "
        "Only http(s); private and local addresses are refused. Each fetch needs the user's approval."
    )
    input_schema = obj_schema({"url": {"type": "string", "description": "Full http(s) URL"}}, ["url"])
    permission = Permission.EXEC  # leaves the machine: never a silent read
    network = True

    def __init__(self, resolver: Resolver = resolve_host, opener: Any = None) -> None:
        self.resolver = resolver
        self.opener = opener or urllib.request.build_opener(_CheckedRedirects(resolver))

    def describe_call(self, args: dict[str, Any]) -> str:
        return f"fetch_url {args.get('url')}"

    def execute(self, args: dict[str, Any], ctx: ToolContext) -> str:
        url = args["url"].strip()
        check_url(url, self.resolver)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html, text/*;q=0.9"})
        try:
            with self.opener.open(req, timeout=TIMEOUT) as resp:
                ctype = resp.headers.get("Content-Type", "")
                data = resp.read(MAX_BYTES + 1)
                final = resp.geturl()
        except urllib.error.HTTPError as e:
            raise ToolError(f"HTTP {e.code} from {url}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            reason = getattr(e, "reason", e)
            if isinstance(reason, ToolError):
                raise reason from None
            raise ToolError(f"could not fetch {url}: {reason}") from None
        if not (ctype.startswith("text/") or "json" in ctype or "xml" in ctype or not ctype):
            raise ToolError(f"{url} is {ctype}, not text")
        truncated = len(data) > MAX_BYTES
        charset = re.search(r"charset=([\w-]+)", ctype)
        text = data[:MAX_BYTES].decode(charset.group(1) if charset else "utf-8", errors="replace")
        if "html" in ctype or text.lstrip()[:15].lower().startswith(("<!doctype html", "<html")):
            text = html_to_text(text)
        header = f"{final}" + (" (redirected)" if final != url else "") + (" [first 2 MB]" if truncated else "")
        return cap_output(f"{header}\n\n{text}", MAX_CHARS)
