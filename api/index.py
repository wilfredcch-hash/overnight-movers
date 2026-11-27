"""Vercel serverless function: builds the Overnight Movers page from live data on request.
Vercel's CDN keeps each build for 10 minutes, so Yahoo and the RSS feeds are hit at most a few times an hour."""
import os, sys, html as _html
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _brief

TEMPLATE = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "_template.html"), encoding="utf-8").read()


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            page, _ = _brief.build(TEMPLATE)
            code, cache = 200, "public, max-age=0, s-maxage=600, stale-while-revalidate=1800"
        except Exception as e:
            page = ("<!doctype html><meta charset=utf-8><title>Overnight Movers</title>"
                    "<body style='font-family:sans-serif;padding:24px'><h1>Data is unavailable right now</h1>"
                    f"<p>The live pull failed ({_html.escape(str(e))[:300]}). Try again in a few minutes.</p></body>")
            code, cache = 503, "no-store"
        body = page.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
