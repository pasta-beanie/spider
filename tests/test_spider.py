import unittest

from pathlib import Path

from spider import digest, pick_follow, slug, to_markdown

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


if __name__ == "__main__":
    unittest.main()
