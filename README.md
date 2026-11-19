# Catholic Prayer Booklet

Builds a printable 8-day PDF booklet. The free Universalis website only serves yesterday through one week ahead, so a booklet covers at most **today through a week from today**. Each day has:

1. **Morning Prayer** (Lauds), from Universalis, US calendar
2. **Readings at Mass** (NABRE), from bible.usccb.org. If USCCB blocks the request, it uses Universalis's readings instead
3. **Reflection on the Gospel**, written by an LLM
4. **Saint of the Day**: the Universalis feast note plus an LLM-written reflection
5. **Night Prayer** (Compline), from Universalis

There's also a cover, a table of contents with page numbers, a liturgical-color marker for each day, and running headers. For personal use only: the liturgical texts are copyrighted by ICEL, USCCB and others.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

WeasyPrint needs Pango installed on your system:
- macOS: `brew install pango` (the tool finds Homebrew's copy automatically, even from Anaconda Python)
- Ubuntu/Debian: `sudo apt install libpango-1.0-0 libpangoft2-1.0-0`
- Windows: install GTK3 runtime, or run it in WSL

Optional: install the **EB Garamond** font for the intended look. Without it, the book falls back to Georgia or Times.

## Usage

```bash
# Start Ollama first (in another terminal) if you use it
ollama serve            # once: ollama pull llama3.1:8b

python -m catholic_book                       # today through a week from today
python -m catholic_book --start 2026-11-22    # e.g. run on Saturday, start Sunday (7 days)
python -m catholic_book --llm claude-code     # Opus, via your Claude Pro/Max subscription
python -m catholic_book --llm anthropic       # reflections from the Claude API (separate API billing)
python -m catholic_book --llm none            # no reflections
```

The output goes to `books/<start>_to_<end>.pdf`.

Everything downloaded and every reflection generated is cached in `./cache/`, so re-running is fast and doesn't rewrite reflections you've already got. To force fresh pages, use `--refresh`. To regenerate reflections, delete `cache/llm/`.

### Run it automatically every week (macOS/Linux cron)

```bash
crontab -e
# Saturdays at 6pm: build Sunday through the following Saturday
0 18 * * 6 cd ~/Desktop/catholic-book && /path/to/python -m catholic_book --start $(date -v+1d +\%F) --days 7 >> cron.log 2>&1
```

On Linux, use `$(date -d tomorrow +\%F)` instead of `date -v+1d`.

### Using your Claude subscription (Opus)

`--llm claude-code` runs each prompt through the Claude Code CLI (`claude -p`), which uses your Claude login instead of an API key.

1. Install Claude Code (see code.claude.com), run `claude` once, and log in with your Claude account.
2. `python -m catholic_book --llm claude-code`. It defaults to `--model opus`; pass `--model sonnet` to save usage.

Each run makes about 2 calls per day (around 16 for 8 days), and they count toward your plan's usage limits. Every call starts in an empty temp folder with all tools disabled, and `ANTHROPIC_API_KEY` is removed from its environment, so it can't be billed to the API by accident.

## Options

| Flag | Default | |
|---|---|---|
| `--llm` | `ollama` | `claude-code`, `ollama`, `anthropic`, or `none` |
| `--model` | `opus` / `llama3.1:8b` / `claude-sonnet-5-5` | any model your backend has |
| `--size` | `half-letter` | `half-letter` (5.5×8.5, book-like), `letter`, `a5`, `a4` |
| `--start` | today | first day (must be within yesterday … today+7) |
| `--days` | `8` | number of days; clipped to the end of the window |
| `--skip` | none | any of `morning mass scripture saint night` |
| `--region` | `usa` | Universalis calendar path (can be a diocese) |
| `--html` | off | also save the intermediate HTML (handy for CSS tweaks) |

## If a section comes out empty

The scrapers find content by text landmarks such as "Introduction", "Gospel" and "Liturgical colour", not by CSS class names, so they survive most redesigns. If a site changes enough to break one, run this on the page:

```bash
python -m catholic_book.inspect "https://universalis.com/usa/20261206/lauds.htm"
```

It shows exactly what the parser sees. Then adjust the start/stop patterns in `universalis.py` or `usccb.py`.

## Layout

```
catholic_book/
  __main__.py      CLI
  builder.py       assembles each day and renders the PDF
  universalis.py   Morning/Night Prayer, feast notes, liturgical color
  usccb.py         Mass readings
  reflections.py   LLM prompts (Ollama or Claude) with an on-disk cache
  htmltools.py     turns web pages into clean printable blocks
  templates/       book.html + book.css (all styling lives here)
```

## Notes

- **Saints on ferial days:** when there's no memorial, the LLM is asked to pick a saint from the Roman Martyrology for that date. Small local models can get these wrong, so skim those pages, or use `--llm anthropic` for better accuracy.
- **Reflection length and tone:** edit the prompts in `reflections.py`.
- **Printing:** half-letter pages print as a booklet. Use your printer's "Booklet" mode on letter paper, then fold and staple, or take the PDF to a print shop for coil binding.
