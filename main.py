#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
us-stock-quant-backtest —— 十大高手，一台机器（纯 Python 标准库，零依赖）

Ten legendary investors, one backtesting machine. Rules-based, long-only
interpretations of the frameworks of Buffett, Munger, Graham, Soros,
Druckenmiller, Rogers, Livermore, O'Neil, Darvas and Lynch — plus ten
classic technical strategies — plus two fundamental value strategies
(Buffett-style DCF, Munger-style quality-at-a-fair-price and Graham-style margin of safety). Next-bar
execution (no lookahead),
commissions + slippage, full performance metrics, parameter sweeps,
walk-forward validation and Monte Carlo resampling. Bring your own
OHLCV CSV.

说明：十大高手策略是把公开投资框架翻译成价格规则的“致敬版”近似，
不是大师本人的公式，更不代表本人背书；基本面判断（护城河、财报、
宏观）无法只靠 K 线复刻，详见 README 的诚实声明。

设计原则（与作者的交易纪律一致）：
- 两阶段：前期 50 美元现金账户只做多（仓位 0/1）；后期净值达到 IBKR 保证金门槛
  2,000 美元后，才在模拟里启用做空/多空策略（仓位 -1/0/1）。本工具不连券商、不下真单。
- 信号在第 i 根 K 线收盘后产生，第 i+1 根开盘成交，杜绝未来函数。
- 手续费与滑点按基点（bps）计入每笔成交，回测结果不自欺欺人。
- 回测好看不等于能赚钱：内置参数扫描的过拟合警告、走步验证与蒙特卡洛。

用法见 README.md；无参数运行会用内置合成数据跑一个演示回测。
本工具仅供学习研究，不构成投资建议。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence

TRADING_DAYS = 252
EPS = 1e-12
# IBKR 官方股票保证金页（香港居民/美股，2026-12-21 核查）：
# 所有保证金账户至少 USD 2,000 才能交易；空头交易最低初始保证金 USD 2,000。
IBKR_MARGIN_MIN_EQUITY_USD = 2_000.0
PHASE1_CASH_USD = 50.0


# --------------------------------------------------------------------------
# 数据层
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Bar:
    """一根日 K 线。date 为 ISO 日期字符串 YYYY-MM-DD。"""
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass
class Trade:
    """一笔完整的往返交易（买入到卖出）。"""
    entry_date: str
    entry_price: float
    exit_date: str
    exit_price: float
    shares: float
    pnl: float
    return_pct: float
    holding_days: int
    exit_reason: str = "signal"


@dataclass
class BacktestResult:
    strategy: str
    params: dict
    initial_cash: float
    final_equity: float
    equity_curve: list  # [(date, equity), ...]
    trades: list = field(default_factory=list)
    exposure: float = 0.0        # 持仓天数占比 0~1
    turnover: float = 0.0        # 总成交额 / 初始资金
    total_costs: float = 0.0     # 手续费+滑点合计（美元）
    metrics: dict = field(default_factory=dict)


def _parse_float(value, field_name: str, line_no: int) -> float:
    try:
        return float(str(value).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        raise ValueError(f"第 {line_no} 行字段 {field_name} 不是数字: {value!r}")


def load_csv(path: str | Path) -> list[Bar]:
    """读取 OHLCV CSV。

    支持常见表头（大小写不敏感）：date/Date, open, high, low, close
    （或 adj close / adj_close 优先于 close), volume 可缺省。
    日期支持 YYYY-MM-DD、YYYY/MM/DD、MM/DD/YYYY。
    返回按日期升序、去重后的 K 线；价格非正或 high<low 的行报错。
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"找不到数据文件: {path}")
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise ValueError("CSV 没有表头")
        headers = {h.strip().lower(): h for h in reader.fieldnames if h}

        def pick(*names: str) -> Optional[str]:
            for n in names:
                if n in headers:
                    return headers[n]
            return None

        c_date = pick("date", "datetime", "time", "日期")
        c_open = pick("open", "开盘")
        c_high = pick("high", "最高")
        c_low = pick("low", "最低")
        c_close = pick("adj close", "adj_close", "adjclose", "close", "收盘")
        c_vol = pick("volume", "vol", "成交量")
        missing = [n for n, c in
                   [("date", c_date), ("open", c_open), ("high", c_high),
                    ("low", c_low), ("close", c_close)] if c is None]
        if missing:
            raise ValueError(f"CSV 缺少必要列: {', '.join(missing)}"
                             f"（现有列: {reader.fieldnames}）")
        bars: list[Bar] = []
        for i, row in enumerate(reader, start=2):
            raw_date = str(row[c_date]).strip()
            if not raw_date:
                continue
            iso = _normalize_date(raw_date, i)
            o = _parse_float(row[c_open], "open", i)
            h = _parse_float(row[c_high], "high", i)
            lo = _parse_float(row[c_low], "low", i)
            c = _parse_float(row[c_close], "close", i)
            v = _parse_float(row[c_vol], "volume", i) if c_vol and row.get(c_vol) else 0.0
            if min(o, h, lo, c) <= 0:
                raise ValueError(f"第 {i} 行价格必须为正: {row}")
            if h < max(o, c, lo) or lo > min(o, c, h):
                raise ValueError(f"第 {i} 行 OHLC 不自洽（high/low 与开收盘矛盾）: {row}")
            bars.append(Bar(iso, o, h, lo, c, v))
    if len(bars) < 2:
        raise ValueError("数据太少，至少需要 2 根 K 线")
    bars.sort(key=lambda b: b.date)
    deduped: list[Bar] = []
    for b in bars:
        if deduped and deduped[-1].date == b.date:
            deduped[-1] = b  # 同日重复保留最后一行
        else:
            deduped.append(b)
    return deduped


def _normalize_date(raw: str, line_no: int) -> str:
    raw = raw.split(" ")[0].strip()
    for sep, order in (("-", "ymd"), ("/", None)):
        if sep in raw:
            parts = raw.split(sep)
            if len(parts) != 3:
                break
            try:
                nums = [int(p) for p in parts]
            except ValueError:
                break
            if order == "ymd" or nums[0] > 31:
                y, m, d = nums
            else:  # MM/DD/YYYY
                m, d, y = nums
            try:
                return date(y, m, d).isoformat()
            except ValueError:
                break
    raise ValueError(f"第 {line_no} 行日期格式无法识别: {raw!r}（支持 YYYY-MM-DD）")


def write_csv(bars: Sequence[Bar], path: str | Path) -> None:
    with Path(path).open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "open", "high", "low", "close", "volume"])
        for b in bars:
            w.writerow([b.date, f"{b.open:.4f}", f"{b.high:.4f}",
                        f"{b.low:.4f}", f"{b.close:.4f}", int(b.volume)])


def generate_demo_bars(n: int = 750, seed: int = 42,
                       start_price: float = 100.0) -> list[Bar]:
    """生成合成演示数据（虚构，非真实行情）。

    带趋势切换的几何布朗运动：牛/熊/震荡三段交替，
    让均线、RSI 等策略在演示里有可看的差异。跳过周末。
    """
    rng = random.Random(seed)
    bars: list[Bar] = []
    price = start_price
    day = date(2021, 1, 4)  # 周一
    regimes = [(0.0012, 0.012), (-0.0010, 0.020), (0.0002, 0.009),
               (0.0015, 0.014), (-0.0006, 0.017), (0.0009, 0.011)]
    while len(bars) < n:
        if day.weekday() < 5:
            drift, vol = regimes[(len(bars) // 125) % len(regimes)]
            open_ = price * math.exp(rng.gauss(0, vol * 0.3))
            close = open_ * math.exp(rng.gauss(drift, vol))
            high = max(open_, close) * math.exp(abs(rng.gauss(0, vol * 0.4)))
            low = min(open_, close) * math.exp(-abs(rng.gauss(0, vol * 0.4)))
            volume = int(rng.uniform(5e5, 3e6) * (1 + abs(close / open_ - 1) * 20))
            bars.append(Bar(day.isoformat(), open_, high, low, close, volume))
            price = close
        day += timedelta(days=1)
    return bars


# --------------------------------------------------------------------------
# 技术指标（输入收盘价序列，输出等长序列，前导不足处为 None）
# --------------------------------------------------------------------------

def sma(values: Sequence[float], window: int) -> list[Optional[float]]:
    if window <= 0:
        raise ValueError("window 必须为正")
    out: list[Optional[float]] = [None] * len(values)
    total = 0.0
    for i, v in enumerate(values):
        total += v
        if i >= window:
            total -= values[i - window]
        if i >= window - 1:
            out[i] = total / window
    return out


def ema(values: Sequence[float], window: int) -> list[Optional[float]]:
    if window <= 0:
        raise ValueError("window 必须为正")
    out: list[Optional[float]] = [None] * len(values)
    if len(values) < window:
        return out
    k = 2.0 / (window + 1)
    prev = sum(values[:window]) / window
    out[window - 1] = prev
    for i in range(window, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def rsi(values: Sequence[float], window: int = 14) -> list[Optional[float]]:
    """Wilder 平滑 RSI，0~100。"""
    out: list[Optional[float]] = [None] * len(values)
    if len(values) <= window:
        return out
    gains = losses = 0.0
    for i in range(1, window + 1):
        diff = values[i] - values[i - 1]
        gains += max(diff, 0.0)
        losses += max(-diff, 0.0)
    avg_gain, avg_loss = gains / window, losses / window
    out[window] = 100.0 if avg_loss < EPS else 100 - 100 / (1 + avg_gain / avg_loss)
    for i in range(window + 1, len(values)):
        diff = values[i] - values[i - 1]
        avg_gain = (avg_gain * (window - 1) + max(diff, 0.0)) / window
        avg_loss = (avg_loss * (window - 1) + max(-diff, 0.0)) / window
        out[i] = 100.0 if avg_loss < EPS else 100 - 100 / (1 + avg_gain / avg_loss)
    return out


def macd(values: Sequence[float], fast: int = 12, slow: int = 26,
         signal: int = 9) -> tuple[list, list, list]:
    """返回 (DIF, DEA, 柱)。柱 = DIF - DEA。"""
    ef, es = ema(values, fast), ema(values, slow)
    dif: list[Optional[float]] = [
        (a - b) if a is not None and b is not None else None
        for a, b in zip(ef, es)]
    dea: list[Optional[float]] = [None] * len(values)
    hist: list[Optional[float]] = [None] * len(values)
    valid = [i for i, v in enumerate(dif) if v is not None]
    if len(valid) >= signal:
        start = valid[0]
        seed = [dif[i] for i in range(start, start + signal)]
        prev = sum(seed) / signal
        dea[start + signal - 1] = prev
        k = 2.0 / (signal + 1)
        for i in range(start + signal, len(values)):
            prev = dif[i] * k + prev * (1 - k)
            dea[i] = prev
        for i in range(len(values)):
            if dif[i] is not None and dea[i] is not None:
                hist[i] = dif[i] - dea[i]
    return dif, dea, hist


def bollinger(values: Sequence[float], window: int = 20,
              num_std: float = 2.0) -> tuple[list, list, list]:
    """返回 (上轨, 中轨, 下轨)，标准差用总体口径。"""
    mid = sma(values, window)
    upper: list[Optional[float]] = [None] * len(values)
    lower: list[Optional[float]] = [None] * len(values)
    for i in range(window - 1, len(values)):
        chunk = values[i - window + 1:i + 1]
        sd = statistics.pstdev(chunk)
        upper[i] = mid[i] + num_std * sd
        lower[i] = mid[i] - num_std * sd
    return upper, mid, lower


def atr(bars: Sequence[Bar], window: int = 14) -> list[Optional[float]]:
    """Wilder ATR（真实波幅均值），衡量波动，用于止损距离参考。"""
    out: list[Optional[float]] = [None] * len(bars)
    if len(bars) <= window:
        return out
    trs = []
    for i in range(1, len(bars)):
        b, prev_close = bars[i], bars[i - 1].close
        trs.append(max(b.high - b.low, abs(b.high - prev_close),
                       abs(b.low - prev_close)))
    prev = sum(trs[:window]) / window
    out[window] = prev
    for i in range(window, len(trs)):
        prev = (prev * (window - 1) + trs[i]) / window
        out[i + 1] = prev
    return out


def momentum(values: Sequence[float], window: int = 60) -> list[Optional[float]]:
    """过去 window 日收益率。"""
    out: list[Optional[float]] = [None] * len(values)
    for i in range(window, len(values)):
        if values[i - window] > 0:
            out[i] = values[i] / values[i - window] - 1
    return out


def rolling_volatility(values: Sequence[float],
                       window: int = 20) -> list[Optional[float]]:
    """年化滚动波动率（日收益标准差 × √252）。"""
    out: list[Optional[float]] = [None] * len(values)
    rets = [None] + [values[i] / values[i - 1] - 1
                     for i in range(1, len(values))]
    for i in range(window, len(values)):
        chunk = [r for r in rets[i - window + 1:i + 1] if r is not None]
        if len(chunk) == window:
            out[i] = statistics.pstdev(chunk) * math.sqrt(TRADING_DAYS)
    return out


def donchian(bars: Sequence[Bar], window: int = 20) -> tuple[list, list]:
    """唐奇安通道：过去 window 日（不含当日）最高/最低，避免未来函数。"""
    upper: list[Optional[float]] = [None] * len(bars)
    lower: list[Optional[float]] = [None] * len(bars)
    for i in range(window, len(bars)):
        chunk = bars[i - window:i]
        upper[i] = max(b.high for b in chunk)
        lower[i] = min(b.low for b in chunk)
    return upper, lower


# --------------------------------------------------------------------------
# 策略：输入 K 线，输出目标仓位序列（0=空仓, 1=满仓），与 K 线等长。
# 第 i 个信号在第 i 根收盘后已知，引擎在第 i+1 根开盘执行。
# --------------------------------------------------------------------------

def _closes(bars: Sequence[Bar]) -> list[float]:
    return [b.close for b in bars]


def strat_buy_hold(bars, **_) -> list[float]:
    return [1.0] * len(bars)


def _cross_strategy(fast_line, slow_line) -> list[float]:
    out, holding = [], 0.0
    for f, s in zip(fast_line, slow_line):
        if f is not None and s is not None:
            holding = 1.0 if f > s else 0.0
        out.append(holding)
    return out


def strat_sma_cross(bars, fast: int = 20, slow: int = 60, **_) -> list[float]:
    if fast >= slow:
        raise ValueError("fast 必须小于 slow")
    c = _closes(bars)
    return _cross_strategy(sma(c, fast), sma(c, slow))


def strat_ema_cross(bars, fast: int = 12, slow: int = 26, **_) -> list[float]:
    if fast >= slow:
        raise ValueError("fast 必须小于 slow")
    c = _closes(bars)
    return _cross_strategy(ema(c, fast), ema(c, slow))


def strat_price_above_sma(bars, window: int = 200, **_) -> list[float]:
    """趋势过滤：价格在 N 日均线上方才持有（经典 200 日线法则）。"""
    c = _closes(bars)
    line = sma(c, window)
    return [1.0 if m is not None and c[i] > m else 0.0
            for i, m in enumerate(line)]


def strat_rsi_mean_reversion(bars, window: int = 14, oversold: float = 30,
                             exit_level: float = 55, **_) -> list[float]:
    """RSI 超卖买入、回到 exit_level 卖出。震荡市有效，单边下跌会接刀。"""
    values = rsi(_closes(bars), window)
    out, holding = [], 0.0
    for v in values:
        if v is not None:
            if holding == 0.0 and v < oversold:
                holding = 1.0
            elif holding == 1.0 and v > exit_level:
                holding = 0.0
        out.append(holding)
    return out


def strat_macd(bars, fast: int = 12, slow: int = 26, signal: int = 9,
               **_) -> list[float]:
    dif, dea, _ = macd(_closes(bars), fast, slow, signal)
    return _cross_strategy(dif, dea)


def strat_bollinger_reversion(bars, window: int = 20, num_std: float = 2.0,
                              **_) -> list[float]:
    """跌破下轨买入，回到中轨卖出。"""
    c = _closes(bars)
    upper, mid, lower = bollinger(c, window, num_std)
    out, holding = [], 0.0
    for i in range(len(bars)):
        if lower[i] is not None:
            if holding == 0.0 and c[i] < lower[i]:
                holding = 1.0
            elif holding == 1.0 and c[i] >= mid[i]:
                holding = 0.0
        out.append(holding)
    return out


def strat_momentum(bars, window: int = 120, threshold: float = 0.0,
                   **_) -> list[float]:
    """动量：过去 window 日涨幅为正才持有（时间序列动量）。"""
    mom = momentum(_closes(bars), window)
    return [1.0 if m is not None and m > threshold else 0.0 for m in mom]


def strat_donchian_breakout(bars, entry: int = 20, exit_: int = 10,
                            **_) -> list[float]:
    """海龟式突破：突破 entry 日新高买入，跌破 exit 日新低卖出。"""
    up, _ = donchian(bars, entry)
    _, low = donchian(bars, exit_)
    out, holding = [], 0.0
    for i, b in enumerate(bars):
        if holding == 0.0 and up[i] is not None and b.close > up[i]:
            holding = 1.0
        elif holding == 1.0 and low[i] is not None and b.close < low[i]:
            holding = 0.0
        out.append(holding)
    return out


def strat_dual_filter(bars, fast: int = 20, slow: int = 60,
                      trend: int = 200, **_) -> list[float]:
    """双重过滤：均线金叉 且 价格在长期均线上方，才持有。"""
    cross = strat_sma_cross(bars, fast, slow)
    trend_sig = strat_price_above_sma(bars, trend)
    return [1.0 if a == 1.0 and b == 1.0 else 0.0
            for a, b in zip(cross, trend_sig)]


# --------------------------------------------------------------------------
# 十大高手策略（致敬版）：把公开框架翻译成只用 OHLCV 的价格规则。
# 3 价值（巴菲特/芒格/格雷厄姆）+ 3 宏观趋势（索罗斯/德鲁肯米勒/罗杰斯）
# + 3 短线（利弗莫尔/欧奈尔/达瓦斯）+ 1 成长（林奇）。
# 阈值是可调的示例参数，不是大师公布的公式；只做多、不加杠杆、不做空。
# --------------------------------------------------------------------------

def _prior_high(bars, window: int) -> list[Optional[float]]:
    """过去 window 日（不含当日）最高价，突破判断无未来函数。"""
    out: list[Optional[float]] = [None] * len(bars)
    for i in range(window, len(bars)):
        out[i] = max(b.high for b in bars[i - window:i])
    return out


def _prior_low(bars, window: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(bars)
    for i in range(window, len(bars)):
        out[i] = min(b.low for b in bars[i - window:i])
    return out


def _drawdown_from_high(closes, window: int = 250) -> list[Optional[float]]:
    """距过去 window 日（含当日）最高收盘的回撤，0~-1。"""
    out: list[Optional[float]] = [None] * len(closes)
    for i in range(len(closes)):
        chunk = closes[max(0, i - window + 1):i + 1]
        if len(chunk) >= 60:  # 至少 60 根才谈“距高点”
            out[i] = closes[i] / max(chunk) - 1
    return out


def _volume_ratio(bars, window: int = 20) -> list[Optional[float]]:
    """当日量 / 过去 window 日（不含当日）平均量。无量数据时为 None。"""
    out: list[Optional[float]] = [None] * len(bars)
    for i in range(window, len(bars)):
        avg = sum(b.volume for b in bars[i - window:i]) / window
        if avg > 0:
            out[i] = bars[i].volume / avg
    return out


def strat_buffett(bars, trend: int = 200, mom_window: int = 120,
                  max_rsi: float = 72, **_) -> list[float]:
    """巴菲特致敬版：好公司长期持有——价格在 200 日线上方、半年动量为正、
    且未过热（RSI 不超上限）才持有；跌破长期趋势才离场。少交易、吃复利，
    不追高、不恐慌卖。基本面的“护城河”需自己选股，本规则只管进出节奏。"""
    c = _closes(bars)
    line, mom, r = sma(c, trend), momentum(c, mom_window), rsi(c)
    out, holding = [], 0.0
    for i in range(len(bars)):
        if line[i] is not None:
            if holding == 0.0:
                if (c[i] > line[i] and mom[i] is not None and mom[i] > 0
                        and (r[i] is None or r[i] < max_rsi)):
                    holding = 1.0
            elif c[i] < line[i] * 0.97:  # 跌破趋势留 3% 缓冲，防来回打脸
                holding = 0.0
        out.append(holding)
    return out


def strat_munger(bars, dip: float = 0.12, trend: int = 200,
                 **_) -> list[float]:
    """芒格致敬版：坐在屁股上不动——平时空仓等待，只在好资产被错杀时出手：
    距一年高点回撤超过 dip、且 RSI 超卖才买入；买入后长期持有，
    直到价格重新站上 200 日线并接近前高才考虑卖出。交易极少。"""
    c = _closes(bars)
    dd, line, r = _drawdown_from_high(c), sma(c, trend), rsi(c)
    out, holding = [], 0.0
    for i in range(len(bars)):
        if dd[i] is not None and r[i] is not None:
            if holding == 0.0 and dd[i] < -dip and r[i] < 38:
                holding = 1.0
            elif (holding == 1.0 and line[i] is not None
                  and c[i] > line[i] and dd[i] > -0.03):
                holding = 0.0
        out.append(holding)
    return out


def strat_graham(bars, margin: float = 0.25, target: float = 0.30,
                 **_) -> list[float]:
    """格雷厄姆致敬版：安全边际——价格比一年高点便宜 margin 以上才买，
    涨回买入价 +target 或接近前高就卖，赚“便宜到合理”的钱，不恋战。"""
    c = _closes(bars)
    dd, r = _drawdown_from_high(c), rsi(c)
    out, holding, entry = [], 0.0, None
    for i in range(len(bars)):
        if dd[i] is not None:
            if holding == 0.0 and dd[i] < -margin and (r[i] is None or r[i] < 45):
                holding, entry = 1.0, c[i]
            elif holding == 1.0 and entry and (
                    c[i] >= entry * (1 + target) or dd[i] > -0.05):
                holding, entry = 0.0, None
        out.append(holding)
    return out


def strat_soros(bars, mom_window: int = 60, trend: int = 50,
               **_) -> list[float]:
    """索罗斯致敬版：反身性趋势——趋势自我强化时顺势：60 日动量为正且
    价格在 50 日线上方持有，动量转负立刻离场。先保命，再谈对错；
    错了就跑，不跟市场争论。"""
    c = _closes(bars)
    mom, line = momentum(c, mom_window), sma(c, trend)
    return [1.0 if (mom[i] is not None and mom[i] > 0
                    and line[i] is not None and c[i] > line[i]) else 0.0
            for i in range(len(bars))]


def strat_druckenmiller(bars, trend: int = 100, mom_window: int = 90,
                        **_) -> list[float]:
    """德鲁肯米勒致敬版：看准大趋势重仓、错了快砍——价格在 100 日线上方、
    90 日动量强劲、且短期波动收敛（蓄势）时持有；跌破 100 日线无条件走。"""
    c = _closes(bars)
    line, mom = sma(c, trend), momentum(c, mom_window)
    vol_fast, vol_slow = rolling_volatility(c, 20), rolling_volatility(c, 60)
    out, holding = [], 0.0
    for i in range(len(bars)):
        if line[i] is not None:
            if holding == 0.0:
                calm = (vol_fast[i] is None or vol_slow[i] is None
                        or vol_fast[i] <= vol_slow[i] * 1.2)
                if c[i] > line[i] and mom[i] is not None and mom[i] > 0.05 and calm:
                    holding = 1.0
            elif c[i] < line[i]:
                holding = 0.0
        out.append(holding)
    return out


def strat_rogers(bars, trend: int = 200, **_) -> list[float]:
    """罗杰斯致敬版：逆向抄底周期——没人要的时候买：价格在 200 日线下方
    深跌区、RSI 从超卖区拐头向上（跌势衰竭）时买入；回到 200 日线上方卖出。"""
    c = _closes(bars)
    line, r = sma(c, trend), rsi(c)
    dd = _drawdown_from_high(c)
    out, holding = [], 0.0
    for i in range(len(bars)):
        if line[i] is not None and r[i] is not None and i > 0 and r[i - 1] is not None:
            if (holding == 0.0 and c[i] < line[i] and dd[i] is not None
                    and dd[i] < -0.20 and r[i - 1] < 32 <= r[i]):
                holding = 1.0
            elif holding == 1.0 and c[i] > line[i]:
                holding = 0.0
        out.append(holding)
    return out


def strat_livermore(bars, pivot: int = 60, exit_: int = 20,
                    vol_mult: float = 1.3, **_) -> list[float]:
    """利弗莫尔致敬版：关键点突破——突破 60 日新高且放量才追，
    跌破 20 日新低离场。只在市场证明你对的时候加码方向，不抄底。"""
    c = _closes(bars)
    high, low, vr = _prior_high(bars, pivot), _prior_low(bars, exit_), \
        _volume_ratio(bars)
    out, holding = [], 0.0
    for i in range(len(bars)):
        if holding == 0.0 and high[i] is not None and c[i] > high[i] and (
                vr[i] is None or vr[i] >= vol_mult):
            holding = 1.0
        elif holding == 1.0 and low[i] is not None and c[i] < low[i]:
            holding = 0.0
        out.append(holding)
    return out


def strat_oneil(bars, breakout: int = 50, trend: int = 50,
                vol_mult: float = 1.4, **_) -> list[float]:
    """欧奈尔 CANSLIM 致敬版（价格部分）：只买强势股——距一年高点 15% 内、
    突破 50 日新高且成交量放大 40% 以上买入；跌破 50 日线卖出，严守止损纪律。
    财报增速（C/A）需自己筛，本规则只管价格与量。"""
    c = _closes(bars)
    high, line, vr, dd = _prior_high(bars, breakout), sma(c, trend), \
        _volume_ratio(bars), _drawdown_from_high(c)
    out, holding = [], 0.0
    for i in range(len(bars)):
        if holding == 0.0 and high[i] is not None and c[i] > high[i] and (
                dd[i] is None or dd[i] > -0.15) and (
                vr[i] is None or vr[i] >= vol_mult):
            holding = 1.0
        elif holding == 1.0 and line[i] is not None and c[i] < line[i]:
            holding = 0.0
        out.append(holding)
    return out


def strat_darvas(bars, box: int = 20, max_range: float = 0.12,
                **_) -> list[float]:
    """达瓦斯箱体致敬版：股价在箱体内横盘蓄势（20 日振幅收窄），
    突破箱顶买入、跌回箱底下方卖出。只跟随价格本身，不听消息。"""
    c = _closes(bars)
    high, low = _prior_high(bars, box), _prior_low(bars, box)
    out, holding, box_low = [], 0.0, None
    for i in range(len(bars)):
        if high[i] is not None and low[i] is not None and low[i] > 0:
            tight = (high[i] / low[i] - 1) <= max_range
            if holding == 0.0 and tight and c[i] > high[i]:
                holding, box_low = 1.0, low[i]
            elif holding == 1.0 and box_low is not None and c[i] < box_low:
                holding, box_low = 0.0, None
        out.append(holding)
    return out


def strat_lynch(bars, trend: int = 200, pullback: int = 20,
               **_) -> list[float]:
    """林奇致敬版：买你懂的成长股、回调时上车——长期趋势向上（200 日线上方）、
    短期回调到 20 日线附近且 RSI 不过热时买入；跌破 200 日线说明故事变了，离场。"""
    c = _closes(bars)
    line, short, r = sma(c, trend), sma(c, pullback), rsi(c)
    out, holding = [], 0.0
    for i in range(len(bars)):
        if line[i] is not None and short[i] is not None:
            if (holding == 0.0 and c[i] > line[i]
                    and c[i] <= short[i] * 1.02
                    and (r[i] is None or 35 <= r[i] <= 65)):
                holding = 1.0
            elif holding == 1.0 and c[i] < line[i]:
                holding = 0.0
        out.append(holding)
    return out


# --------------------------------------------------------------------------
# 三个价值投资策略（基本面版）：十大高手里价值派的“真估值”版本。
# 上面的 buffett/munger/graham 是只用 K 线的价格版；这里三个直接算内在价值：
#   buffett_value —— 巴菲特式：好公司（ROE 过关）+ DCF 内在价值打折买入
#   munger_value  —— 芒格式：伟大公司（高 ROIC、低负债）+ 合理价格，买后坐着不动
#   graham_value  —— 格雷厄姆式：Graham Number 估值 + 安全边际买入
# 基本面参数（eps/bvps/fcf_per_share/roe）可以传单个数字，也可以传与
# K 线等长的序列（逐日基本面）。传序列时请用“财报披露日之后才出现”
# 的时点数据（point-in-time），否则就是未来函数；传单个数字等于假设
# 整个回测期基本面不变，只适合粗算，结论要打折。默认值是与演示数据
# 配套的虚构示例，跑真实股票务必换成该公司自己的财报数字。
# 只做多、不加杠杆、不做空；估值是模型不是真理，参数一变结论就变。
# --------------------------------------------------------------------------

def graham_number(eps: float, bvps: float) -> Optional[float]:
    """格雷厄姆数：sqrt(22.5 × EPS × 每股净资产)。

    22.5 = 15 倍市盈率 × 1.5 倍市净率，是格雷厄姆给防御型投资者
    的估值上限。EPS 或每股净资产非正时无意义，返回 None。
    """
    if eps is None or bvps is None or eps <= 0 or bvps <= 0:
        return None
    return math.sqrt(22.5 * eps * bvps)


def dcf_intrinsic_value(fcf_per_share: float, growth: float = 0.06,
                        discount_rate: float = 0.10, years: int = 10,
                        terminal_growth: float = 0.025) -> Optional[float]:
    """每股自由现金流折现（DCF）内在价值。

    未来 years 年 FCF 按 growth 增长、按 discount_rate 折现，
    之后用永续增长模型算终值。FCF 非正、或折现率不高于永续
    增长率时返回 None（模型不成立，别硬算）。
    """
    if fcf_per_share is None or fcf_per_share <= 0:
        return None
    if years < 1 or discount_rate <= terminal_growth or discount_rate <= -1:
        return None
    pv = sum(fcf_per_share * (1 + growth) ** t / (1 + discount_rate) ** t
             for t in range(1, years + 1))
    terminal = (fcf_per_share * (1 + growth) ** years
                * (1 + terminal_growth) / (discount_rate - terminal_growth))
    return pv + terminal / (1 + discount_rate) ** years


def _fundamental_series(value, n: int, name: str,
                        default: float) -> list[Optional[float]]:
    """基本面参数统一成等长序列：None 用默认值，数字广播，序列校验长度。"""
    if value is None:
        return [float(default)] * n
    if isinstance(value, (list, tuple)):
        if len(value) != n:
            raise ValueError(f"{name} 序列长度 {len(value)} 与 K 线 {n} 不一致")
        return [None if v is None else float(v) for v in value]
    return [float(value)] * n


def strat_graham_value(bars, eps=None, bvps=None, margin: float = 0.30,
                       sell_at: float = 0.95, **_) -> list[float]:
    """格雷厄姆价值投资（基本面版）：安全边际。

    内在价值 = Graham Number = sqrt(22.5 × EPS × 每股净资产)。
    价格 ≤ 内在价值 × (1 - margin) 才买（默认便宜 30% 以上），
    价格 ≥ 内在价值 × sell_at 卖出（默认回到估值 95% 就走，不恋战）。
    EPS/净资产非正（亏损或资不抵债）时不买、持有则离场——
    格雷厄姆的第一条是别亏钱。
    示例：--param eps=8 --param bvps=50（换成你股票的真实财报数字）。
    """
    if not 0 <= margin < 1:
        raise ValueError("margin 必须在 [0, 1)")
    if sell_at <= 0:
        raise ValueError("sell_at 必须为正")
    n = len(bars)
    eps_s = _fundamental_series(eps, n, "eps", 8.0)
    bvps_s = _fundamental_series(bvps, n, "bvps", 50.0)
    out, holding = [], 0.0
    for i, b in enumerate(bars):
        iv = graham_number(eps_s[i], bvps_s[i])
        if iv is None:
            holding = 0.0
        elif holding == 0.0 and b.close <= iv * (1 - margin):
            holding = 1.0
        elif holding == 1.0 and b.close >= iv * sell_at:
            holding = 0.0
        out.append(holding)
    return out


def strat_buffett_value(bars, fcf_per_share=None, roe=None,
                        growth: float = 0.06, discount_rate: float = 0.10,
                        years: int = 10, terminal_growth: float = 0.025,
                        margin: float = 0.25, min_roe: float = 0.15,
                        sell_at: float = 1.0, **_) -> list[float]:
    """巴菲特价值投资（基本面版）：好公司 + 合理价格。

    两道门槛缺一不可：①质量——ROE ≥ min_roe（默认 15%，护城河的
    粗略代理，财报质量仍要自己看）；②价格——股价 ≤ DCF 内在价值
    × (1 - margin)（默认便宜 25% 以上）。买入后长期持有，股价涨到
    内在价值（sell_at 倍）或 ROE 跌破门槛的八成（好公司变质）才卖。
    示例：--param fcf_per_share=6 --param roe=0.18 --param growth=0.06
    （换成你股票的真实财报数字；growth 别乱填高，DCF 对它极敏感）。
    """
    if not 0 <= margin < 1:
        raise ValueError("margin 必须在 [0, 1)")
    if sell_at <= 0:
        raise ValueError("sell_at 必须为正")
    n = len(bars)
    fcf_s = _fundamental_series(fcf_per_share, n, "fcf_per_share", 6.0)
    roe_s = _fundamental_series(roe, n, "roe", 0.18)
    out, holding = [], 0.0
    for i, b in enumerate(bars):
        iv = dcf_intrinsic_value(fcf_s[i], growth, discount_rate,
                                 years, terminal_growth)
        quality = roe_s[i] is not None and roe_s[i] >= min_roe
        if iv is None:
            holding = 0.0
        elif holding == 0.0 and quality and b.close <= iv * (1 - margin):
            holding = 1.0
        elif holding == 1.0 and (b.close >= iv * sell_at
                                 or roe_s[i] is None
                                 or roe_s[i] < min_roe * 0.8):
            holding = 0.0
        out.append(holding)
    return out


def munger_inversion_check(roic, debt_to_equity, fcf_per_share,
                           min_roic: float = 0.20,
                           max_debt_to_equity: float = 0.50) -> list[str]:
    """芒格逆向思维清单：先想什么会让这笔投资变蠢，逐条排除。

    返回没过关的理由列表，空列表 = 过关。查三件蠢事：赚钱能力
    平庸（ROIC 不够高）、靠借钱撑场面（负债权益比太高）、
    账面利润变不成现金（每股自由现金流非正）。数据缺失也算没过关——
    芒格说不知道就别下注。
    """
    reasons = []
    if roic is None:
        reasons.append("ROIC 缺失：不知道它赚不赚钱")
    elif roic < min_roic:
        reasons.append(f"ROIC {roic:.0%} < {min_roic:.0%}：赚钱能力平庸")
    if debt_to_equity is None:
        reasons.append("负债权益比缺失：不知道它欠多少钱")
    elif debt_to_equity > max_debt_to_equity:
        reasons.append(
            f"负债权益比 {debt_to_equity:.2f} > {max_debt_to_equity:.2f}：杠杆太高")
    if fcf_per_share is None or fcf_per_share <= 0:
        reasons.append("每股自由现金流非正：利润变不成现金")
    return reasons


def strat_munger_value(bars, fcf_per_share=None, roic=None,
                       debt_to_equity=None, growth: float = 0.05,
                       discount_rate: float = 0.10, years: int = 10,
                       terminal_growth: float = 0.025,
                       margin: float = 0.10, min_roic: float = 0.20,
                       max_debt_to_equity: float = 0.50,
                       sell_at: float = 1.15, **_) -> list[float]:
    """芒格价值投资（基本面版）：伟大公司 + 合理价格，买后坐着不动。

    和巴菲特版的区别在芒格的两句话：①“以合理价格买伟大公司，
    胜过以便宜价格买平庸公司”——质量门槛更严（ROIC ≥ 20% 且
    负债权益比 ≤ 0.5，先过逆向清单排除蠢事），价格只要求比 DCF
    内在价值便宜 10%（合理价即可，不等大甩卖）；②“大钱在等待中
    赚”——买入后坐着不动，股价涨到内在价值 1.15 倍（明显高估）
    或质量变质（ROIC 跌破门槛七成、负债涨过上限 1.5 倍）才卖，
    涨到内在价值本身不卖。交易比巴菲特版更少。
    示例：--param fcf_per_share=6 --param roic=0.25 --param debt_to_equity=0.3
    （换成你股票的真实财报数字；ROIC 看多年平均，别拿单年峰值糊弄自己）。
    """
    if not 0 <= margin < 1:
        raise ValueError("margin 必须在 [0, 1)")
    if sell_at <= 0:
        raise ValueError("sell_at 必须为正")
    if min_roic < 0 or max_debt_to_equity < 0:
        raise ValueError("min_roic / max_debt_to_equity 不能为负")
    n = len(bars)
    fcf_s = _fundamental_series(fcf_per_share, n, "fcf_per_share", 6.0)
    roic_s = _fundamental_series(roic, n, "roic", 0.25)
    debt_s = _fundamental_series(debt_to_equity, n, "debt_to_equity", 0.30)
    out, holding = [], 0.0
    for i, b in enumerate(bars):
        iv = dcf_intrinsic_value(fcf_s[i], growth, discount_rate,
                                 years, terminal_growth)
        clean = not munger_inversion_check(
            roic_s[i], debt_s[i], fcf_s[i], min_roic, max_debt_to_equity)
        broken = (roic_s[i] is None or roic_s[i] < min_roic * 0.7
                  or debt_s[i] is None
                  or debt_s[i] > max_debt_to_equity * 1.5)
        if iv is None:
            holding = 0.0
        elif holding == 0.0 and clean and b.close <= iv * (1 - margin):
            holding = 1.0
        elif holding == 1.0 and (b.close >= iv * sell_at or broken):
            holding = 0.0
        out.append(holding)
    return out


# --------------------------------------------------------------------------
# 后期做空 / 多空策略（仅模拟；净值 >= USD 2,000 保证金阶段才允许运行）
# 信号 -1 = 做空目标仓位，0 = 空仓，1 = 做多。现金阶段引擎会拒绝负信号。
# --------------------------------------------------------------------------

def strat_short_trend(bars, trend: int = 200, mom_window: int = 60, **_) -> list[float]:
    """做空趋势：跌破长期均线且动量为负才做空，站回均线平空。"""
    closes = _closes(bars)
    line = sma(closes, trend)
    mom = momentum(closes, mom_window)
    out, holding = [], 0.0
    for i, c in enumerate(closes):
        if line[i] is not None and mom[i] is not None:
            if holding == 0.0 and c < line[i] and mom[i] < 0:
                holding = -1.0
            elif holding == -1.0 and c > line[i]:
                holding = 0.0
        out.append(holding)
    return out


def strat_short_breakdown(bars, entry: int = 20, exit_: int = 10, **_) -> list[float]:
    """做空破位：跌破 N 日低点做空，站回短高点平空（唐奇安反向）。"""
    lows = _prior_low(bars, entry)
    highs = _prior_high(bars, exit_)
    out, holding = [], 0.0
    for i, b in enumerate(bars):
        if holding == 0.0 and lows[i] is not None and b.close < lows[i]:
            holding = -1.0
        elif holding == -1.0 and highs[i] is not None and b.close > highs[i]:
            holding = 0.0
        out.append(holding)
    return out


def strat_short_overbought(bars, window: int = 14, overbought: float = 75,
                           exit_rsi: float = 50, trend: int = 200, **_) -> list[float]:
    """做空超买回归：长期趋势向下时 RSI 超买反弹才做空，RSI 回中性平空。"""
    closes = _closes(bars)
    r = rsi(closes, window)
    line = sma(closes, trend)
    out, holding = [], 0.0
    for i, c in enumerate(closes):
        if r[i] is not None and line[i] is not None:
            if holding == 0.0 and c < line[i] and r[i] >= overbought:
                holding = -1.0
            elif holding == -1.0 and r[i] <= exit_rsi:
                holding = 0.0
        out.append(holding)
    return out


def strat_long_short_trend(bars, trend: int = 200, mom_window: int = 60, **_) -> list[float]:
    """多空趋势：均线上方+动量正做多，下方+动量负做空，其余空仓。"""
    closes = _closes(bars)
    line = sma(closes, trend)
    mom = momentum(closes, mom_window)
    out = []
    for i, c in enumerate(closes):
        if line[i] is None or mom[i] is None:
            out.append(0.0)
        elif c > line[i] and mom[i] > 0:
            out.append(1.0)
        elif c < line[i] and mom[i] < 0:
            out.append(-1.0)
        else:
            out.append(0.0)
    return out


SHORT_STRATEGIES = ["short_trend", "short_breakdown",
                    "short_overbought", "long_short_trend"]
SHORT_INFO = {
    "short_trend": "做空趋势（跌破长期均线+负动量）",
    "short_breakdown": "做空破位（跌破 N 日低点）",
    "short_overbought": "做空超买回归（下降趋势中 RSI 超买反弹）",
    "long_short_trend": "多空趋势（上多下空，信号 -1/0/1）",
}
SHORT_STRATEGY_FUNCS: dict[str, Callable] = {
    "short_trend": strat_short_trend,
    "short_breakdown": strat_short_breakdown,
    "short_overbought": strat_short_overbought,
    "long_short_trend": strat_long_short_trend,
}


def staged_plan() -> dict:
    """两阶段资金计划（前期现金只做多，后期保证金才模拟做空）。"""
    return {
        "phase1_cash_usd": PHASE1_CASH_USD,
        "phase1_mode": "cash_long_only",
        "ibkr_margin_min_equity_usd": IBKR_MARGIN_MIN_EQUITY_USD,
        "phase2_mode": "margin_long_short_simulation_only",
        "short_strategies": list(SHORT_STRATEGIES),
        "live_trading": False,
    }


VALUE_STRATEGIES = ["buffett_value", "munger_value", "graham_value"]

VALUE_INFO = {
    "buffett_value": ("Warren Buffett 巴菲特价值投资", "价值投资",
                      "好公司（ROE 过关）+ DCF 内在价值打折买入，长期持有"),
    "munger_value": ("Charlie Munger 芒格价值投资", "价值投资",
                     "伟大公司（高 ROIC、低负债）合理价买入，坐着不动"),
    "graham_value": ("Benjamin Graham 格雷厄姆价值投资", "价值投资",
                     "Graham Number 估值，安全边际够厚才买，回到估值就卖"),
}


MASTER_STRATEGIES = ["buffett", "munger", "graham", "soros",
                     "druckenmiller", "rogers", "livermore", "oneil",
                     "darvas", "lynch"]

MASTER_INFO = {
    "buffett": ("Warren Buffett 巴菲特", "价值",
                "好公司长期持有，跌破长期趋势才走"),
    "munger": ("Charlie Munger 芒格", "价值",
               "平时不动，好资产被错杀才出手"),
    "graham": ("Benjamin Graham 格雷厄姆", "价值",
               "安全边际：够便宜才买，回到合理价就卖"),
    "soros": ("George Soros 索罗斯", "宏观趋势",
              "反身性顺势，动量转负立刻跑"),
    "druckenmiller": ("Stanley Druckenmiller 德鲁肯米勒", "宏观趋势",
                      "大趋势重仓，跌破趋势线无条件砍"),
    "rogers": ("Jim Rogers 罗杰斯", "宏观逆向",
               "没人要时抄底，跌势衰竭才进"),
    "livermore": ("Jesse Livermore 利弗莫尔", "短线",
                  "关键点放量突破才追，不抄底"),
    "oneil": ("William O'Neil 欧奈尔", "短线",
              "CANSLIM 价格版：强势股放量突破"),
    "darvas": ("Nicolas Darvas 达瓦斯", "短线",
               "箱体横盘蓄势，突破箱顶买入"),
    "lynch": ("Peter Lynch 林奇", "成长",
              "成长股回调上车，故事变了就走"),
}


STRATEGIES: dict[str, Callable] = {
    "buy_hold": strat_buy_hold,
    "sma_cross": strat_sma_cross,
    "ema_cross": strat_ema_cross,
    "price_above_sma": strat_price_above_sma,
    "rsi_reversion": strat_rsi_mean_reversion,
    "macd": strat_macd,
    "bollinger": strat_bollinger_reversion,
    "momentum": strat_momentum,
    "donchian": strat_donchian_breakout,
    "dual_filter": strat_dual_filter,
    # 十大高手致敬版
    "buffett": strat_buffett,
    "munger": strat_munger,
    "graham": strat_graham,
    "soros": strat_soros,
    "druckenmiller": strat_druckenmiller,
    "rogers": strat_rogers,
    "livermore": strat_livermore,
    "oneil": strat_oneil,
    "darvas": strat_darvas,
    "lynch": strat_lynch,
    # 三个价值投资（基本面版）
    "buffett_value": strat_buffett_value,
    "munger_value": strat_munger_value,
    "graham_value": strat_graham_value,
}

STRATEGY_DESCRIPTIONS = {
    "buy_hold": "买入持有（基准）",
    "sma_cross": "双均线交叉（趋势跟踪）",
    "ema_cross": "EMA 交叉（更快响应）",
    "price_above_sma": "价格在长期均线上方持有（趋势过滤）",
    "rsi_reversion": "RSI 超卖均值回归",
    "macd": "MACD 金叉死叉",
    "bollinger": "布林带下轨回归",
    "momentum": "时间序列动量",
    "donchian": "唐奇安通道突破（海龟式）",
    "dual_filter": "均线金叉 + 长期趋势双重过滤",
    **{k: f"{v[0]}（{v[1]}）：{v[2]}" for k, v in MASTER_INFO.items()},
    **{k: f"{v[0]}（{v[1]}）：{v[2]}" for k, v in VALUE_INFO.items()},
    **SHORT_INFO,
}


# --------------------------------------------------------------------------
# 回测引擎
# --------------------------------------------------------------------------

@dataclass
class BacktestConfig:
    initial_cash: float = 100_000.0
    commission_bps: float = 5.0    # 单边佣金，基点（5 = 0.05%）
    slippage_bps: float = 2.0      # 单边滑点，基点
    position_fraction: float = 1.0  # 满仓时投入权益的比例 0~1
    stop_loss_pct: Optional[float] = None    # 如 0.08 = 跌 8% 止损
    take_profit_pct: Optional[float] = None  # 如 0.25 = 涨 25% 止盈
    risk_free_rate: float = 0.04   # 年化无风险利率（算 Sharpe 用）
    account_mode: str = "cash"     # cash=前期只做多；margin=后期可模拟做空
    margin_min_equity: float = IBKR_MARGIN_MIN_EQUITY_USD
    short_initial_margin_pct: float = 0.50   # 模拟假设：隔夜初始保证金 50%
    short_maintenance_margin_pct: float = 0.30  # 模拟假设：维持保证金 30%
    short_borrow_fee_annual: float = 0.01    # 借券费年化假设 1%（实际逐股不同）

    def validate(self) -> None:
        if self.initial_cash <= 0:
            raise ValueError("initial_cash 必须为正")
        if not 0 < self.position_fraction <= 1:
            raise ValueError("position_fraction 必须在 (0, 1]")
        if self.commission_bps < 0 or self.slippage_bps < 0:
            raise ValueError("佣金/滑点不能为负")
        if self.account_mode not in ("cash", "margin"):
            raise ValueError("account_mode 只能是 cash 或 margin")
        if self.account_mode == "margin" and self.initial_cash < self.margin_min_equity:
            raise ValueError(
                f"保证金阶段净值至少 USD {self.margin_min_equity:,.0f}"
                f"（IBKR 门槛），当前 {self.initial_cash:,.2f} 只能现金只做多")
        if not 0 < self.short_initial_margin_pct <= 1:
            raise ValueError("short_initial_margin_pct 必须在 (0, 1]")
        if not 0 < self.short_maintenance_margin_pct <= 1:
            raise ValueError("short_maintenance_margin_pct 必须在 (0, 1]")
        if self.short_borrow_fee_annual < 0:
            raise ValueError("short_borrow_fee_annual 不能为负")
        for name, v in (("stop_loss_pct", self.stop_loss_pct),
                        ("take_profit_pct", self.take_profit_pct)):
            if v is not None and not 0 < v < 1:
                raise ValueError(f"{name} 必须在 (0, 1)")


def run_backtest(bars: Sequence[Bar], signals: Sequence[float],
                 config: BacktestConfig = BacktestConfig(),
                 strategy: str = "", params: Optional[dict] = None
                 ) -> BacktestResult:
    """按目标仓位序列回测（-1 做空 / 0 空仓 / 1 做多）。

    前期 cash 模式：只允许 0/1，负信号直接报错（50 美元阶段不做空）。
    后期 margin 模式：初始净值须 >= USD 2,000（IBKR 保证金门槛）才允许
    负信号；做空计借券费，权益跌破维持保证金时按当日收盘模拟强平。
    执行：第 i 根收盘信号 -> 第 i+1 根开盘成交，无未来函数。
    仅模拟，不连券商、不下真单。
    """
    config.validate()
    if len(bars) != len(signals):
        raise ValueError("signals 长度必须与 bars 一致")
    if any(s < -1 or s > 1 for s in signals):
        raise ValueError("信号只能在 [-1, 1]")
    if config.account_mode == "cash" and any(s < 0 for s in signals):
        raise ValueError("现金阶段只做多：做空须先达到 USD 2,000 保证金门槛"
                         "并使用 account_mode='margin'（仅模拟）")

    cash = config.initial_cash
    shares = 0.0  # 正=多头，负=空头
    entry_price = entry_date = None
    entry_index = 0
    entry_cash_flow = 0.0  # 开仓现金流：多头为负支出，空头为正收入
    trades: list[Trade] = []
    equity_curve: list[tuple[str, float]] = []
    total_costs = 0.0
    turnover_notional = 0.0
    held_days = 0
    comm = config.commission_bps / 10_000
    slip = config.slippage_bps / 10_000

    def equity_at(price: float) -> float:
        return cash + shares * price

    def open_position(i: int, price: float, direction: float) -> None:
        nonlocal cash, shares, entry_price, entry_date, entry_index
        nonlocal entry_cash_flow, total_costs, turnover_notional
        eq = equity_at(price)
        if eq <= 0:
            return
        notional_target = eq * config.position_fraction
        if direction < 0:
            # 初始保证金约束：名义市值 <= 权益 / 初始保证金比例
            notional_target = min(
                notional_target, eq / config.short_initial_margin_pct)
            exec_price = price * (1 - slip)  # 卖空成交价下浮
            qty = notional_target / exec_price
            notional = qty * exec_price
            fee = notional * comm
            cash += notional - fee
            shares = -qty
            entry_cash_flow = notional - fee
        else:
            exec_price = price * (1 + slip)
            budget = min(cash, notional_target) if config.account_mode == "cash" else notional_target
            if budget <= 0:
                return
            qty = budget / (exec_price * (1 + comm))
            notional = qty * exec_price
            fee = notional * comm
            cash -= notional + fee
            shares = qty
            entry_cash_flow = -(notional + fee)
        entry_price, entry_date, entry_index = exec_price, bars[i].date, i
        total_costs += fee + abs(shares) * price * slip
        turnover_notional += notional

    def close_position(i: int, price: float, reason: str) -> None:
        nonlocal cash, shares, total_costs, turnover_notional
        if shares == 0:
            return
        qty = abs(shares)
        if shares > 0:  # 卖出多头
            exec_price = price * (1 - slip)
            notional = qty * exec_price
            fee = notional * comm
            cash_flow = notional - fee
        else:           # 买回空头
            exec_price = price * (1 + slip)
            notional = qty * exec_price
            fee = notional * comm
            cash_flow = -(notional + fee)
        cash += cash_flow
        pnl = entry_cash_flow + cash_flow
        basis = abs(entry_cash_flow)
        trades.append(Trade(
            entry_date=entry_date, entry_price=entry_price,
            exit_date=bars[i].date, exit_price=exec_price,
            shares=shares, pnl=pnl,
            return_pct=pnl / basis if basis else 0.0,
            holding_days=i - entry_index, exit_reason=reason))
        total_costs += fee + qty * price * slip
        turnover_notional += notional
        shares = 0.0

    for i, bar in enumerate(bars):
        if i > 0:
            target = signals[i - 1]
            current = 1.0 if shares > 0 else (-1.0 if shares < 0 else 0.0)
            if target == 0 and shares != 0:
                close_position(i, bar.open, "signal")
            elif target != 0 and current != target:
                if shares != 0:
                    close_position(i, bar.open, "flip")
                open_position(i, bar.open, target)
        # 盘中止损/止盈（多空方向相反；跳空按开盘价）
        if shares != 0 and entry_price:
            if shares > 0:
                if config.stop_loss_pct:
                    stop = entry_price * (1 - config.stop_loss_pct)
                    if bar.low <= stop:
                        close_position(i, min(bar.open, stop) if bar.open < stop else stop, "stop_loss")
                if shares > 0 and config.take_profit_pct:
                    tp = entry_price * (1 + config.take_profit_pct)
                    if bar.high >= tp:
                        close_position(i, max(bar.open, tp) if bar.open > tp else tp, "take_profit")
            else:
                if config.stop_loss_pct:
                    stop = entry_price * (1 + config.stop_loss_pct)
                    if bar.high >= stop:
                        close_position(i, max(bar.open, stop) if bar.open > stop else stop, "stop_loss")
                if shares < 0 and config.take_profit_pct:
                    tp = entry_price * (1 - config.take_profit_pct)
                    if bar.low <= tp:
                        close_position(i, min(bar.open, tp) if bar.open < tp else tp, "take_profit")
        # 做空借券费（按日计提）+ 维持保证金强平模拟
        if shares < 0:
            borrow = abs(shares) * bar.close * config.short_borrow_fee_annual / TRADING_DAYS
            cash -= borrow
            total_costs += borrow
            eq = equity_at(bar.close)
            maint = config.short_maintenance_margin_pct * abs(shares) * bar.close
            if eq < maint:
                close_position(i, bar.close, "margin_call")
        if shares != 0:
            held_days += 1
        equity_curve.append((bar.date, equity_at(bar.close)))

    if shares != 0:
        close_position(len(bars) - 1, bars[-1].close, "end_of_data")
        equity_curve[-1] = (bars[-1].date, cash)

    result = BacktestResult(
        strategy=strategy, params=params or {},
        initial_cash=config.initial_cash,
        final_equity=equity_curve[-1][1],
        equity_curve=equity_curve, trades=trades,
        exposure=held_days / len(bars),
        turnover=turnover_notional / config.initial_cash,
        total_costs=total_costs)
    result.metrics = compute_metrics(result, bars, config)
    return result


def backtest_strategy(bars: Sequence[Bar], strategy: str,
                      config: BacktestConfig = BacktestConfig(),
                      **params) -> BacktestResult:
    funcs = {**STRATEGIES, **SHORT_STRATEGY_FUNCS}
    if strategy not in funcs:
        raise ValueError(f"未知策略 {strategy!r}，可选: {', '.join(funcs)}")
    if strategy in SHORT_STRATEGY_FUNCS and config.account_mode != "margin":
        raise ValueError("做空策略仅限后期保证金阶段模拟："
                         "净值 >= USD 2,000 且 account_mode='margin'")
    signals = funcs[strategy](bars, **params)
    return run_backtest(bars, signals, config, strategy, params)


# --------------------------------------------------------------------------
# 绩效指标
# --------------------------------------------------------------------------

def daily_returns(equity_curve: Sequence[tuple[str, float]]) -> list[float]:
    return [equity_curve[i][1] / equity_curve[i - 1][1] - 1
            for i in range(1, len(equity_curve))
            if equity_curve[i - 1][1] > 0]


def max_drawdown(equity_curve: Sequence[tuple[str, float]]
                 ) -> tuple[float, int, Optional[str], Optional[str]]:
    """返回 (最大回撤比例, 持续天数, 峰值日期, 谷底日期)。"""
    peak_val, peak_date = -1.0, None
    worst, worst_days, worst_peak, worst_trough = 0.0, 0, None, None
    peak_idx = 0
    for i, (d, v) in enumerate(equity_curve):
        if v > peak_val:
            peak_val, peak_date, peak_idx = v, d, i
        dd = v / peak_val - 1 if peak_val > 0 else 0.0
        if dd < worst:
            worst, worst_days = dd, i - peak_idx
            worst_peak, worst_trough = peak_date, d
    return worst, worst_days, worst_peak, worst_trough


def _sharpe(rets: Sequence[float], risk_free_rate: float) -> float:
    if len(rets) < 2:
        return 0.0
    sd = statistics.pstdev(rets)
    if sd < EPS:
        return 0.0
    excess = statistics.mean(rets) - risk_free_rate / TRADING_DAYS
    return excess / sd * math.sqrt(TRADING_DAYS)


def _sortino(rets: Sequence[float], risk_free_rate: float) -> float:
    if len(rets) < 2:
        return 0.0
    daily_rf = risk_free_rate / TRADING_DAYS
    downside = [min(r - daily_rf, 0.0) for r in rets]
    dd = math.sqrt(sum(d * d for d in downside) / len(rets))
    if dd < EPS:
        return 0.0
    return (statistics.mean(rets) - daily_rf) / dd * math.sqrt(TRADING_DAYS)


def _var_cvar(rets: Sequence[float], level: float = 0.95) -> tuple[float, float]:
    """历史法 VaR / CVaR（正数表示损失幅度，单日）。"""
    if not rets:
        return 0.0, 0.0
    ordered = sorted(rets)
    idx = max(0, int((1 - level) * len(ordered)) - 1)
    var = -ordered[idx]
    tail = ordered[:idx + 1]
    cvar = -statistics.mean(tail) if tail else var
    return var, cvar


def compute_metrics(result: BacktestResult, bars: Sequence[Bar],
                    config: BacktestConfig) -> dict:
    eq = result.equity_curve
    rets = daily_returns(eq)
    years = max(len(bars) / TRADING_DAYS, EPS)
    total_return = result.final_equity / result.initial_cash - 1
    cagr = (result.final_equity / result.initial_cash) ** (1 / years) - 1 \
        if result.final_equity > 0 else -1.0
    vol = statistics.pstdev(rets) * math.sqrt(TRADING_DAYS) if len(rets) > 1 else 0.0
    mdd, mdd_days, mdd_peak, mdd_trough = max_drawdown(eq)
    trades = result.trades
    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    gross_win = sum(t.pnl for t in wins)
    gross_loss = -sum(t.pnl for t in losses)
    # 基准：同期买入持有（不计成本的价格涨幅，仅作参照）
    bench_return = bars[-1].close / bars[0].open - 1 if bars else 0.0
    bench_rets = [bars[i].close / bars[i - 1].close - 1
                  for i in range(1, len(bars))]
    alpha = beta = 0.0
    if len(rets) == len(bench_rets) and len(rets) > 2:
        var_b = statistics.pvariance(bench_rets)
        if var_b > EPS:
            mean_r, mean_b = statistics.mean(rets), statistics.mean(bench_rets)
            cov = sum((a - mean_r) * (b - mean_b)
                      for a, b in zip(rets, bench_rets)) / len(rets)
            beta = cov / var_b
            alpha = (mean_r - beta * mean_b) * TRADING_DAYS
    var95, cvar95 = _var_cvar(rets)
    return {
        "total_return": total_return,
        "cagr": cagr,
        "annual_volatility": vol,
        "sharpe": _sharpe(rets, config.risk_free_rate),
        "sortino": _sortino(rets, config.risk_free_rate),
        "calmar": cagr / abs(mdd) if mdd < -EPS else 0.0,
        "max_drawdown": mdd,
        "max_drawdown_days": mdd_days,
        "max_drawdown_peak": mdd_peak,
        "max_drawdown_trough": mdd_trough,
        "best_day": max(rets) if rets else 0.0,
        "worst_day": min(rets) if rets else 0.0,
        "positive_days_pct": (sum(1 for r in rets if r > 0) / len(rets)
                              if rets else 0.0),
        "var_95_daily": var95,
        "cvar_95_daily": cvar95,
        "num_trades": len(trades),
        "win_rate": len(wins) / len(trades) if trades else 0.0,
        "profit_factor": gross_win / gross_loss if gross_loss > EPS else
                         (float("inf") if gross_win > 0 else 0.0),
        "avg_trade_return": (statistics.mean([t.return_pct for t in trades])
                             if trades else 0.0),
        "avg_win": statistics.mean([t.return_pct for t in wins]) if wins else 0.0,
        "avg_loss": (statistics.mean([t.return_pct for t in losses])
                     if losses else 0.0),
        "expectancy": (statistics.mean([t.pnl for t in trades])
                       if trades else 0.0),
        "avg_holding_days": (statistics.mean([t.holding_days for t in trades])
                             if trades else 0.0),
        "exposure": result.exposure,
        "turnover": result.turnover,
        "total_costs": result.total_costs,
        "benchmark_return": bench_return,
        "excess_return": total_return - bench_return,
        "alpha_annual": alpha,
        "beta": beta,
        "years": years,
    }


def period_returns(equity_curve: Sequence[tuple[str, float]],
                   period: str = "month") -> list[tuple[str, float]]:
    """按月/年汇总权益收益：[(2023-01, 0.023), ...]。"""
    key_len = 7 if period == "month" else 4
    buckets: dict[str, tuple[float, float]] = {}
    order: list[str] = []
    for d, v in equity_curve:
        k = d[:key_len]
        if k not in buckets:
            buckets[k] = (v, v)
            order.append(k)
        else:
            buckets[k] = (buckets[k][0], v)
    out, prev_end = [], None
    for k in order:
        start, end = buckets[k]
        base = prev_end if prev_end is not None else start
        out.append((k, end / base - 1 if base > 0 else 0.0))
        prev_end = end
    return out


# --------------------------------------------------------------------------
# 参数扫描 / 走步验证 / 蒙特卡洛（防过拟合三件套）
# --------------------------------------------------------------------------

def parameter_sweep(bars: Sequence[Bar], strategy: str,
                    param_grid: dict[str, Iterable],
                    config: BacktestConfig = BacktestConfig(),
                    rank_by: str = "sharpe") -> list[dict]:
    """网格扫描参数，按 rank_by 指标降序返回。

    警告：扫描里挑出的最优参数大概率过拟合。看参数高原（邻居也好）
    而不是孤峰，并用 walk_forward 做样本外验证。
    """
    keys = list(param_grid)
    combos: list[dict] = [{}]
    for k in keys:
        combos = [{**c, k: v} for c in combos for v in param_grid[k]]
    rows = []
    for params in combos:
        try:
            res = backtest_strategy(bars, strategy, config, **params)
        except ValueError:
            continue  # 如 fast>=slow 的无效组合跳过
        rows.append({"params": params, **{
            m: res.metrics[m] for m in
            ("total_return", "cagr", "sharpe", "max_drawdown",
             "win_rate", "num_trades")}})
    rows.sort(key=lambda r: r.get(rank_by, 0), reverse=True)
    return rows


def walk_forward(bars: Sequence[Bar], strategy: str = "sma_cross",
                 param_grid: Optional[dict] = None,
                 train_size: int = 504, test_size: int = 126,
                 config: BacktestConfig = BacktestConfig()) -> dict:
    """走步验证：训练段选最优参数，紧接着的测试段样本外验证，滚动推进。

    返回每折的所选参数与样本外收益，以及样本外总收益。
    样本外明显差于样本内 = 过拟合信号。
    """
    if param_grid is None:
        param_grid = {"fast": [5, 10, 20, 30], "slow": [40, 60, 90, 120]}
    folds = []
    start = 0
    oos_equity = 1.0
    while start + train_size + test_size <= len(bars):
        train = bars[start:start + train_size]
        test = bars[start + train_size:start + train_size + test_size]
        ranked = parameter_sweep(train, strategy, param_grid, config)
        if not ranked:
            break
        best = ranked[0]
        # 测试段需要指标预热：把训练段尾部拼在前面算信号，只截测试段回测
        warm = bars[start:start + train_size + test_size]
        signals = STRATEGIES[strategy](warm, **best["params"])[train_size:]
        res = run_backtest(test, signals, config, strategy, best["params"])
        oos_equity *= 1 + res.metrics["total_return"]
        folds.append({
            "train_start": train[0].date, "train_end": train[-1].date,
            "test_start": test[0].date, "test_end": test[-1].date,
            "params": best["params"],
            "train_sharpe": best["sharpe"],
            "test_return": res.metrics["total_return"],
            "test_sharpe": res.metrics["sharpe"],
            "test_max_drawdown": res.metrics["max_drawdown"],
        })
        start += test_size
    return {"folds": folds, "oos_total_return": oos_equity - 1,
            "num_folds": len(folds)}


def monte_carlo(result: BacktestResult, paths: int = 1000,
                seed: int = 7) -> dict:
    """对日收益做有放回重采样，估计结果的运气成分。

    返回期末收益与最大回撤的 5/50/95 分位。真实结果落在分布尾部
    说明可能只是运气好。
    """
    rets = daily_returns(result.equity_curve)
    if not rets or paths <= 0:
        raise ValueError("没有可重采样的日收益")
    rng = random.Random(seed)
    finals, drawdowns = [], []
    for _ in range(paths):
        equity, peak, worst = 1.0, 1.0, 0.0
        for _ in range(len(rets)):
            equity *= 1 + rng.choice(rets)
            peak = max(peak, equity)
            worst = min(worst, equity / peak - 1)
        finals.append(equity - 1)
        drawdowns.append(worst)

    def pct(data, q):
        ordered = sorted(data)
        return ordered[min(len(ordered) - 1, int(q * len(ordered)))]

    return {
        "paths": paths,
        "final_return_p5": pct(finals, 0.05),
        "final_return_p50": pct(finals, 0.50),
        "final_return_p95": pct(finals, 0.95),
        "prob_loss": sum(1 for f in finals if f < 0) / paths,
        "max_drawdown_p5": pct(drawdowns, 0.05),
        "max_drawdown_p50": pct(drawdowns, 0.50),
    }


def compare_strategies(bars: Sequence[Bar],
                       config: BacktestConfig = BacktestConfig(),
                       strategies: Optional[Iterable[str]] = None
                       ) -> list[BacktestResult]:
    """同一数据上跑全部（或指定）策略默认参数，按 Sharpe 降序。"""
    names = list(strategies) if strategies else list(STRATEGIES)
    results = [backtest_strategy(bars, name, config) for name in names]
    results.sort(key=lambda r: r.metrics["sharpe"], reverse=True)
    return results


# --------------------------------------------------------------------------
# 报告输出
# --------------------------------------------------------------------------

def _pct(x: float, digits: int = 2) -> str:
    return f"{x * 100:.{digits}f}%"


def _money(x: float) -> str:
    return f"${x:,.2f}"


def ascii_equity_chart(equity_curve: Sequence[tuple[str, float]],
                       width: int = 72, height: int = 14) -> str:
    """终端 ASCII 权益曲线（抽样到 width 个点）。"""
    values = [v for _, v in equity_curve]
    if len(values) > width:
        step = len(values) / width
        values = [values[int(i * step)] for i in range(width)]
    lo, hi = min(values), max(values)
    span = hi - lo or 1.0
    rows = []
    for r in range(height - 1, -1, -1):
        threshold = lo + span * r / (height - 1)
        line = "".join("█" if v >= threshold else " " for v in values)
        label = f"{threshold:>12,.0f} |" if r in (0, height - 1) else " " * 13 + "|"
        rows.append(label + line)
    rows.append(" " * 13 + "+" + "-" * len(values))
    rows.append(f"{equity_curve[0][0]} → {equity_curve[-1][0]}"
                f"（{len(equity_curve)} 个交易日）")
    return "\n".join(rows)


def format_summary(result: BacktestResult) -> str:
    m = result.metrics
    pf = m["profit_factor"]
    lines = [
        f"策略: {result.strategy} {result.params or ''} "
        f"({STRATEGY_DESCRIPTIONS.get(result.strategy, '')})",
        f"初始资金 {_money(result.initial_cash)} → 期末 {_money(result.final_equity)}"
        f"（{m['years']:.1f} 年）",
        f"总收益 {_pct(m['total_return'])} | 年化 {_pct(m['cagr'])} | "
        f"基准买入持有 {_pct(m['benchmark_return'])} | "
        f"超额 {_pct(m['excess_return'])}",
        f"年化波动 {_pct(m['annual_volatility'])} | Sharpe {m['sharpe']:.2f} | "
        f"Sortino {m['sortino']:.2f} | Calmar {m['calmar']:.2f}",
        f"最大回撤 {_pct(m['max_drawdown'])}"
        f"（{m['max_drawdown_peak']} → {m['max_drawdown_trough']}，"
        f"{m['max_drawdown_days']} 天）",
        f"交易 {m['num_trades']} 笔 | 胜率 {_pct(m['win_rate'], 1)} | "
        f"盈亏比 {'∞' if pf == float('inf') else f'{pf:.2f}'} | "
        f"平均持有 {m['avg_holding_days']:.0f} 天",
        f"持仓占比 {_pct(m['exposure'], 1)} | 换手 {m['turnover']:.1f}x | "
        f"总成本 {_money(m['total_costs'])} | Beta {m['beta']:.2f}",
        f"最好单日 {_pct(m['best_day'])} | 最差单日 {_pct(m['worst_day'])} | "
        f"单日 VaR95 {_pct(m['var_95_daily'])}",
    ]
    return "\n".join(lines)


def markdown_report(result: BacktestResult, title: str = "回测报告") -> str:
    m = result.metrics
    pf = m["profit_factor"]
    rows = [
        ("初始资金", _money(result.initial_cash)),
        ("期末权益", _money(result.final_equity)),
        ("总收益", _pct(m["total_return"])),
        ("年化收益 CAGR", _pct(m["cagr"])),
        ("基准（买入持有）", _pct(m["benchmark_return"])),
        ("超额收益", _pct(m["excess_return"])),
        ("年化波动率", _pct(m["annual_volatility"])),
        ("Sharpe", f"{m['sharpe']:.3f}"),
        ("Sortino", f"{m['sortino']:.3f}"),
        ("Calmar", f"{m['calmar']:.3f}"),
        ("最大回撤", f"{_pct(m['max_drawdown'])}"
                     f"（{m['max_drawdown_peak']} → {m['max_drawdown_trough']}）"),
        ("交易笔数", str(m["num_trades"])),
        ("胜率", _pct(m["win_rate"], 1)),
        ("盈亏比 Profit Factor", "∞" if pf == float("inf") else f"{pf:.2f}"),
        ("平均单笔收益", _pct(m["avg_trade_return"])),
        ("平均持有天数", f"{m['avg_holding_days']:.1f}"),
        ("持仓时间占比", _pct(m["exposure"], 1)),
        ("换手率（成交额/初始资金）", f"{m['turnover']:.2f}x"),
        ("总交易成本", _money(m["total_costs"])),
        ("Alpha（年化）", _pct(m["alpha_annual"])),
        ("Beta", f"{m['beta']:.3f}"),
        ("单日 VaR 95%", _pct(m["var_95_daily"])),
        ("单日 CVaR 95%", _pct(m["cvar_95_daily"])),
    ]
    out = [f"# {title}", "",
           f"策略 `{result.strategy}` 参数 `{result.params}`，"
           f"{result.equity_curve[0][0]} → {result.equity_curve[-1][0]}，"
           f"共 {len(result.equity_curve)} 个交易日。", "",
           "| 指标 | 值 |", "|---|---|"]
    out += [f"| {k} | {v} |" for k, v in rows]
    out += ["", "## 年度收益", "", "| 年 | 收益 |", "|---|---|"]
    out += [f"| {y} | {_pct(r)} |"
            for y, r in period_returns(result.equity_curve, "year")]
    out += ["", "## 交易记录", "",
            "| 买入 | 买入价 | 卖出 | 卖出价 | 收益 | 盈亏 | 原因 |",
            "|---|---|---|---|---|---|---|"]
    for t in result.trades:
        out.append(f"| {t.entry_date} | {t.entry_price:.2f} | {t.exit_date} "
                   f"| {t.exit_price:.2f} | {_pct(t.return_pct)} "
                   f"| {_money(t.pnl)} | {t.exit_reason} |")
    out += ["", "> 回测不代表未来收益。注意幸存者偏差、过拟合与成本假设。"
            "本报告由 us-stock-quant-backtest 生成，仅供学习研究。"]
    return "\n".join(out) + "\n"


def result_to_dict(result: BacktestResult) -> dict:
    m = dict(result.metrics)
    if m.get("profit_factor") == float("inf"):
        m["profit_factor"] = None
    return {
        "strategy": result.strategy,
        "params": result.params,
        "initial_cash": result.initial_cash,
        "final_equity": result.final_equity,
        "metrics": m,
        "trades": [vars(t) for t in result.trades],
        "equity_curve": [{"date": d, "equity": v}
                         for d, v in result.equity_curve],
    }


def write_equity_csv(result: BacktestResult, path: str | Path) -> None:
    peak = -1.0
    with Path(path).open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "equity", "drawdown"])
        for d, v in result.equity_curve:
            peak = max(peak, v)
            w.writerow([d, f"{v:.2f}", f"{v / peak - 1:.6f}"])


def write_trades_csv(result: BacktestResult, path: str | Path) -> None:
    with Path(path).open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["entry_date", "entry_price", "exit_date", "exit_price",
                    "shares", "pnl", "return_pct", "holding_days",
                    "exit_reason"])
        for t in result.trades:
            w.writerow([t.entry_date, f"{t.entry_price:.4f}", t.exit_date,
                        f"{t.exit_price:.4f}", f"{t.shares:.4f}",
                        f"{t.pnl:.2f}", f"{t.return_pct:.6f}",
                        t.holding_days, t.exit_reason])


# --------------------------------------------------------------------------
# 命令行
# --------------------------------------------------------------------------

def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--csv", help="OHLCV CSV 路径；不给则用合成演示数据")
    p.add_argument("--cash", type=float, default=100_000, help="初始资金")
    p.add_argument("--commission-bps", type=float, default=5,
                   help="单边佣金（基点）")
    p.add_argument("--slippage-bps", type=float, default=2,
                   help="单边滑点（基点）")
    p.add_argument("--position-fraction", type=float, default=1.0,
                   help="满仓投入比例 0~1")
    p.add_argument("--stop-loss", type=float, default=None,
                   help="止损比例，如 0.08")
    p.add_argument("--take-profit", type=float, default=None,
                   help="止盈比例，如 0.25")
    p.add_argument("--risk-free-rate", type=float, default=0.04)
    p.add_argument("--account-mode", choices=["cash", "margin"], default="cash",
                   help="cash=前期只做多；margin=后期>=2000美元可模拟做空")
    p.add_argument("--borrow-fee-annual", type=float, default=0.01,
                   help="做空借券费年化假设，如 0.01=1%%")


def _load_bars(args) -> list[Bar]:
    if getattr(args, "csv", None):
        return load_csv(args.csv)
    print("（未给 --csv，使用合成演示数据，非真实行情）", file=sys.stderr)
    return generate_demo_bars()


def _config(args) -> BacktestConfig:
    return BacktestConfig(
        initial_cash=args.cash, commission_bps=args.commission_bps,
        slippage_bps=args.slippage_bps,
        position_fraction=args.position_fraction,
        stop_loss_pct=args.stop_loss, take_profit_pct=args.take_profit,
        risk_free_rate=args.risk_free_rate,
        account_mode=getattr(args, "account_mode", "cash"),
        short_borrow_fee_annual=getattr(args, "borrow_fee_annual", 0.01))


def _parse_params(pairs: Optional[list[str]]) -> dict:
    params = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise SystemExit(f"参数格式应为 key=value: {pair}")
        k, v = pair.split("=", 1)
        try:
            params[k] = int(v)
        except ValueError:
            try:
                params[k] = float(v)
            except ValueError:
                params[k] = v
    return params


def _print_leaderboard(bars, config, names) -> None:
    print(f"{'策略':18s} {'总收益':>9s} {'年化':>8s} {'Sharpe':>7s} "
          f"{'最大回撤':>9s} {'胜率':>7s} {'交易':>5s}")
    for r in compare_strategies(bars, config, names):
        m = r.metrics
        info = MASTER_INFO.get(r.strategy) or VALUE_INFO.get(r.strategy)
        label = info[0].split(" ")[-1] if info else SHORT_INFO.get(r.strategy, r.strategy)
        print(f"{r.strategy:18s} {_pct(m['total_return']):>9s} "
              f"{_pct(m['cagr']):>8s} {m['sharpe']:7.2f} "
              f"{_pct(m['max_drawdown']):>9s} "
              f"{_pct(m['win_rate'], 0):>7s} {m['num_trades']:5d}  {label}")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="美股量化回测工具（纯标准库；前期50美元现金只做多，后期>=2000美元保证金模拟做空）")
    sub = parser.add_subparsers(dest="cmd")

    p = sub.add_parser("backtest", help="跑单个策略回测")
    _add_common(p)
    p.add_argument("--strategy", default="sma_cross", choices=list(STRATEGIES)+SHORT_STRATEGIES)
    p.add_argument("--param", action="append",
                   help="策略参数 key=value，可重复，如 --param fast=10")
    p.add_argument("--report", help="Markdown 报告输出路径")
    p.add_argument("--json", help="JSON 结果输出路径")
    p.add_argument("--equity-csv", help="权益曲线 CSV 输出路径")
    p.add_argument("--trades-csv", help="交易记录 CSV 输出路径")
    p.add_argument("--chart", action="store_true", help="打印 ASCII 权益曲线")
    p.add_argument("--monte-carlo", type=int, default=0,
                   help="蒙特卡洛重采样次数，如 1000")

    p = sub.add_parser("compare", help="全部策略同数据对比")
    _add_common(p)
    p.add_argument("--masters", action="store_true",
                   help="只比十大高手策略")
    p.add_argument("--value", action="store_true",
                   help="只比三个价值投资策略（基本面版）")

    p = sub.add_parser("masters", help="十大高手排行榜（同数据同成本）")
    _add_common(p)

    p = sub.add_parser("value",
                       help="三个价值投资策略排行榜（巴菲特DCF版 vs 芒格伟大公司版 vs 格雷厄姆安全边际版）")
    _add_common(p)

    p = sub.add_parser("short", help="后期做空/多空策略排行榜（保证金模拟，>=2000美元）")
    _add_common(p)

    p = sub.add_parser("staged", help="两阶段：50美元现金只做多 -> 2000美元保证金模拟做空")
    p.add_argument("--csv", help="OHLCV CSV 路径；不给则用合成演示数据")

    p = sub.add_parser("sweep", help="参数网格扫描（注意过拟合）")
    _add_common(p)
    p.add_argument("--strategy", default="sma_cross", choices=list(STRATEGIES)+SHORT_STRATEGIES)
    p.add_argument("--grid", action="append", required=True,
                   help="如 --grid fast=5,10,20 --grid slow=40,60,90")
    p.add_argument("--top", type=int, default=10)

    p = sub.add_parser("walkforward", help="走步样本外验证")
    _add_common(p)
    p.add_argument("--strategy", default="sma_cross", choices=list(STRATEGIES)+SHORT_STRATEGIES)
    p.add_argument("--train", type=int, default=504, help="训练段天数")
    p.add_argument("--test", type=int, default=126, help="测试段天数")

    p = sub.add_parser("demo", help="生成合成演示 CSV")
    p.add_argument("--out", default="demo.csv")
    p.add_argument("--bars", type=int, default=750)
    p.add_argument("--seed", type=int, default=42)

    p = sub.add_parser("strategies", help="列出全部策略")
    args = parser.parse_args(argv)

    if args.cmd is None:  # 无参数：十大高手排行榜演示
        bars = generate_demo_bars()
        print("十大高手，一台机器 —— 合成演示数据（虚构行情）排行榜：\n")
        _print_leaderboard(bars, BacktestConfig(), MASTER_STRATEGIES)
        print("\n用真实数据: python main.py masters --csv your.csv")
        print("单跑一位:   python main.py backtest --csv your.csv "
              "--strategy buffett --chart")
        return 0

    if args.cmd == "strategies":
        print("十大高手致敬版：")
        for name in MASTER_STRATEGIES:
            print(f"  {name:18s} {STRATEGY_DESCRIPTIONS[name]}")
        print("\n三个价值投资策略（基本面版）：")
        for name in VALUE_STRATEGIES:
            print(f"  {name:18s} {STRATEGY_DESCRIPTIONS[name]}")
        print("\n后期做空/多空策略（仅保证金模拟，净值>=USD 2,000）：")
        for name in SHORT_STRATEGIES:
            print(f"  {name:18s} {SHORT_INFO[name]}")
        print("\n经典技术策略：")
        for name, desc in STRATEGY_DESCRIPTIONS.items():
            if name not in MASTER_STRATEGIES and name not in VALUE_STRATEGIES:
                print(f"  {name:18s} {desc}")
        return 0

    if args.cmd == "demo":
        bars = generate_demo_bars(args.bars, args.seed)
        write_csv(bars, args.out)
        print(f"已写 {len(bars)} 根合成 K 线到 {args.out}"
              f"（{bars[0].date} → {bars[-1].date}，虚构数据）")
        return 0

    if args.cmd == "staged":
        bars = _load_bars(args)
        plan = staged_plan()
        print(f"两阶段计划：前期 USD {plan['phase1_cash_usd']:.0f} 现金只做多；"
              f"净值达到 IBKR 保证金门槛 USD {plan['ibkr_margin_min_equity_usd']:,.0f} 后，"
              "才模拟做空（不连券商、不下真单）。\n")
        print("【前期】50 美元现金 · 十大高手只做多：")
        _print_leaderboard(bars, BacktestConfig(initial_cash=PHASE1_CASH_USD),
                           MASTER_STRATEGIES)
        print("\n【后期】2,000 美元保证金 · 做空/多空模拟：")
        _print_leaderboard(
            bars,
            BacktestConfig(initial_cash=IBKR_MARGIN_MIN_EQUITY_USD,
                           account_mode="margin"),
            SHORT_STRATEGIES)
        return 0

    bars = _load_bars(args)
    config = _config(args)
    print(f"数据 {bars[0].date} → {bars[-1].date}，{len(bars)} 根 K 线\n")

    if args.cmd == "backtest":
        result = backtest_strategy(bars, args.strategy, config,
                                   **_parse_params(args.param))
        print(format_summary(result))
        if args.chart:
            print("\n" + ascii_equity_chart(result.equity_curve))
        if args.monte_carlo:
            mc = monte_carlo(result, args.monte_carlo)
            print(f"\n蒙特卡洛 {mc['paths']} 次重采样: 期末收益 "
                  f"5%分位 {_pct(mc['final_return_p5'])} / "
                  f"中位 {_pct(mc['final_return_p50'])} / "
                  f"95%分位 {_pct(mc['final_return_p95'])}，"
                  f"亏损概率 {_pct(mc['prob_loss'], 1)}")
        if args.report:
            Path(args.report).write_text(
                markdown_report(result), encoding="utf-8")
            print(f"报告已写 {args.report}")
        if args.json:
            Path(args.json).write_text(json.dumps(
                result_to_dict(result), ensure_ascii=False, indent=2),
                encoding="utf-8")
            print(f"JSON 已写 {args.json}")
        if args.equity_csv:
            write_equity_csv(result, args.equity_csv)
            print(f"权益曲线已写 {args.equity_csv}")
        if args.trades_csv:
            write_trades_csv(result, args.trades_csv)
            print(f"交易记录已写 {args.trades_csv}")
        return 0

    if args.cmd == "short":
        if config.account_mode != "margin":
            config.account_mode = "margin"
        if config.initial_cash < IBKR_MARGIN_MIN_EQUITY_USD:
            config.initial_cash = IBKR_MARGIN_MIN_EQUITY_USD
            print(f"（保证金模拟净值按门槛 USD {IBKR_MARGIN_MIN_EQUITY_USD:,.0f} 计）")
        print("后期做空/多空策略（保证金模拟，含借券费与维持保证金强平）：\n")
        _print_leaderboard(bars, config, SHORT_STRATEGIES)
        return 0

    if args.cmd in ("compare", "masters", "value"):
        if args.cmd == "value" or getattr(args, "value", False):
            names = VALUE_STRATEGIES
            print("三个价值投资策略（基本面版，同数据、同成本、只做多）：")
            print("注：基本面参数为虚构示例，跑真实股票请用 backtest "
                  "--param 换成该公司财报数字。\n")
        elif args.cmd == "masters" or args.masters:
            names = MASTER_STRATEGIES
            print("十大高手排行榜（同数据、同成本、只做多）：\n")
        else:
            names = None
        _print_leaderboard(bars, config, names)
        return 0

    if args.cmd == "sweep":
        grid = {}
        for item in args.grid:
            k, vs = item.split("=", 1)
            grid[k] = [int(v) if v.lstrip("-").isdigit() else float(v)
                       for v in vs.split(",")]
        rows = parameter_sweep(bars, args.strategy, grid, config)
        print("警告：最优参数大概率过拟合，看高原不看孤峰，"
              "再用 walkforward 验证。\n")
        for row in rows[:args.top]:
            print(f"{row['params']} 收益 {_pct(row['total_return'])} "
                  f"Sharpe {row['sharpe']:.2f} "
                  f"回撤 {_pct(row['max_drawdown'])} 交易 {row['num_trades']}")
        return 0

    if args.cmd == "walkforward":
        wf = walk_forward(bars, args.strategy, train_size=args.train,
                          test_size=args.test, config=config)
        for f in wf["folds"]:
            print(f"训练 {f['train_start']}→{f['train_end']} "
                  f"选 {f['params']}（Sharpe {f['train_sharpe']:.2f}）| "
                  f"测试 {f['test_start']}→{f['test_end']} "
                  f"收益 {_pct(f['test_return'])} "
                  f"Sharpe {f['test_sharpe']:.2f}")
        print(f"\n样本外累计收益 {_pct(wf['oos_total_return'])}"
              f"（{wf['num_folds']} 折）")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
