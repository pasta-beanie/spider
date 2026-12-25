"""Regression tests for the bugs found in the J312 second look (25 Dec 2026).

The offline cases run anywhere. LocalSite serves real pages from 127.0.0.1 inside the test (loops of links, a redirect
back to a saved page, a redirect off the site, odd encodings, broken HTML, a big page, query-only twins) and drives
main() end to end; only Chrome is replaced, by a small urllib + html.parser reader. It skips when the machine refuses
to open a local port. No outside site is read.
"""
import contextlib
import http.server
import io
import json
import socket
import struct
import tempfile
import threading
import time
import unittest
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock
from urllib.parse import urljoin, urlsplit

import spider


def make_page(url, links=(), **over):
    page = {"url": url, "title": "T", "lead": [], "headings": [], "ids": {}, "images": [], "text": "",
            "links": [{"text": "t", "href": h, "kind": "link", "internal": True, "main": True} for h in links],
            "spider": {"targets": 0, "touched": 0}}
    return {**page, **over}


class MainHarness(unittest.TestCase):
    """main() with Chrome, the brain and the clock replaced; `site` maps a URL to (final URL after redirects, links)."""
    site: dict = {}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for name, kw in (("open_tab", {"return_value": (mock.Mock(), None)}), ("find_chrome", {"return_value": "/x"}),
                         ("VAR", {"new": self.home}), ("time.sleep", {}), ("shutil.which", {"return_value": None})):
            p = mock.patch(f"spider.{name}", **kw)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch("spider.scrape", side_effect=self.fake_scrape)
        self.scrape = p.start()
        self.addCleanup(p.stop)

    def fake_scrape(self, ws, url, js, opts):
        final, links = self.site[url]
        return make_page(final, links)

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = spider.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def saved(self):
        return [json.loads(p.read_text())["url"] for p in sorted((self.home / "out").glob("*.json"))]


class RedirectLoop(MainHarness):
    """Bug 1: a link that redirects to a page already saved got that page scraped and saved again."""
    site = {"https://a.org/": ("https://a.org/", ["https://a.org/old", "https://a.org/b"]),
            "https://a.org/old": ("https://a.org/", ["https://a.org/old", "https://a.org/b"]),  # /old -> /
            "https://a.org/b": ("https://a.org/b", ["https://a.org/"])}

    def test_a_redirect_back_to_a_saved_page_does_not_save_it_again(self):
        code, out, err = self.run_main("https://a.org/", "--follow", "5", "--json")
        self.assertEqual(code, 0)
        self.assertEqual([p["url"] for p in json.loads(out)], ["https://a.org/", "https://a.org/b"])
        self.assertEqual(sorted(self.saved()), ["https://a.org/", "https://a.org/b"])


class RedirectOffSite(MainHarness):
    """Bug 2: after a link redirected to another site, --follow walked that other site's links."""
    site = {"https://a.org/": ("https://a.org/", ["https://a.org/out"]),
            "https://a.org/out": ("https://b.org/", ["https://b.org/1", "https://b.org/2"]),
            "https://b.org/1": ("https://b.org/1", []), "https://b.org/2": ("https://b.org/2", [])}

    def test_follow_stays_on_the_first_pages_site(self):
        code, out, err = self.run_main("https://a.org/", "--follow", "5")
        visited = [c.args[1] for c in self.scrape.call_args_list]
        self.assertNotIn("https://b.org/1", visited)
        self.assertEqual(self.saved(), ["https://a.org/"])

    def test_a_first_page_redirect_sets_the_site(self):
        self.site = {"http://a.org/": ("https://www.a.org/", ["https://www.a.org/p"]),
                     "https://www.a.org/p": ("https://www.a.org/p", [])}
        self.run_main("http://a.org/", "--follow", "5")
        self.assertEqual(sorted(self.saved()), ["https://www.a.org/", "https://www.a.org/p"])


class SameSecondTwins(MainHarness):
    """Bug 3: two pages with the same name (they differ only in the query) saved in the same second overwrote each other."""
    site = {"https://a.org/list": ("https://a.org/list", ["https://a.org/list?page=2", "https://a.org/list?page=3"]),
            "https://a.org/list?page=2": ("https://a.org/list?page=2", []),
            "https://a.org/list?page=3": ("https://a.org/list?page=3", [])}

    def test_every_page_gets_its_own_files(self):
        with mock.patch("spider.time.strftime", return_value="20261225-120000"):
            self.run_main("https://a.org/list", "--follow", "5")
        self.assertEqual(sorted(self.saved()), sorted(self.site))
        self.assertEqual(len(list((self.home / "out").glob("*.md"))), 3)


class StopHalfway(MainHarness):
    """Bug 4: Ctrl-C part way through a --follow run exited 0, so a caller could not tell the crawl was cut short."""
    site = {"https://a.org/": ("https://a.org/", ["https://a.org/b"])}

    def fake_scrape(self, ws, url, js, opts):
        if url == "https://a.org/b":
            raise KeyboardInterrupt
        return super().fake_scrape(ws, url, js, opts)

    def test_an_interrupted_run_says_so_and_keeps_what_it_caught(self):
        code, out, err = self.run_main("https://a.org/", "--follow", "3", "--json")
        self.assertEqual(code, 130)
        self.assertIn("stopped", err)
        self.assertEqual([p["url"] for p in json.loads(out)], ["https://a.org/"])
        self.assertEqual(self.saved(), ["https://a.org/"])


class HugeReply(unittest.TestCase):
    """Bug 5: reading one big DevTools reply took time growing with the square of its size (32 MB: about 32 s)."""

    def connect(self):
        """A real WS (handshake and all) whose 'Chrome' is the other end of a socket pair; returns (ws, chrome)."""
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        b.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n\r\n")
        with mock.patch("spider.socket.create_connection", return_value=a):
            ws = spider.WS("ws://127.0.0.1:9/devtools/page/x")
        b.recv(65536)  # the handshake request
        return ws, b

    def test_a_32_mb_reply_is_read_quickly_and_whole(self):
        ws, b = self.connect()
        n = 32 << 20
        frame = bytes([0x81, 127]) + struct.pack(">Q", n) + b'"' + "é".encode() * ((n - 2) // 2) + b'"'
        threading.Thread(target=b.sendall, args=(frame,), daemon=True).start()
        t = time.monotonic()
        msg = ws._message()
        self.assertLess(time.monotonic() - t, 5)
        self.assertEqual(len(msg), 2 + (n - 2) // 2)

    def test_split_frames_and_a_ping_still_work(self):
        ws, b = self.connect()
        b.sendall(bytes([0x01, 3]) + b'{"a' + bytes([0x89, 2]) + b"hi" + bytes([0x80, 4]) + b'":1}')
        self.assertEqual(ws._message(), '{"a":1}')
        self.assertEqual(b.recv(16)[:2], bytes([0x8A, 0x82]))  # the pong went back, masked


# ---------- pages served from this Mac by the test ----------

PORT = 0
BIG = "lorem ipsum " * 200_000  # ~2.4 MB of text


def pages():
    other = f"http://localhost:{PORT}"  # same machine, another host name: another site to the spider
    return {
        "/": ("utf-8", "<title>Home</title><main><a href=/a>a</a> <a href='/b#x'>b</a> <a href=/back>back</a>"
                       f" <a href=/away>away</a> <a href=/latin>latin</a> <a href=/broken>broken</a>"
                       " <a href=/big>big</a> <a href='/list?page=1'>1</a> <a href='/list?page=2'>2</a></main>"),
        "/a": ("utf-8", "<title>A</title><a href=/>home</a><a href=/b>b</a><a href=/a>self</a>"),
        "/b": ("utf-8", "<title>B \u65e5\u672c \U0001F577</title><a href=/a>a</a><a href='/#top'>home</a>"),
        "/latin": ("iso-8859-1", "<title>caf\u00e9</title><a href=/a>a</a>"),
        "/broken": ("utf-8", "<title>Broken<a href=/a><div><p>no close <a href=/b>b<table><tr><td>x"),
        "/big": ("utf-8", f"<title>Big</title><p>{BIG}</p><a href=/a>a</a>"),
        "/list": ("utf-8", "<title>List</title><a href=/>home</a>"),
        "/elsewhere": ("utf-8", f"<title>Else</title><a href={other}/e1>e1</a><a href={other}/e2>e2</a>"),
        "/e1": ("utf-8", "<title>E1</title>"), "/e2": ("utf-8", "<title>E2</title>"),
    }


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/back":
            return self.redirect(f"http://127.0.0.1:{PORT}/")
        if path == "/away":
            return self.redirect(f"http://localhost:{PORT}/elsewhere")
        charset, body = pages().get(path, ("utf-8", None))
        if body is None:
            self.send_error(404)
            return
        data = body.encode(charset)
        self.send_response(200)
        self.send_header("Content-Type", f"text/html; charset={charset}")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, to):
        self.send_response(302)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *a):
        pass


class Reader(HTMLParser):
    """Stands in for spider.js: title, links (made absolute), text."""

    def __init__(self, base):
        super().__init__()
        self.base, self.title, self.links, self.text, self.in_title = base, "", [], [], False

    def handle_starttag(self, tag, attrs):
        if tag == "a" and dict(attrs).get("href"):
            href = urljoin(self.base, dict(attrs)["href"])
            self.links.append({"text": "", "href": href, "kind": "link", "main": True,
                               "internal": urlsplit(href).netloc == urlsplit(self.base).netloc})
        self.in_title = tag == "title"

    def handle_endtag(self, tag):
        self.in_title = False if tag == "title" else self.in_title

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        self.text.append(data)


LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy: the pages are on this Mac


def read_page(ws, url, js, opts):
    with LOCAL.open(url, timeout=10) as r:
        final, raw = r.geturl(), r.read()
        charset = r.headers.get_content_charset() or "utf-8"
    p = Reader(final)
    p.feed(raw.decode(charset))
    p.close()
    return make_page(final, title=p.title, text="".join(p.text)) | {"links": p.links}


class LocalSite(MainHarness):
    """The whole run against pages served on 127.0.0.1 by this test."""

    @classmethod
    def setUpClass(cls):
        global PORT
        try:
            cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        except PermissionError as e:
            raise unittest.SkipTest(f"this machine refuses a local port ({e})")
        PORT = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    fake_scrape = staticmethod(read_page)

    def test_a_full_follow_run(self):
        base = f"http://127.0.0.1:{PORT}"
        code, out, err = self.run_main(base + "/", "--follow", "25", "--json")
        self.assertEqual(code, 0, err)
        got = [p["url"] for p in json.loads(out)]
        self.assertEqual(len(got), len(set(got)), f"a page was saved twice: {got}")  # loops and /back
        self.assertFalse([u for u in got if "localhost" in u], "followed off the site via /away")
        self.assertIn(base + "/list?page=1", got)
        self.assertIn(base + "/list?page=2", got)
        self.assertEqual(sorted(self.saved()), sorted(got))  # every page has its own file
        titles = {p["url"]: p["title"] for p in json.loads(out)}
        self.assertEqual(titles[base + "/latin"], "caf\u00e9")
        self.assertEqual(titles[base + "/b"], "B \u65e5\u672c \U0001F577")
        self.assertIn(base + "/broken", got)
        self.assertGreater(len(json.loads(out)[got.index(base + "/big")]["text"]), 2_000_000)


if __name__ == "__main__":
    unittest.main()
