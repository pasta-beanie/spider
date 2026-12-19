import json
import tempfile
import unittest

from pathlib import Path

from spider import digest, pick_follow, slug, to_markdown, was_sent

PAGE = {"url": "https://a.org/x", "title": "X", "fetched_at": "2026-12-12T22:00:00", "lead": ["Opening."],
        "headings": [{"level": 1, "text": "X"}, {"level": 2, "text": "History"}], "ids": {"doi": ["10.1/a"]}, "images": [],
        "text": "Body text.", "links": [{"text": "Out [1]", "href": "https://b.org/z", "kind": "link", "internal": False},
                                        {"text": "In", "href": "https://a.org/y", "kind": "link", "internal": True}]}


class Spider(unittest.TestCase):
    def test_follow_keeps_same_site_plain_links_once(self):
        page = {"url": "https://a.org/x", "links": [
            {"href": "https://a.org/y#top", "kind": "link"},
            {"href": "https://a.org/y", "kind": "link"},
            {"href": "https://a.org/x#refs", "kind": "link"},
            {"href": "https://b.org/z", "kind": "link"},
            {"href": "https://a.org/doi", "kind": "doi"},
        ]}
        seen, queue = {"https://a.org/x"}, []
        pick_follow(page, seen, queue)
        self.assertEqual(queue, ["https://a.org/y"])

    def test_markdown_has_source_text_and_outside_links_only(self):
        md = to_markdown(PAGE)
        self.assertIn("# X\n\nSource: <https://a.org/x>", md)
        self.assertIn("- doi: 10.1/a", md)
        self.assertIn("  - History", md)
        self.assertIn("Body text.", md)
        self.assertIn("- [Out (1)](<https://b.org/z>)", md)
        self.assertNotIn("a.org/y", md)

    def test_digest_is_short_and_points_at_the_markdown(self):
        d = digest(PAGE, Path("/tmp/x.md"))
        self.assertIn("Source: https://a.org/x", d)
        self.assertIn("Opening.", d)
        self.assertIn("Sections: History", d)
        self.assertNotIn("Body text.", d)
        self.assertTrue(d.endswith("Full page as markdown: /tmp/x.md"))

    def test_slug(self):
        self.assertEqual(slug("https://en.wikipedia.org/wiki/Spider?x=1"), "en-wikipedia-org-wiki-Spider")

    def test_sent_check_is_per_url_and_skips_failed_captures(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "site-org-list-20261219-100000.json").write_text(
                json.dumps({"url": "https://site.org/list?page=1", "brain_sent": True}))
            (out / "a-org-x-20261219-100000.json").write_text(
                json.dumps({"url": "https://a.org/x", "brain_sent": False}))
            (out / "a-org-old-20261218-100000.json").write_text(json.dumps({"url": "https://a.org/old"}))
            self.assertTrue(was_sent(out, "site-org-list", "https://site.org/list?page=1"))
            self.assertFalse(was_sent(out, "site-org-list", "https://site.org/list?page=2"))
            self.assertFalse(was_sent(out, "a-org-x", "https://a.org/x"))
            self.assertTrue(was_sent(out, "a-org-old", "https://a.org/old"))

    def test_saves_with_no_capture_attempted_still_count_as_sent(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "a-org-x-20261219-100000.json").write_text(
                json.dumps({"url": "https://a.org/x", "brain_sent": None}))
            self.assertTrue(was_sent(out, "a-org-x", "https://a.org/x"))

    def test_corrupt_saved_json_is_skipped_not_fatal(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "a-org-x-20261219-100000.json").write_text('{"url": "https://a.org/x", "brain_s')
            (out / "a-org-x-20261219-110000.json").write_text(json.dumps({"url": "https://a.org/x", "brain_sent": True}))
            self.assertTrue(was_sent(out, "a-org-x", "https://a.org/x"))
            (out / "a-org-x-20261219-110000.json").unlink()
            self.assertFalse(was_sent(out, "a-org-x", "https://a.org/x"))

    def test_page_text_is_not_cut_short(self):
        js = (Path(__file__).resolve().parent.parent / "spider.js").read_text()
        self.assertNotIn("200000", js)


if __name__ == "__main__":
    unittest.main()
