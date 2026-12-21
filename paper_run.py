#!/usr/bin/env python3
"""Paper-trading simulation runner (no broker, no real orders).

Fetches free daily bars for a symbol (Yahoo Finance chart API, no key),
runs the Ten Masters + value-investing leaderboards from main.py on that
data, and writes a dated Markdown report plus reports/latest.md.

If the fetch fails (network/rate-limit), it falls back to the bundled
synthetic demo CSV and labels the report clearly as SYNTHETIC FALLBACK,
so a scheduled cloud run never silently pretends demo data is real.

Usage:
    python3 paper_run.py                 # SPY, 5y daily
    python3 paper_run.py --symbol QQQ
    python3 paper_run.py --demo          # force synthetic demo data
"""
import argparse
import csv
import datetime
import json
import os
import subprocess
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
YAHOO = ("https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
         "?range=5y&interval=1d")


def parse_yahoo_chart(payload):
    """Yahoo chart JSON -> list of (date, open, high, low, close, volume).

    Uses adjusted close when present, scaling OHLC by the same factor so
    splits/dividends do not create fake jumps. Rows with missing values
    are dropped.
    """
    result = payload["chart"]["result"][0]
    stamps = result["timestamp"]
    quote = result["indicators"]["quote"][0]
    adj = None
    adj_list = result["indicators"].get("adjclose") or []
    if adj_list:
        adj = adj_list[0].get("adjclose")
    rows = []
    for i, ts in enumerate(stamps):
        o, h, l, c = (quote["open"][i], quote["high"][i],
                      quote["low"][i], quote["close"][i])
        v = quote["volume"][i]
        if None in (o, h, l, c):
            continue
        if adj and adj[i] and c:
            factor = adj[i] / c
            o, h, l, c = o * factor, h * factor, l * factor, adj[i]
        day = datetime.datetime.fromtimestamp(
            ts, datetime.timezone.utc).date().isoformat()
        rows.append((day, round(o, 4), round(h, 4), round(l, 4),
                     round(c, 4), int(v or 0)))
    if len(rows) < 260:
        raise ValueError(f"only {len(rows)} bars, need >= 260")
    return rows


def fetch_rows(symbol):
    req = urllib.request.Request(
        YAHOO.format(symbol=symbol),
        headers={"User-Agent": "Mozilla/5.0 (paper-trading simulation)"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return parse_yahoo_chart(payload)


def write_csv(rows, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Date", "Open", "High", "Low", "Close", "Volume"])
        w.writerows(rows)


def run_board(command, csv_path):
    out = subprocess.run(
        [sys.executable, os.path.join(HERE, "main.py"), command,
         "--csv", csv_path],
        capture_output=True, text=True, timeout=300)
    if out.returncode != 0:
        raise RuntimeError(f"{command} failed: {out.stderr.strip()}")
    return out.stdout.strip()


def build_report(symbol, source_label, rows, masters, value, today):
    last = rows[-1]
    return f"""# Paper-trading simulation report 模拟盘日报

- Date / 日期: {today}
- Symbol / 标的: {symbol}
- Data / 数据: {source_label}
- Bars / K线: {len(rows)} ({rows[0][0]} → {last[0]}), last close / 最新收盘: {last[4]}

> Paper only: no broker connection, no real orders, no real money.
> 纯模拟：不连券商、不下真单、不动真钱。回测收益不代表未来。

## Ten Masters leaderboard 十大高手排行榜

```
{masters}
```

## Value-investing leaderboard 价值投资三人组

```
{value}
```
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--symbol", default="SPY")
    ap.add_argument("--demo", action="store_true",
                    help="force synthetic demo data")
    ap.add_argument("--out-dir", default=os.path.join(HERE, "reports"))
    args = ap.parse_args(argv)
    today = datetime.date.today().isoformat()

    rows, source = None, None
    if not args.demo:
        try:
            rows = fetch_rows(args.symbol)
            source = "Yahoo Finance daily bars (free, no key), adjusted close"
        except Exception as exc:  # noqa: BLE001 - label fallback honestly
            print(f"fetch failed ({exc}); falling back to demo data",
                  file=sys.stderr)
    if rows is None:
        demo_csv = os.path.join(HERE, "examples", "demo.csv")
        with open(demo_csv, newline="") as f:
            reader = list(csv.reader(f))
        rows = [(r[0], float(r[1]), float(r[2]), float(r[3]),
                 float(r[4]), int(float(r[5]))) for r in reader[1:]]
        source = ("SYNTHETIC FALLBACK demo data (not real market data) "
                  "合成演示数据，非真实行情")

    csv_path = os.path.join(HERE, "data", f"{args.symbol}.csv")
    write_csv(rows, csv_path)
    report = build_report(args.symbol, source, rows,
                          run_board("masters", csv_path),
                          run_board("value", csv_path), today)
    os.makedirs(args.out_dir, exist_ok=True)
    dated = os.path.join(args.out_dir, f"paper-{today}.md")
    latest = os.path.join(args.out_dir, "latest.md")
    for path in (dated, latest):
        with open(path, "w") as f:
            f.write(report)
    print(report)
    print(f"written: {dated} and {latest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
