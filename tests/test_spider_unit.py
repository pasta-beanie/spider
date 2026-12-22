"""Offline edge cases for spider.py: no Chrome, no sockets, no HTTP, no brain."""
import contextlib
import io
import json
import tempfile
import unittest

from pathlib import Path
from unittest import mock

import spider


def make_page(url="https://a.org/x", **over):
    page = {"url": url, "title": "X", "fetched_at": "2026-12-12T22:00:00", "lead": [], "headings": [], "ids": {},
            "images": [], "text": "", "links": [], "spider": {"targets": 0, "touched": 0}}
    return {**page, **over}


def link(href, **over):
    return {"text": "t", "href": href, "kind": "link", "internal": True, **over}


class Slug(unittest.TestCase):
    def test_query_and_fragment_are_left_out(self):
        for tail in ("", "?q=1&b=2", "#top", "?q=1#top"):
            self.assertEqual(spider.slug("https://a.org/x" + tail), "a-org-x")

    def test_trailing_slash_gives_the_same_name(self):
        self.assertEqual(spider.slug("https://a.org/x/"), spider.slug("https://a.org/x"))
        self.assertEqual(spider.slug("https://a.org/"), spider.slug("https://a.org"))

    def test_unicode_becomes_a_safe_file_name(self):
        self.assertEqual(spider.slug("https://a.org/caf\u00e9/men\u00fc"), "a-org-caf-men")
        self.assertEqual(spider.slug("https://\u4f8b\u3048/\u65e5\u672c"), "page")

    def test_empty_url_still_gets_a_name(self):
        self.assertEqual(spider.slug(""), "page")

    def test_very_long_url_is_capped(self):
        s = spider.slug("https://a.org/" + "abc/" * 2000)
        self.assertEqual(len(s), 80)
        self.assertRegex(s, r"^a-org-abc[a-zA-Z0-9-]+$")


class PickFollow(unittest.TestCase):
    def pick(self, links, seen=(), queue=()):
        seen, queue = set(seen), list(queue)
        spider.pick_follow(make_page(links=links), seen, queue)
        return seen, queue

    def test_seen_and_queued_links_are_skipped_and_order_is_kept(self):
        seen, queue = self.pick([link("https://a.org/c"), link("https://a.org/x#refs"), link("https://a.org/q"),
                                 link("https://a.org/b"), link("https://a.org/c#again")],
                                seen=["https://a.org/x", "https://a.org/q"], queue=["https://a.org/q"])
        self.assertEqual(queue, ["https://a.org/q", "https://a.org/c", "https://a.org/b"])
        self.assertEqual(seen, {"https://a.org/x", *queue})

    def test_off_site_links_are_skipped(self):
        for href in ("https://b.org/y", "https://sub.a.org/y", "https://a.org.evil.com/y", "https://a.org:8443/y"):
            with self.subTest(href):
                self.assertEqual(self.pick([link(href)])[1], [])

    def test_non_http_links_are_skipped_even_on_the_same_host(self):
        for href in ("mailto:me@a.org", "javascript:void(0)", "ftp://a.org/file", "tel:123", ""):
            with self.subTest(href):
                self.assertEqual(self.pick([link(href)])[1], [])

    def test_malformed_link_is_skipped_and_the_rest_still_followed(self):
        self.assertEqual(self.pick([link("http://[bad/"), link("https://a.org/ok")])[1], ["https://a.org/ok"])

    def test_identifiers_and_links_outside_the_main_content_are_skipped(self):
        links = [link("https://a.org/doi", kind="doi"), link("https://a.org/nav", main=False),
                 link("https://a.org/in", main=True)]
        self.assertEqual(self.pick(links)[1], ["https://a.org/in"])

    def test_no_links(self):
        self.assertEqual(self.pick([]), (set(), []))


class Markdown(unittest.TestCase):
    def test_empty_page_has_no_optional_sections(self):
        page = make_page(title="")
        del page["fetched_at"]
        self.assertEqual(spider.to_markdown(page),
                         "# https://a.org/x\n\nSource: <https://a.org/x>\nScraped: \n\n## Text\n\n\n")

    def test_only_headings_are_nested_by_level(self):
        md = spider.to_markdown(make_page(headings=[{"level": n, "text": f"H{n}"} for n in (1, 2, 3, 2)]))
        self.assertIn("## Outline\n- H1\n  - H2\n    - H3\n  - H2\n\n## Text", md)
        self.assertNotIn("## Identifiers", md)

    def test_nested_lists_and_code_in_the_text_are_kept_as_they_are(self):
        text = "List\n- one\n  - two\n    - three\n\ndef f(x):\n    return x['a'] * 2  # <b>"
        self.assertIn(f"## Text\n\n{text}\n", spider.to_markdown(make_page(text=f"\n{text}\n\n")))

    def test_only_named_outside_plain_links_are_listed(self):
        md = spider.to_markdown(make_page(links=[
            link("https://b.org/a_(b)", text="see [1]", internal=False),
            link("https://b.org/blank", text="", internal=False),
            link("https://doi.org/10.1/a", kind="doi", internal=False),
            link("https://a.org/in")]))
        self.assertTrue(md.endswith("## Outside links\n- [see (1)](<https://b.org/a_(b)>)\n"))
        self.assertEqual(md.count("]("), 1)

    def test_identifiers_are_sorted(self):
        md = spider.to_markdown(make_page(ids={"pmid": ["1"], "doi": ["10.1/a", "10.1/b"]}))
        self.assertIn("## Identifiers\n- doi: 10.1/a, 10.1/b\n- pmid: 1\n", md)


class Digest(unittest.TestCase):
    MD = Path("x.md")

    def test_same_page_gives_the_same_text_whatever_the_id_order(self):
        a = make_page(text="Body.", ids={"pmid": ["1"], "doi": ["10.1/a"]})
        b = make_page(text="Body.", ids={"doi": ["10.1/a"], "pmid": ["1"]})
        self.assertEqual(spider.digest(a, self.MD), spider.digest(b, self.MD))

    def test_long_page_without_a_lead_stays_short(self):
        d = spider.digest(make_page(text="z" * 100_000), self.MD)
        self.assertEqual(d.count("z"), 1200)
        self.assertLess(len(d), 1500)

    def test_long_identifier_lists_are_cut_with_a_count(self):
        d = spider.digest(make_page(ids={"pmid": [f"p{n}" for n in range(31)], "doi": ["d"] * 30}), self.MD)
        self.assertIn("p29 (and 1 more)", d)
        self.assertNotIn("p30", d)
        self.assertEqual(d.count("more)"), 1)

    def test_empty_page(self):
        d = spider.digest(make_page(title=""), self.MD)
        self.assertTrue(d.startswith("https://a.org/x\n\nSource: https://a.org/x\n"))
        self.assertNotIn("Sections:", d)
        self.assertTrue(d.endswith("Full page as markdown: x.md"))


class Summary(unittest.TestCase):
    def test_missing_title_and_empty_lists(self):
        self.assertEqual(spider.summary(make_page(title=""), Path("x.json")).splitlines(), [
            "https://a.org/x", "  https://a.org/x",
            "  0 links, 0 headings, 0 images, 0 characters of text", "  saved: x.json"])

    def test_counts_identifiers_and_caught_targets(self):
        page = make_page(text="a" * 1234, links=[link("https://a.org/y")], ids={"pmid": ["1"], "doi": ["a", "b"]},
                         spider={"targets": 9, "touched": 4})
        s = spider.summary(page, Path("x.json"))
        self.assertIn("1 links, 0 headings, 0 images, 1,234 characters", s)
        self.assertIn("\n  2 doi, 1 pmid\n", s)
        self.assertIn("caught 4 of 9 things", s)


class WasSent(unittest.TestCase):
    URL = "https://a.org/x"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def sent(self):
        return spider.was_sent(self.out, "a-org-x", self.URL)

    def test_missing_record_or_folder(self):
        self.assertFalse(self.sent())
        self.assertFalse(spider.was_sent(self.out / "nope", "a-org-x", self.URL))

    def test_malformed_records_are_skipped_and_a_good_one_still_counts(self):
        for n, raw in enumerate((b"", b"{", b"\xff\xfe\x00", b"[]", b"null", b'"x"', b"{}", b'{"url": null}')):
            (self.out / f"a-org-x-{n}.json").write_bytes(raw)
        self.assertFalse(self.sent())
        (self.out / "a-org-x-9.json").write_text(json.dumps({"url": self.URL + "#top", "brain_sent": True}))
        self.assertTrue(self.sent())

    def test_unreadable_record_is_skipped(self):
        (self.out / "a-org-x-1.json").mkdir()  # reading a folder raises OSError, like any unreadable file
        self.assertFalse(self.sent())


class Main(unittest.TestCase):
    """main() with the browser, the page, the brain and the clock all replaced."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.links = [link(f"https://a.org/p{n}") for n in range(40)]
        self.open_tab = self.patch("open_tab", return_value=(mock.Mock(), None))
        self.scrape = self.patch("scrape", side_effect=lambda ws, url, js, opts: make_page(url, links=self.links))
        self.patch("find_chrome", return_value="/no/such/chrome")
        self.patch("VAR", self.home)
        self.patch("time.sleep")
        self.patch("shutil.which", return_value=None)
        for name in ("socket.create_connection", "subprocess.Popen", "subprocess.run", "urllib.request.urlopen"):
            self.patch(name, side_effect=AssertionError(f"{name} must not be called"))

    def patch(self, name, *args, **kw):
        p = mock.patch(f"spider.{name}", *args, **kw)
        self.addCleanup(p.stop)
        return p.start()

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = spider.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_follow_is_kept_between_zero_and_the_maximum(self):
        for given, pages in (("-3", 1), ("0", 1), ("2", 3), ("25", 26), ("999", 26)):
            with self.subTest(follow=given):
                self.scrape.reset_mock()
                self.assertEqual(self.run_main("a.org", "--follow", given)[0], 0)
                self.assertEqual(self.scrape.call_count, pages)

    def test_follow_never_visits_a_page_twice(self):
        self.links = [link("https://a.org/p1"), link("https://a.org/p2#x"), link("https://a.org/#top")]
        self.run_main("https://a.org/", "--follow", "9")
        self.assertEqual([c.args[1] for c in self.scrape.call_args_list],
                         ["https://a.org/", "https://a.org/p1", "https://a.org/p2"])

    def test_time_has_a_default_and_a_floor(self):
        for argv, seconds in (((), 45), (("--time", "20.5"), 20.5), (("--time", "0"), 3), (("--time", "-1"), 3)):
            with self.subTest(argv):
                self.run_main("a.org", *argv)
                self.assertEqual(self.scrape.call_args.args[3], {"quick": False, "time": seconds})

    def test_bad_arguments_exit_before_the_browser(self):
        for argv in ((), ("a.org", "--follow", "x"), ("a.org", "--follow", "1.5"), ("a.org", "--time", "soon")):
            with self.subTest(argv):
                with self.assertRaises(SystemExit) as stop:
                    self.run_main(*argv)
                self.assertEqual(stop.exception.code, 2)
        self.open_tab.assert_not_called()

    def test_quick_is_headless_with_a_throwaway_profile(self):
        self.assertEqual(self.run_main("a.org", "--quick")[0], 0)
        profile = self.open_tab.call_args.args[1]
        self.assertTrue(self.open_tab.call_args.kwargs["headless"])
        self.assertTrue(self.scrape.call_args.args[3]["quick"])
        self.assertNotEqual(profile, self.home / "profile")
        self.assertFalse(profile.exists())

    def test_without_quick_the_kept_profile_is_used_in_a_window(self):
        self.run_main("a.org")
        self.open_tab.assert_called_once_with("/no/such/chrome", self.home / "profile", headless=False)

    def test_json_prints_one_page_or_a_list_when_following(self):
        one = json.loads(self.run_main("a.org", "--json")[1])
        self.assertEqual(one["url"], "https://a.org")
        self.assertIsNone(one["brain_sent"])
        many = json.loads(self.run_main("a.org", "--json", "--follow", "1")[1])
        self.assertEqual([p["url"] for p in many], ["https://a.org", "https://a.org/p0"])

    def test_json_is_null_when_nothing_loads(self):
        self.scrape.side_effect = RuntimeError("could not load")
        code, out, err = self.run_main("a.org", "--json")
        self.assertEqual((code, out.strip()), (1, "null"))
        self.assertIn("could not load", err)

    def test_url_scheme_is_added_only_when_missing(self):
        for given, visited in (("a.org/x", "https://a.org/x"), ("http://a.org", "http://a.org"),
                               ("HTTPS://a.org", "HTTPS://a.org")):
            with self.subTest(given):
                self.run_main(given)
                self.assertEqual(self.scrape.call_args.args[1], visited)

    def test_unusable_urls_are_refused_without_a_browser(self):
        for given, why in (("ftp://a.org", "only http and https"), ("file:///etc/hosts", "only http and https"),
                           ("http://[bad", "not a valid URL")):
            with self.subTest(given):
                code, _, err = self.run_main(given)
                self.assertEqual(code, 1)
                self.assertIn(why, err)
        self.open_tab.assert_not_called()


if __name__ == "__main__":
    unittest.main()
