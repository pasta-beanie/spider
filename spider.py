#!/usr/bin/env python3
"""spider: scrape a page with a spider that walks it in Chrome.

  spider URL                 open Chrome, let the spider crawl the page, save what it caught
  spider URL --follow 5      then walk up to 5 more pages linked from its main content (same site, 25 at most)
  spider URL --time 20       seconds the spider gets per page (default 45)
  spider URL --quick         no window, no creature: headless Chrome, same data, a second or two
  spider URL --json          print the full JSON instead of the summary
  spider URL --close         quit the spider's Chrome when done (--quick always does)
  spider URL --no-brain      don't send the page to `brain`

Each page is saved as JSON in out/ beside this script: title, headings, every link (with its kind:
link, doi, pmid, pmc, arxiv, isbn, issn, bibcode, hdl, oclc, s2cid, email), the identifiers on their own,
images and the page text. The summary on screen ends with the file paths.

Each page is also written as markdown beside the JSON. If a `brain` command is on the PATH
(a personal notes tool, optional), a digest of the page is piped to `brain capture`; a page
already sent once is not sent again.

The window is a separate Chrome with its own profile (profile/ beside this script), driven over
the DevTools port on localhost. Your own Chrome, tabs and logins are never touched. A link is
caught when one of the spider's feet lands on it; what it has not reached when the time is up
is swept in at once, so the data is always the whole page.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urldefrag, urlsplit

HERE = Path(__file__).resolve().parent
VAR = Path(os.environ.get("SPIDER_HOME") or HERE)
MAX_FOLLOW = 25


class WS:
    """Just enough WebSocket to talk to Chrome's DevTools port."""

    def __init__(self, url: str):
        u = urlsplit(url)
        self.s = socket.create_connection((u.hostname, u.port), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\n"
                        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        self.buf = bytearray()  # grows in place: a big page's reply must not be copied on every read
        while b"\r\n\r\n" not in self.buf:
            self._more()
        head, rest = self.buf.split(b"\r\n\r\n", 1)
        self.buf = bytearray(rest)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise OSError("Chrome refused the DevTools connection")
        self.n = 0

    def _more(self):
        chunk = self.s.recv(65536)
        if not chunk:
            raise OSError("Chrome closed the connection (was the tab or window closed?)")
        self.buf += chunk

    def _take(self, n: int) -> bytes:
        while len(self.buf) < n:
            self._more()
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def _frame(self, op: int, data: bytes):
        n = len(data)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else
                                     bytes([0xFE]) + struct.pack(">H", n) if n < 65536 else
                                     bytes([0xFF]) + struct.pack(">Q", n))
        mask = os.urandom(4)
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _message(self) -> str:
        parts = []
        while True:
            b0, b1 = self._take(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._take(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._take(8))[0]
            data = self._take(n)
            op = b0 & 0x0F
            if op == 8:
                raise OSError("Chrome closed the connection (was the tab or window closed?)")
            if op == 9:
                self._frame(10, data)
                continue
            if op in (0, 1):
                parts.append(data)
                if b0 & 0x80:
                    return b"".join(parts).decode()

    def call(self, method: str, params: dict | None = None, timeout: float = 30) -> dict:
        self.n += 1
        self._frame(1, json.dumps({"id": self.n, "method": method, "params": params or {}}).encode())
        self.s.settimeout(timeout)
        while True:
            msg = json.loads(self._message())
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise RuntimeError(msg["error"].get("message", "DevTools error"))
                return msg["result"]


def find_chrome() -> str | None:
    """Chrome or Chromium: $CHROME, then the usual places."""
    places = [os.environ.get("CHROME"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              "/Applications/Chromium.app/Contents/MacOS/Chromium",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe"]
    places += [shutil.which(n) for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")]
    return next((p for p in places if p and Path(p).exists()), None)


def http(port: int, path: str, method: str = "GET"):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method)
    with urllib.request.urlopen(req, timeout=2) as r:
        return json.loads(r.read())


def live_port(profile: Path) -> int | None:
    """The DevTools port of a Chrome already running on this profile, if there is one."""
    try:
        port = int((profile / "DevToolsActivePort").read_text().split()[0])
        http(port, "/json/version")
        return port
    except (OSError, ValueError, IndexError):
        return None


def open_tab(chrome: str, profile: Path, headless: bool):
    """(websocket to a blank tab, the Chrome process if this call started one)."""
    port, proc = live_port(profile), None
    if port:
        tab = http(port, "/json/new?about:blank", "PUT")
    else:
        (profile / "DevToolsActivePort").unlink(missing_ok=True)
        profile.mkdir(parents=True, exist_ok=True)
        cmd = [chrome, f"--user-data-dir={profile}", "--remote-debugging-port=0", "--no-first-run",
               "--no-default-browser-check", "--disable-search-engine-choice-screen",
               "--hide-crash-restore-bubble", "--window-size=1280,900"]
        if headless:
            cmd.append("--headless=new")
        proc = subprocess.Popen(cmd + ["about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
        deadline = time.time() + 20
        while not (port := live_port(profile)):
            if time.time() > deadline:
                raise OSError("Chrome did not start its DevTools port within 20 seconds")
            time.sleep(0.2)
        tab = next(t for t in http(port, "/json/list") if t["type"] == "page")
    return WS(tab["webSocketDebuggerUrl"]), proc


def evaluate(ws: WS, expr: str, timeout: float = 30):
    r = ws.call("Runtime.evaluate", {"expression": expr, "awaitPromise": True, "returnByValue": True}, timeout)
    if "exceptionDetails" in r:
        d = r["exceptionDetails"]
        raise RuntimeError(d.get("exception", {}).get("description") or d.get("text", "page script failed"))
    return r["result"].get("value")


def scrape(ws: WS, url: str, js: str, opts: dict) -> dict:
    nav = ws.call("Page.navigate", {"url": url})
    if nav.get("errorText"):
        raise RuntimeError(f"could not load {url}: {nav['errorText']}")
    deadline = time.time() + 30
    while time.time() < deadline:
        time.sleep(0.3)
        try:
            if evaluate(ws, "location.href !== 'about:blank' && document.readyState") == "complete":
                break
        except RuntimeError:
            pass  # the page is mid-navigation
    time.sleep(0.5)
    return evaluate(ws, f"{js}({json.dumps(opts)})", timeout=opts["time"] + 30)


def pick_follow(page: dict, seen: set[str], queue: list[str], host: str | None = None) -> None:
    """Add the same-site links from the page's main content that haven't been visited or queued, in page order.
    The site is `host` (the run's first page) when given, so a page reached through a redirect can't move it."""
    host = host or urlsplit(page["url"]).netloc
    for link in page["links"]:
        try:
            u = urldefrag(link["href"])[0]
            parts = urlsplit(u)
        except ValueError:
            continue  # a malformed link on the page must not stop the run
        if (link["kind"] == "link" and link.get("main", True) and parts.scheme in ("http", "https")
                and parts.netloc == host and u not in seen):
            seen.add(u)
            queue.append(u)


def slug(url: str) -> str:
    u = urlsplit(url)
    return re.sub(r"[^a-zA-Z0-9]+", "-", u.netloc + u.path).strip("-")[:80] or "page"


def to_markdown(page: dict) -> str:
    """The whole page as markdown: source, identifiers, outline, text, outside links."""
    out = [f"# {page['title'] or page['url']}", "", f"Source: <{page['url']}>", f"Scraped: {page.get('fetched_at', '')[:10]}", ""]
    if page["ids"]:
        out.append("## Identifiers")
        out += [f"- {k}: {', '.join(v)}" for k, v in sorted(page["ids"].items())] + [""]
    if page["headings"]:
        out.append("## Outline")
        out += [f"{'  ' * (h['level'] - 1)}- {h['text']}" for h in page["headings"]] + [""]
    out += ["## Text", "", page["text"].strip(), ""]
    outside = [l for l in page["links"] if l["kind"] == "link" and not l.get("internal") and l["text"]]
    if outside:
        out.append("## Outside links")
        out += [f"- [{l['text'].replace('[', '(').replace(']', ')')}](<{l['href']}>)" for l in outside] + [""]
    return "\n".join(out)


def digest(page: dict, md: Path) -> str:
    """What the brain gets: enough to find and judge the page, and where the rest is."""
    lead = page.get("lead") or [page["text"].strip()[:1200]]
    out = [f"{page['title'] or page['url']}", "", f"Source: {page['url']}",
           f"Scraped by spider on {page.get('fetched_at', '')[:10]}. This is the page's own text, not a judgement of it.", ""]
    out += [p + "\n" for p in lead]
    sections = [h["text"] for h in page["headings"] if h["level"] == 2]
    if sections:
        out += ["Sections: " + "; ".join(sections), ""]
    for k, v in sorted(page["ids"].items()):
        more = f" (and {len(v) - 30} more)" if len(v) > 30 else ""
        out.append(f"{k}: {', '.join(v[:30])}{more}")
    out += ["", f"Full page as markdown: {md}"]
    return "\n".join(out)


def to_brain(page: dict, md: Path) -> tuple[bool, str]:
    """Pipe the digest to `brain capture`, if there is a brain. (sent?, a line saying what happened); never raises."""
    if not shutil.which("brain"):
        return False, ""
    try:
        r = subprocess.run(["brain", "capture", "-t", "source", "--by", "agent/spider"], input=digest(page, md),
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"brain: not sent ({e})"
    if r.returncode:
        return False, f"brain: not sent ({r.stderr.strip()[:200]})"
    return True, f"brain: {r.stdout.split()[0] if r.stdout.split() else 'captured'}"


def was_sent(out: Path, name: str, url: str) -> bool:
    """Whether this page (its URL without any #fragment) already reached the brain on an earlier run. Only a save that recorded a failed
    capture (brain_sent False) does not count; pages saved before brain_sent was recorded, and pages saved
    with no capture attempted (brain_sent None), count as sent, as they always did."""
    for p in out.glob(f"{name}-*.json"):
        try:
            saved = json.loads(p.read_text())
        except (OSError, ValueError):
            continue  # an unreadable, truncated or corrupt save must not stop the run
        if isinstance(saved, dict) and urldefrag(str(saved.get("url")))[0] == urldefrag(url)[0] and saved.get("brain_sent", True) is not False:
            return True
    return False


def summary(page: dict, path: Path) -> str:
    s = page["spider"]
    lines = [f"{page['title'] or page['url']}", f"  {page['url']}",
             f"  {len(page['links'])} links, {len(page['headings'])} headings, {len(page['images'])} images, "
             f"{len(page['text']):,} characters of text"]
    if page["ids"]:
        lines.append("  " + ", ".join(f"{len(v)} {k}" for k, v in sorted(page["ids"].items())))
    if s["targets"]:
        lines.append(f"  the spider's feet caught {s['touched']} of {s['targets']} things on the page; the rest was swept in")
    lines.append(f"  saved: {path}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="spider", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url")
    ap.add_argument("--follow", type=int, default=0, metavar="N")
    ap.add_argument("--time", type=float, default=45, metavar="SECONDS")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--close", action="store_true")
    ap.add_argument("--no-brain", action="store_true")
    a = ap.parse_args(argv)

    chrome = find_chrome()
    if not chrome:
        print("spider: can't find Chrome or Chromium; set CHROME to its path", file=sys.stderr)
        return 1
    url = a.url if re.match(r"^[a-z]+://", a.url, re.I) else "https://" + a.url
    try:
        scheme = urlsplit(url).scheme
    except ValueError as e:
        print(f"spider: not a valid URL: {url} ({e})", file=sys.stderr)
        return 1
    if scheme not in ("http", "https"):
        print("spider: only http and https pages", file=sys.stderr)
        return 1
    follow = min(max(a.follow, 0), MAX_FOLLOW)
    js = (HERE / "spider.js").read_text()
    opts = {"quick": a.quick, "time": max(3.0, a.time)}
    profile = Path(tempfile.mkdtemp(prefix="spider-")) if a.quick else VAR / "profile"
    out = VAR / "out"
    out.mkdir(parents=True, exist_ok=True)

    proc, pages, stopped = None, [], False
    try:
        ws, proc = open_tab(chrome, profile, headless=a.quick)
        ws.call("Page.enable")
        if not a.quick:
            ws.call("Page.bringToFront")
        seen, queue = {urldefrag(url)[0]}, [url]
        saved, site = set(), None  # pages saved this run (where they landed); the first page's host
        while queue and len(pages) <= follow:
            target = queue.pop(0)
            try:
                page = scrape(ws, target, js, opts)
            except RuntimeError as e:
                print(f"spider: {e}", file=sys.stderr)
                continue
            landed = urldefrag(page["url"])[0]
            seen.add(landed)
            if landed in saved:
                print(f"spider: {target} led back to {landed}, already saved", file=sys.stderr)
                continue
            if site is not None and urlsplit(landed).netloc != site:
                print(f"spider: {target} led off the site to {landed}, not saved", file=sys.stderr)
                continue
            site = site or urlsplit(landed).netloc
            saved.add(landed)
            page["fetched_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            name = slug(page["url"])
            stamp = time.strftime('%Y%m%d-%H%M%S')
            path, n = out / f"{name}-{stamp}.json", 1
            while path.exists() or path.with_suffix(".md").exists():  # a twin (same name, same second)
                n += 1
                path = out / f"{name}-{stamp}-{n}.json"
            md = path.with_suffix(".md")
            md.write_text(to_markdown(page))
            page["brain_sent"], note = None, ""  # None: no capture attempted (--no-brain, or no brain on PATH)
            if not a.no_brain and shutil.which("brain"):
                if was_sent(out, name, page["url"]):
                    page["brain_sent"], note = True, "brain: sent on an earlier run, not sent again"
                else:
                    # Save as not-sent before the capture, so the page is on disk if the run dies mid-capture.
                    page["brain_sent"] = False
                    path.write_text(json.dumps(page, indent=1, ensure_ascii=False))
                    page["brain_sent"], note = to_brain(page, md)
            path.write_text(json.dumps(page, indent=1, ensure_ascii=False))
            pages.append(page)
            if not a.json:
                print(summary(page, path) + f"\n         {md}" + (f"\n  {note}" if note else ""), flush=True)
            elif note:
                print(f"spider: {note}", file=sys.stderr)
            pick_follow(page, seen, queue, site)
            if a.quick and queue:
                time.sleep(1)  # headless is fast; don't hammer the site
    except (OSError, RuntimeError) as e:
        print(f"spider: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("spider: stopped", file=sys.stderr)
        stopped = True
    finally:
        if proc and (a.quick or a.close):
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
        if a.quick:
            shutil.rmtree(profile, ignore_errors=True)
    if a.json:
        print(json.dumps(pages if follow else pages[0] if pages else None, indent=1, ensure_ascii=False))
    if stopped:
        return 130  # cut short: what was caught is saved (and printed with --json), but the run did not finish
    return 0 if pages else 1


if __name__ == "__main__":
    sys.exit(main())
