# spider

A web scraper drawn as the thing it is named after.

```bash
spider en.wikipedia.org/wiki/Spider
```

Chrome opens, the page goes dark, and a spider walks down it. A link is caught when one of its feet lands on it. DOIs, PMIDs, ISBNs and other identifiers are pulled off the page on a thread, dragged a little and dropped. When it reaches the bottom you have the whole page as JSON and markdown, and the spider follows your mouse.

## Install

Needs Python 3.10 or newer and Chrome or Chromium. No packages.

```bash
git clone https://github.com/pasta-beanie/spider.git
```

```bash
./spider/install.sh
```

That links `spider` into `~/.local/bin`. Or run `python3 spider.py URL` from the folder. If Chrome isn't found, set `CHROME` to its path. Built and tested on macOS; Linux and Windows paths are there but untested.

## Use

```bash
spider URL                # watch it crawl the page (45 seconds)
spider URL --time 20      # seconds it gets per page
spider URL --follow 5     # then up to 5 more pages linked from the main content, same site (25 at most)
spider URL --quick        # no window, no creature: headless Chrome, same data in a few seconds
spider URL --quick --json # the full JSON on stdout, for piping
spider URL --close        # quit the spider's Chrome afterwards
```

## What you get

Two files per page in `out/` (or `$SPIDER_HOME/out/`):

- `.json`: `title`, `lead` (opening paragraphs), `headings`, `links` (text, href, kind, id), `ids` grouped by kind, `images`, `text`
- `.md`: source, identifiers, outline, the full text and the outside links

Link kinds: `link`, `doi`, `pmid`, `pmc`, `arxiv`, `isbn`, `issn`, `bibcode`, `hdl`, `oclc`, `s2cid`, `email`.

## How it works

- **A Chrome of its own.** It starts Chrome with a separate profile (`profile/`) and talks to it over the DevTools port on localhost, using a small WebSocket client written with the standard library. Your own Chrome, tabs and logins are never touched, which also means it can't read pages that need you signed in.
- **The gait is the scrape.** Eight legs, two segments each, placed by inverse kinematics. A leg that is free steps onto the nearest uncaught link inside its own sector, so the walking and the catching are the same motion.
- **A moving line sets the pace.** A line travels down the page so the last link is reached as the time runs out. The spider hunts just ahead of it. Anything its feet missed behind the line is swept in, so the saved data is always the whole page, however little time you give it.
- **Nothing on the page is changed.** The dark look is one overlay with a backdrop filter, and everything else is drawn on one canvas above the page.

## Notes

- Only http and https pages.
- It loads pages in a real browser at human speed. `--follow` stays on the same site and stops at 25 pages; `--quick` waits a second between pages. Check a site's terms before scraping it in bulk.
- Boxes on sticky sidebars drift, because their positions are read once at the start.
- If a command called `brain` is on your PATH, a digest of each page is piped to `brain capture` (a personal notes tool this was built alongside). Without one, nothing happens. `--no-brain` turns it off.

## Tests

```bash
python3 -m unittest discover tests
```

MIT licence.
