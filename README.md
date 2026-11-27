# Overnight Movers on Vercel

A public version of the Overnight Movers brief. Opening the site runs `api/index.py`, which pulls live prices
(yfinance) and headlines (Google News and Yahoo Finance RSS) and returns the page. Vercel caches each build for
10 minutes, then rebuilds on the next visit.

- `api/_brief.py`: data pull and page build (same logic as the Claude artifact's refresh.py)
- `api/_template.html`: the page
- Local test: `pip install -r requirements.txt && python3 api/_brief.py preview.html`
