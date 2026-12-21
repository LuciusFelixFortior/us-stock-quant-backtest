#!/usr/bin/env python3
"""Forward paper-trading ledger 前向模拟盘每日记账（当下数据）。

与滚动回测的区别：账户在设立日以 $100/策略真金白银地（模拟地）起步，
此后每天只用当时已完成的日线产生信号，信号先锁定写入
paper_state.json，下一根日线开盘才按规则成交并记账；历史收益
（paper_run.py 的回测排行榜）只作参考，绝不计入前向账户净值。
这样跑出来的 $100→$X 才是"从今天起跟信号走"的真实模拟结果，
用来验证哪个策略真能挣钱、逐步形成自己的策略通道。

Rules 规则（预先写死，不临场改）:
- 每策略独立账户，初始 $100；美股十大高手各跑 SPY。
- 信号：已完成日线收盘后计算目标仓位权重（0~1，做多）。
- 成交：下一根日线开盘价调仓，扣手续费+滑点（单边合计 bps）。
- 记账：paper_ledger.csv 每策略每日一行（净值/现金/持仓/信号），
  paper_trades.csv 逐笔成交，reports/forward-YYYY-MM-DD.md 日报。
- 当下市值：报告额外用最新可得价格（盘中价/最新收盘）标记净值，
  并标注价格日期；台账只记已完成日线，不拿盘中价冒充收盘。
- 主力策略：前向满 20 个交易日后，净值最高者为主力；之后挑战者
  须高出主力 2% 以上才切换（防频繁换主力），切换记录进状态文件。
- 纯模拟：不连券商、不下真单、不动真钱。实盘须另行明确授权。

Usage:
    python3 forward_paper.py            # 拉当下数据，推进记账一天（可重复跑，幂等）
    python3 forward_paper.py --status   # 只看状态不推进
"""
from __future__ import annotations

import argparse
import csv
import json
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import main as engine
import paper_run

HERE = os.path.dirname(os.path.abspath(__file__))
MARKET = "us_stock"
MARKET_TZ = ZoneInfo("America/New_York")
SYMBOLS = ["SPY"]
STRATEGIES = list(engine.MASTER_STRATEGIES)
INITIAL_CASH = 100.0
FEE_BPS = 5.0
SLIPPAGE_BPS = 2.0
# 设立日当天开盘若尚未发生（美股设立时为盘前），首个信号可在设立日
# 开盘成交；执行日不得早于设立日（市场本地日期）。
EXECUTE_MIN_OFFSET_DAYS = 0
MAIN_MIN_DAYS = 20
MAIN_SWITCH_EDGE = 0.02

STATE_PATH = os.path.join(HERE, "paper_state.json")
LEDGER_PATH = os.path.join(HERE, "paper_ledger.csv")
TRADES_PATH = os.path.join(HERE, "paper_trades.csv")


def fetch_bars() -> dict:
    """{symbol: [Bar]} 含今日未完成 bar（仅作当下标记价）。"""
    rows = paper_run.fetch_rows("SPY")
    bars = [engine.Bar(d, o, h, l, c, v) for d, o, h, l, c, v in rows]
    return {"SPY": bars}


def strategy_weight(name: str, bars) -> float:
    """目标仓位权重 0~1，用截至最后一根 bar 的信号（因果，无未来函数）。"""
    weights = engine.STRATEGIES[name](bars)
    return max(0.0, min(1.0, float(weights[-1])))


def completed_bars(bars_by_symbol: dict, today_market: str) -> dict:
    """只保留市场本地日期 < 今天的已完成日线。"""
    return {s: [b for b in bars if b.date < today_market]
            for s, bars in bars_by_symbol.items()}


def new_state(today_market: str, last_completed: str, pending: dict) -> dict:
    from datetime import date, timedelta
    execute_not_before = (
        date.fromisoformat(today_market)
        + timedelta(days=EXECUTE_MIN_OFFSET_DAYS)).isoformat()
    return {
        "version": 1,
        "market": MARKET,
        "inception_at_utc": datetime.now(timezone.utc).isoformat(),
        "inception_market_date": today_market,
        "initial_cash_per_strategy": INITIAL_CASH,
        "symbols": SYMBOLS,
        "strategies": STRATEGIES,
        "fee_bps": FEE_BPS,
        "slippage_bps": SLIPPAGE_BPS,
        "execute_not_before": execute_not_before,
        "last_processed_date": last_completed,
        "signal_date": last_completed,
        "pending_weights": pending,
        "accounts": {
            name: {"sleeves": {
                s: {"cash": INITIAL_CASH / len(SYMBOLS), "shares": 0.0}
                for s in SYMBOLS}}
            for name in STRATEGIES},
        "history": [],          # [{date, strategy, equity}]
        "main_strategy": None,  # 满20个前向交易日后按规则产生
        "main_since": None,
        "main_switches": [],    # [{date, from, to, equities}]
    }


def signals_for(bars_by_symbol: dict, upto_date: str) -> dict:
    """{strategy: {symbol: weight}}，只用 <= upto_date 的 bar。"""
    out = {}
    for name in STRATEGIES:
        out[name] = {}
        for symbol in SYMBOLS:
            bars = [b for b in bars_by_symbol[symbol] if b.date <= upto_date]
            out[name][symbol] = round(strategy_weight(name, bars), 6)
    return out


def equity_of(account: dict, prices: dict) -> float:
    return sum(s["cash"] + s["shares"] * prices[sym]
               for sym, s in account["sleeves"].items())


def process_new_days(state: dict, bars_by_symbol: dict):
    """推进所有未记账的已完成日线。返回 (ledger_rows, trade_rows)。

    每天顺序：先按昨日锁定信号在今日开盘成交，再按今日收盘记净值，
    最后算今日信号锁定为明日待成交。重复跑同一天不重复记账。
    """
    common = sorted(set.intersection(
        *[{b.date for b in bars_by_symbol[s]} for s in SYMBOLS]))
    by_date = {s: {b.date: b for b in bars_by_symbol[s]} for s in SYMBOLS}
    ledger_rows, trade_rows = [], []
    cost_rate = (state["fee_bps"] + state["slippage_bps"]) / 10000.0
    for day in common:
        if day <= state["last_processed_date"]:
            continue
        opens = {s: by_date[s][day].open for s in SYMBOLS}
        closes = {s: by_date[s][day].close for s in SYMBOLS}
        can_execute = day >= state["execute_not_before"]
        for name in STRATEGIES:
            account = state["accounts"][name]
            for symbol in SYMBOLS:
                sleeve = account["sleeves"][symbol]
                weight = state["pending_weights"].get(name, {}).get(symbol, 0.0)
                if not can_execute:
                    continue  # 设立前已开盘的价格不许倒填成交
                price = opens[symbol]
                sleeve_equity = sleeve["cash"] + sleeve["shares"] * price
                target_shares = weight * sleeve_equity / price
                delta = target_shares - sleeve["shares"]
                notional = delta * price
                if abs(notional) < 0.01:
                    continue
                cost = abs(notional) * cost_rate
                sleeve["cash"] -= notional + cost
                sleeve["shares"] += delta
                trade_rows.append({
                    "date": day, "strategy": name, "symbol": symbol,
                    "side": "buy" if delta > 0 else "sell",
                    "shares": round(delta, 8), "price": price,
                    "notional": round(notional, 4), "cost": round(cost, 4),
                    "signal_date": state["signal_date"],
                    "target_weight": weight})
            equity = equity_of(account, closes)
            state["history"].append(
                {"date": day, "strategy": name, "equity": round(equity, 4)})
            ledger_rows.append({
                "date": day, "strategy": name,
                "equity": round(equity, 4),
                "pnl_vs_100": round(equity - INITIAL_CASH, 4),
                "cash": round(sum(s["cash"] for s in
                                  account["sleeves"].values()), 4),
                "positions": ";".join(
                    f"{sym}:{account['sleeves'][sym]['shares']:.6f}"
                    for sym in SYMBOLS),
                "close_prices": ";".join(f"{s}:{closes[s]}" for s in SYMBOLS),
                "executed_signal_date": state["signal_date"] if can_execute
                else "skipped_pre_inception_open",
            })
        state["pending_weights"] = signals_for(bars_by_symbol, day)
        state["signal_date"] = day
        state["last_processed_date"] = day
    update_main_strategy(state)
    return ledger_rows, trade_rows


def forward_days(state: dict) -> int:
    return len({h["date"] for h in state["history"]})


def latest_equities(state: dict) -> dict:
    out = {name: INITIAL_CASH for name in STRATEGIES}
    for h in state["history"]:
        out[h["strategy"]] = h["equity"]
    return out


def update_main_strategy(state: dict) -> None:
    """主力规则：满20天后最高净值为主力；挑战者高出2%才切换。"""
    if forward_days(state) < MAIN_MIN_DAYS:
        return
    equities = latest_equities(state)
    leader = max(equities, key=equities.get)
    current = state["main_strategy"]
    day = state["last_processed_date"]
    if current is None:
        state["main_strategy"] = leader
        state["main_since"] = day
        state["main_switches"].append(
            {"date": day, "from": None, "to": leader,
             "equities": equities})
    elif leader != current and equities[leader] > \
            equities[current] * (1 + MAIN_SWITCH_EDGE):
        state["main_switches"].append(
            {"date": day, "from": current, "to": leader,
             "equities": equities})
        state["main_strategy"] = leader
        state["main_since"] = day


def append_csv(path: str, rows: list, fields: list) -> None:
    if not rows:
        return
    exists = os.path.exists(path)
    seen = set()
    if exists:
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                seen.add(tuple(r.get(k, "") for k in fields[:3]))
    fresh = [r for r in rows
             if tuple(str(r.get(k, "")) for k in fields[:3]) not in seen]
    if not fresh:
        return
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if not exists:
            w.writeheader()
        w.writerows(fresh)


def report_markdown(state: dict, mark_prices: dict, mark_date: str,
                    run_date: str) -> str:
    equities = latest_equities(state)
    ranked = sorted(equities.items(), key=lambda kv: kv[1], reverse=True)
    days = forward_days(state)
    lines = [
        "# Forward Paper Trading 前向模拟盘日报（当下数据）",
        "",
        f"- Run date / 运行日期: {run_date}",
        f"- Inception / 设立: {state['inception_market_date']} "
        f"({state['inception_at_utc']}), 每策略 ${INITIAL_CASH:.2f} 起步",
        f"- Forward days / 前向天数: {days}（已记账交易日）",
        f"- Last processed / 已记账至: {state['last_processed_date']}",
        f"- Signal locked / 已锁定信号日: {state['signal_date']}，"
        "下一根日线开盘成交",
        f"- Mark prices / 当下标记价: "
        + ", ".join(f"{s}={mark_prices[s]}" for s in SYMBOLS)
        + f"（{mark_date}）",
        f"- Costs / 成本: 手续费{FEE_BPS}bps+滑点{SLIPPAGE_BPS}bps（单边）",
        "- 纯模拟：不连券商、不下真单。回测收益不计入本账户；"
        "净值只由设立日之后的当下行情逐日记账形成。",
        "",
        "## Leaderboard 排行榜（前向净值，$100起步）",
        "",
        "| Rank | Strategy 策略 | Equity $ | P&L $ | 当下标记 $ | 明日目标仓位 |",
        "|---|---|---|---|---|---|",
    ]
    for i, (name, equity) in enumerate(ranked, 1):
        mark_equity = equity_of(state["accounts"][name], mark_prices)
        weights = state["pending_weights"].get(name, {})
        wtxt = ", ".join(f"{s}:{weights.get(s, 0):.0%}" for s in SYMBOLS)
        tag = " ★主力" if name == state["main_strategy"] else ""
        lines.append(
            f"| {i} | `{name}`{tag} | {equity:.2f} | "
            f"{equity - INITIAL_CASH:+.2f} | {mark_equity:.2f} | {wtxt} |")
    lines += ["", "## Main strategy 主力策略", ""]
    if state["main_strategy"]:
        lines.append(
            f"主力：`{state['main_strategy']}`（自 {state['main_since']}）。"
            f"规则：满{MAIN_MIN_DAYS}天后净值最高者为主力，"
            f"挑战者高出{MAIN_SWITCH_EDGE:.0%}才切换。")
    else:
        lines.append(
            f"尚未产生主力：前向满{MAIN_MIN_DAYS}个交易日后，"
            f"净值最高者自动成为主力（当前 {days} 天，"
            f"暂领先 `{ranked[0][0]}` ${ranked[0][1]:.2f}，仅为暂定）。")
    lines += ["",
              "自己的策略通道由此形成：信号规则预先写死、逐日记账、"
              "主力只按净值规则切换，不临场改参数追涨杀跌。", ""]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--status", action="store_true",
                    help="only print state, do not advance")
    args = ap.parse_args(argv)
    today_market = datetime.now(MARKET_TZ).date().isoformat()
    bars_all = fetch_bars()
    bars_done = completed_bars(bars_all, today_market)
    last_completed = max(b.date for b in bars_done[SYMBOLS[0]])
    mark_prices = {s: bars_all[s][-1].close for s in SYMBOLS}
    mark_date = bars_all[SYMBOLS[0]][-1].date

    if os.path.exists(STATE_PATH):
        with open(STATE_PATH) as f:
            state = json.load(f)
    else:
        pending = signals_for(bars_done, last_completed)
        state = new_state(today_market, last_completed, pending)
        print(f"inception: {today_market}, first signal {last_completed}, "
              f"execute not before {state['execute_not_before']}")

    ledger_rows, trade_rows = [], []
    if not args.status:
        ledger_rows, trade_rows = process_new_days(state, bars_done)
        append_csv(LEDGER_PATH, ledger_rows,
                   ["date", "strategy", "equity", "pnl_vs_100", "cash",
                    "positions", "close_prices", "executed_signal_date"])
        append_csv(TRADES_PATH, trade_rows,
                   ["date", "strategy", "symbol", "side", "shares", "price",
                    "notional", "cost", "signal_date", "target_weight"])
        with open(STATE_PATH, "w") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)

    run_date = datetime.now(timezone.utc).date().isoformat()
    report = report_markdown(state, mark_prices, mark_date, run_date)
    out_dir = os.path.join(HERE, "reports")
    os.makedirs(out_dir, exist_ok=True)
    for path in (os.path.join(out_dir, f"forward-{run_date}.md"),
                 os.path.join(out_dir, "forward-latest.md")):
        with open(path, "w") as f:
            f.write(report)
    print(report)
    print(f"new ledger rows: {len(ledger_rows)}, trades: {len(trade_rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
