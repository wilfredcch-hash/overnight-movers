#!/usr/bin/env python3
"""Rebuild the Overnight Movers brief from live data.

Used by api/index.py on Vercel. Local test: python3 api/_brief.py preview.html
Needs: pip install yfinance feedparser
"""
import argparse, json, re, sys, time, warnings
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

warnings.filterwarnings("ignore")
import os
import yfinance as yf
try:
    yf.set_tz_cache_location("/tmp/yf-cache")  # Vercel only allows writes under /tmp
except Exception:
    pass
import feedparser

SGT = ZoneInfo("Asia/Singapore")
# ticker: (name, region, exchange tz, local close "HH:MM", group)
INDICES = {
    "^N225": ("Nikkei 225", "Japan", "Asia/Tokyo", "15:30", "asia"),
    "^HSI": ("Hang Seng", "Hong Kong", "Asia/Hong_Kong", "16:10", "asia"),
    "^STI": ("Straits Times", "Singapore", "Asia/Singapore", "17:05", "asia"),
    "^AXJO": ("ASX 200", "Australia", "Australia/Sydney", "16:10", "asia"),
    "^FTSE": ("FTSE 100", "UK", "Europe/London", "16:35", "europe"),
    "^GDAXI": ("DAX", "Germany", "Europe/Berlin", "17:35", "europe"),
    "^GSPC": ("S&P 500", "US", "America/New_York", "16:00", "us"),
    "^NDX": ("Nasdaq 100", "US", "America/New_York", "16:00", "us"),
    "^DJI": ("Dow Jones", "US", "America/New_York", "16:00", "us"),
}
FX = [("EURUSD=X", "EUR/USD", 4), ("GBPUSD=X", "GBP/USD", 4), ("JPY=X", "USD/JPY", 2),
      ("SGD=X", "USD/SGD", 4), ("HKD=X", "USD/HKD", 4), ("AUDUSD=X", "AUD/USD", 4)]
CNH_CHOICES = [("CNH=X", "USD/CNH"), ("CNY=X", "USD/CNY")]
RATES = [("^IRX", "US 13-week", "T-bill"), ("^FVX", "US 5Y", ""), ("^TNX", "US 10Y", ""), ("^TYX", "US 30Y", "")]
FEEDS = [
    ("https://news.google.com/rss/search?q=stock+market+OR+markets+OR+yields+OR+currencies+when:1d&hl=en-SG&gl=SG&ceid=SG:en", None),
    ("https://feeds.finance.yahoo.com/rss/2.0/headline?s=^GSPC,^HSI,^N225,^STI&region=US&lang=en-US", "Yahoo Finance"),
]
KEEP = re.compile(r"stock|market|share|equit|yield|bond|treasur|dollar|yuan|yen|euro|sterling|currenc|fed\b|central bank|rate|oil|brent|gold|nasdaq|s&p|dow\b|nikkei|hang seng|futures|inflation|cpi|tariff|rally|slump|surge|tumble", re.I)
TRUSTED = {"reuters", "bloomberg", "cna", "the business times", "the straits times", "wsj", "the wall street journal", "financial times",
           "cnbc", "nikkei asia", "south china morning post", "saxo", "barron's", "marketwatch", "associated press", "ap news",
           "caixin global", "al jazeera", "bbc", "the edge singapore", "the guardian", "fortune", "axios", "investing.com", "yahoo finance"}
DROP = re.compile(r"misrepresent|fact check|history says|prediction|is .* a buy|cramer|\bi'm\b|\bi am\b|should you|could build|here's why|here's what|open today|market open on|trading hours|dividend stock|best .* to buy|\([A-Z]{1,5}\)|wealth|retire", re.I)
CATS = [("rates", r"yield|bond|treasur|fed\b|central bank|rate"), ("fx", r"dollar|yuan|yen|euro\b|sterling|currenc|forex"),
        ("commodities", r"oil|brent|gold|copper|commodit"), ("macro", r"inflation|cpi|gdp|tariff|cabinet|government|policy|support|stimulus|trump")]


def hourly_closes(ticker):
    """Last hourly price of each exchange-local day; {} if the pull fails."""
    try:
        h = yf.Ticker(ticker).history(period="10d", interval="1h", auto_adjust=False)["Close"].dropna()
        return {day: float(v) for day, v in h.groupby(h.index.date).last().items()}
    except Exception as e:
        print(f"Hourly fallback failed for {ticker}: {e}", file=sys.stderr)
        return {}


def closes(tickers):
    """ticker -> (last, prev, date, approx). For indices, a blank daily close is filled
    from hourly prices; approx is True when either number used was filled that way.
    A market holiday has no hourly prices either, so it stays blank and is skipped."""
    d = yf.download(tickers, period="10d", progress=False, auto_adjust=False)["Close"]
    out = {}
    for t in tickers:
        if t not in d:
            out[t] = None
            continue
        s, filled = d[t].copy(), set()
        if t in INDICES and s.tail(3).isna().any():
            hourly = hourly_closes(t)
            for ts in s.index[s.isna()]:
                if ts.date() in hourly:
                    s[ts] = hourly[ts.date()]
                    filled.add(ts)
        s = s.dropna()
        out[t] = None if len(s) < 2 else (float(s.iloc[-1]), float(s.iloc[-2]), s.index[-1].date(),
                                          any(ts in filled for ts in s.index[-2:]))
    return out


def status(bar_date, tzname, close_hm, now_utc):
    local = now_utc.astimezone(ZoneInfo(tzname))
    h, m = map(int, close_hm.split(":"))
    live = bar_date == local.date() and local.weekday() < 5 and (local.hour, local.minute) < (h, m)
    return ("live " if live else "close ") + bar_date.strftime("%-d %b")


def headlines(now_utc):
    items, seen = [], []
    for url, fixed_src in FEEDS:
        f = feedparser.parse(url)
        for e in f.entries:
            try:
                t = parsedate_to_datetime(e.get("published")).astimezone(timezone.utc)
            except Exception:
                continue
            if now_utc - t > timedelta(hours=24):
                continue
            title = e.get("title", "").strip()
            src = fixed_src or (e.get("source") or {}).get("title") or ""
            if not fixed_src:
                title = re.sub(r"\s+-\s+[^-]+$", "", title)
            src = re.sub(r"\.com$", "", src)
            if not fixed_src and src.lower() not in TRUSTED:
                continue
            if not KEEP.search(title) or DROP.search(title) or not re.match(r"[\x00-\x7F’‘“”–—]+$", title):
                continue
            words = set(re.findall(r"[a-z]+", title.lower()))
            if any(len(words & w) / max(1, min(len(words), len(w))) > 0.6 for w in seen):
                continue
            seen.append(words)
            low = title.lower()
            cat = next((c for c, p in CATS if re.search(p, low)), "equities")
            link = e.get("link", "")
            sg = t.astimezone(SGT)
            items.append({"t": t.timestamp(), "time": sg.strftime("%H:%M"), "date": sg.strftime("%-d %b"),
                          "gmt": t.strftime("%-d %b %H:%M GMT"), "source": src, "title": title,
                          "link": link if link.startswith("https://") else "", "cat": cat})
    items.sort(key=lambda x: x["t"], reverse=True)
    for i in items:
        del i["t"]
    return items[:12]


def fmt_pct(v):
    return ("+" if v > 0 else "−" if v < 0 else "") + f"{abs(v):.2f}%"


def build(template_text):
    """Fetch live data and return the finished HTML page."""
    now = datetime.now(timezone.utc)

    px = closes(list(INDICES) + [t for t, *_ in FX] + [t for t, *_ in CNH_CHOICES] + [t for t, *_ in RATES])
    missing = [t for t in INDICES if not px[t]] + [t for t, *_ in FX if not px[t]]
    if len(missing) > 4:
        raise RuntimeError(f"Data pull failed for: {', '.join(missing)}")

    indices, groups = [], {"asia": [], "europe": [], "us": []}
    for t, (name, region, tz, close_hm, grp) in INDICES.items():
        if not px[t]:
            continue
        last, prev, d, approx = px[t]
        pct = (last / prev - 1) * 100
        indices.append({"name": name, "sub": f"{region} · {status(d, tz, close_hm, now)}" + (" · approx." if approx else ""), "last": round(last, 1),
                        "chg": round(last - prev, 1), "pct": round(pct, 2)})
        groups[grp].append((name, pct, d, approx))
    fx = []
    for t, name, dp in FX:
        if px[t]:
            last, prev, *_ = px[t]
            fx.append({"name": name, "last": round(last, dp), "prev": round(prev, dp), "pct": round((last / prev - 1) * 100, 3), "dp": dp})
    fx_note = ""
    for i, (t, name) in enumerate(CNH_CHOICES):
        if px[t]:
            last, prev, *_ = px[t]
            fx.append({"name": name, "last": round(last, 4), "prev": round(prev, 4), "pct": round((last / prev - 1) * 100, 3), "dp": 4})
            if i:
                fx_note = "CNY is the onshore rate, because Yahoo had no previous CNH close."
            break
    rates, rdate = [], None
    for t, name, sub in RATES:
        if px[t]:
            last, prev, rdate, _ = px[t]
            rates.append({"name": name, "sub": sub, "last": round(last, 3), "prev": round(prev, 3), "bps": round((last - prev) * 100, 1)})

    # Summary and headline, built from the numbers.
    def avg(g):
        return sum(p for _, p, *_ in groups[g]) / len(groups[g]) if groups[g] else 0
    word = lambda v: "higher" if v > 0.05 else "lower" if v < -0.05 else "flat"
    asia_sorted = sorted(groups["asia"], key=lambda x: -abs(x[1]))[:2]
    us_d = groups["us"][0][2] if groups["us"] else None
    us_big = max(groups["us"], key=lambda x: abs(x[1])) if groups["us"] else None
    seg = [["Asia closed " + word(avg("asia")) + " (", None]]
    for i, (n, p, _, approx) in enumerate(asia_sorted):
        seg += [[f"{n} {'about ' if approx else ''}{fmt_pct(p)}", "u" if p > 0 else "d"], [", " if i < len(asia_sorted) - 1 else "), ", None]]
    seg += [["Europe is " + word(avg("europe")) + ", ", None]]
    if us_big:
        seg += [[f"Wall Street's last session ({us_d.strftime('%-d %b')}) saw ", None], [f"{us_big[0]} {'about ' if us_big[3] else ''}{fmt_pct(us_big[1])}", "u" if us_big[1] > 0 else "d"], [", ", None]]
    ten = next((r for r in rates if r["name"] == "US 10Y"), None)
    if ten:
        b = ten["bps"]
        seg += [["the US 10-year yield moved ", None], [f"{'+' if b > 0 else chr(0x2212) if b < 0 else ''}{abs(b):.1f} bp", "u" if b > 0 else "d"], [", ", None]]
    if fx:
        big = max(fx, key=lambda r: abs(r["pct"]))
        seg += [["and the biggest FX move was ", None], [f"{big['name']} {'+' if big['pct'] > 0 else chr(0x2212)}{abs(big['pct']):.2f}%", "u" if big["pct"] > 0 else "d"], [".", None]]
    top = max(indices, key=lambda r: abs(r["pct"]))
    wa, we = word(avg("asia")), word(avg("europe"))
    regions = f"Asia and Europe {wa}" if wa == we else f"Asia {wa}, Europe {we}"
    move = ("leads, up " if top["pct"] > 0 else "lags, down ") + ("about " if "approx." in top["sub"] else "") + f"{abs(top['pct']):.2f}%"
    h1 = f"{top['name']} {move}; {regions}"

    sg_now = now.astimezone(SGT)
    data = {"generated_ms": int(now.timestamp() * 1000), "asof_sgt": sg_now.strftime("%H:%M"),
            "date_label": sg_now.strftime("%a %-d %b %Y"), "h1": h1, "summary": seg,
            "indices": indices, "fx": fx, "fx_note": fx_note, "rates": rates, "news": headlines(now)}
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return template_text.replace("/*__DATA__*/null", blob), data


if __name__ == "__main__":
    import os
    here = os.path.dirname(os.path.abspath(__file__))
    html, data = build(open(os.path.join(here, "_template.html"), encoding="utf-8").read())
    open(sys.argv[1] if len(sys.argv) > 1 else "preview.html", "w", encoding="utf-8").write(html)
    print(f"{len(data['indices'])} indices, {len(data['fx'])} FX, {len(data['rates'])} yields, {len(data['news'])} headlines, as of {data['asof_sgt']} SGT")
