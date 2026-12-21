#!/usr/bin/env python3
"""us-stock-quant-backtest 测试：python -m unittest -v"""
import csv
import math
import tempfile
import unittest
from pathlib import Path

import main as q


def make_bars(closes, start="2024-01-02"):
    from datetime import date, timedelta
    bars, day = [], date.fromisoformat(start)
    prev = closes[0]
    for c in closes:
        while day.weekday() >= 5:
            day += timedelta(days=1)
        bars.append(q.Bar(day.isoformat(), prev, max(prev, c) * 1.001,
                          min(prev, c) * 0.999, c, 1_000_000))
        prev = c
        day += timedelta(days=1)
    return bars


class TestIndicators(unittest.TestCase):
    def test_sma(self):
        self.assertEqual(q.sma([1, 2, 3, 4], 2), [None, 1.5, 2.5, 3.5])

    def test_sma_window_too_big(self):
        self.assertEqual(q.sma([1, 2], 5), [None, None])

    def test_ema_seed_and_trend(self):
        out = q.ema([10] * 30, 10)
        self.assertAlmostEqual(out[-1], 10.0)
        rising = q.ema(list(range(1, 60)), 10)
        self.assertLess(rising[-1], 59)
        self.assertGreater(rising[-1], rising[-2])

    def test_rsi_all_gains_is_100(self):
        out = q.rsi(list(range(1, 40)), 14)
        self.assertEqual(out[-1], 100.0)

    def test_rsi_all_losses_near_0(self):
        out = q.rsi(list(range(40, 1, -1)), 14)
        self.assertLess(out[-1], 1.0)

    def test_rsi_bounds(self):
        bars = q.generate_demo_bars(300)
        for v in q.rsi([b.close for b in bars]):
            if v is not None:
                self.assertTrue(0 <= v <= 100)

    def test_macd_shapes(self):
        dif, dea, hist = q.macd([100 + i * 0.5 for i in range(80)])
        self.assertEqual(len(dif), len(dea))
        self.assertIsNotNone(hist[-1])
        self.assertAlmostEqual(hist[-1], dif[-1] - dea[-1])

    def test_bollinger_order(self):
        upper, mid, lower = q.bollinger(
            [100 + math.sin(i / 3) * 5 for i in range(60)], 20, 2)
        self.assertGreater(upper[-1], mid[-1])
        self.assertLess(lower[-1], mid[-1])

    def test_atr_positive(self):
        bars = q.generate_demo_bars(100)
        self.assertGreater(q.atr(bars)[-1], 0)

    def test_momentum(self):
        self.assertAlmostEqual(q.momentum([100, 110], 1)[1], 0.10)

    def test_donchian_no_lookahead(self):
        bars = make_bars([10, 11, 12, 13, 14])
        upper, _ = q.donchian(bars, 3)
        # 第 4 根的通道只看前 3 根，最高价约 12*1.001
        self.assertLess(upper[3], 12.1)


class TestData(unittest.TestCase):
    def test_demo_bars_deterministic(self):
        a, b = q.generate_demo_bars(50, seed=1), q.generate_demo_bars(50, seed=1)
        self.assertEqual(a, b)
        self.assertEqual(len(a), 50)

    def test_csv_roundtrip(self):
        bars = q.generate_demo_bars(30)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "x.csv"
            q.write_csv(bars, p)
            loaded = q.load_csv(p)
        self.assertEqual(len(loaded), 30)
        self.assertAlmostEqual(loaded[0].close, bars[0].close, places=3)

    def test_csv_adj_close_preferred_and_us_date(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "y.csv"
            p.write_text("Date,Open,High,Low,Close,Adj Close,Volume\n"
                         "01/02/2024,10,11,9,10.5,10.2,1000\n"
                         "01/03/2024,10.2,11,10,10.8,10.8,1200\n")
            bars = q.load_csv(p)
        self.assertEqual(bars[0].date, "2024-01-02")
        self.assertEqual(bars[0].close, 10.2)

    def test_csv_missing_column_raises(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "z.csv"
            p.write_text("date,close\n2024-01-02,10\n2024-01-03,11\n")
            with self.assertRaises(ValueError):
                q.load_csv(p)

    def test_csv_bad_ohlc_raises(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "z.csv"
            p.write_text("date,open,high,low,close\n"
                         "2024-01-02,10,9,8,10\n2024-01-03,10,11,9,10\n")
            with self.assertRaises(ValueError):
                q.load_csv(p)


class TestEngine(unittest.TestCase):
    def test_buy_hold_no_costs(self):
        bars = make_bars([100, 110, 121])
        cfg = q.BacktestConfig(commission_bps=0, slippage_bps=0)
        res = q.backtest_strategy(bars, "buy_hold", cfg)
        # 第 2 根开盘(=100)买入，期末 121 平仓
        self.assertAlmostEqual(res.metrics["total_return"], 0.21, places=3)

    def test_costs_reduce_return(self):
        bars = q.generate_demo_bars(400)
        free = q.backtest_strategy(
            bars, "sma_cross",
            q.BacktestConfig(commission_bps=0, slippage_bps=0))
        costly = q.backtest_strategy(
            bars, "sma_cross",
            q.BacktestConfig(commission_bps=50, slippage_bps=50))
        self.assertGreater(free.final_equity, costly.final_equity)
        self.assertGreater(costly.total_costs, 0)

    def test_no_lookahead_next_bar_execution(self):
        # 信号第 1 天为 1：第 2 天开盘才买，不能吃到第 1->2 天跳空
        bars = [q.Bar("2024-01-02", 100, 100, 100, 100),
                q.Bar("2024-01-03", 200, 200, 200, 200),
                q.Bar("2024-01-04", 200, 200, 200, 200)]
        cfg = q.BacktestConfig(commission_bps=0, slippage_bps=0)
        res = q.run_backtest(bars, [1, 1, 1], cfg)
        self.assertAlmostEqual(res.metrics["total_return"], 0.0, places=6)

    def test_stop_loss_triggers(self):
        closes = [100, 100, 100, 80, 80, 80]
        bars = make_bars(closes)
        cfg = q.BacktestConfig(commission_bps=0, slippage_bps=0,
                               stop_loss_pct=0.10)
        res = q.backtest_strategy(bars, "buy_hold", cfg)
        self.assertEqual(res.trades[0].exit_reason, "stop_loss")
        self.assertGreater(res.metrics["total_return"], -0.20)

    def test_take_profit_triggers(self):
        bars = make_bars([100, 100, 130, 130])
        cfg = q.BacktestConfig(commission_bps=0, slippage_bps=0,
                               take_profit_pct=0.20)
        res = q.backtest_strategy(bars, "buy_hold", cfg)
        self.assertEqual(res.trades[0].exit_reason, "take_profit")

    def test_position_fraction(self):
        bars = make_bars([100, 100, 200])
        cfg = q.BacktestConfig(commission_bps=0, slippage_bps=0,
                               position_fraction=0.5)
        res = q.backtest_strategy(bars, "buy_hold", cfg)
        self.assertAlmostEqual(res.metrics["total_return"], 0.5, places=3)

    def test_invalid_signal_rejected(self):
        bars = make_bars([100, 101])
        with self.assertRaises(ValueError):
            q.run_backtest(bars, [2, 0])  # 不许杠杆

    def test_all_strategies_run(self):
        bars = q.generate_demo_bars(500)
        for name in q.STRATEGIES:
            res = q.backtest_strategy(bars, name)
            self.assertEqual(len(res.equity_curve), 500, name)
            self.assertIn("sharpe", res.metrics)

    def test_unknown_strategy(self):
        with self.assertRaises(ValueError):
            q.backtest_strategy(make_bars([1, 2]), "nope")

    def test_sma_cross_fast_must_be_smaller(self):
        with self.assertRaises(ValueError):
            q.strat_sma_cross(q.generate_demo_bars(100), fast=60, slow=20)


class TestTenMasters(unittest.TestCase):
    def test_ten_masters_registered(self):
        self.assertEqual(len(q.MASTER_STRATEGIES), 10)
        for name in q.MASTER_STRATEGIES:
            self.assertIn(name, q.STRATEGIES)
            self.assertIn(name, q.MASTER_INFO)
            self.assertIn(name, q.STRATEGY_DESCRIPTIONS)

    def test_each_master_runs_long_only(self):
        bars = q.generate_demo_bars(750)
        for name in q.MASTER_STRATEGIES:
            signals = q.STRATEGIES[name](bars)
            self.assertEqual(len(signals), len(bars), name)
            self.assertTrue(all(s in (0.0, 1.0) for s in signals), name)
            res = q.backtest_strategy(bars, name)
            self.assertIn("sharpe", res.metrics, name)

    def test_masters_are_distinct(self):
        bars = q.generate_demo_bars(750)
        seen = {tuple(q.STRATEGIES[n](bars)) for n in q.MASTER_STRATEGIES}
        self.assertGreaterEqual(len(seen), 8)  # 不是同一策略换十个名字

    def test_masters_leaderboard_and_cli(self):
        bars = q.generate_demo_bars(750)
        results = q.compare_strategies(bars, strategies=q.MASTER_STRATEGIES)
        self.assertEqual(len(results), 10)
        self.assertEqual(q.main(["masters"]), 0)
        self.assertEqual(q.main(["compare", "--masters"]), 0)
        self.assertEqual(q.main([]), 0)


class TestValueInvesting(unittest.TestCase):
    """三个价值投资策略（基本面版）：巴菲特 DCF + 芒格伟大公司合理价 + 格雷厄姆安全边际。"""

    def test_registered(self):
        self.assertEqual(q.VALUE_STRATEGIES,
                         ["buffett_value", "munger_value", "graham_value"])
        for name in q.VALUE_STRATEGIES:
            self.assertIn(name, q.STRATEGIES)
            self.assertIn(name, q.VALUE_INFO)
            self.assertIn(name, q.STRATEGY_DESCRIPTIONS)

    def test_graham_number(self):
        self.assertAlmostEqual(q.graham_number(8, 50), math.sqrt(9000))
        self.assertIsNone(q.graham_number(-1, 50))   # 亏损不估值
        self.assertIsNone(q.graham_number(8, 0))
        self.assertIsNone(q.graham_number(None, 50))

    def test_dcf_intrinsic_value(self):
        iv = q.dcf_intrinsic_value(6.0, growth=0.06, discount_rate=0.10)
        self.assertGreater(iv, 100)
        self.assertLess(iv, 112)
        # 增长越高估值越高、折现率越高估值越低（方向不能反）
        self.assertGreater(
            q.dcf_intrinsic_value(6.0, growth=0.08), iv)
        self.assertLess(
            q.dcf_intrinsic_value(6.0, discount_rate=0.12), iv)
        self.assertIsNone(q.dcf_intrinsic_value(-1))
        self.assertIsNone(q.dcf_intrinsic_value(
            6.0, discount_rate=0.02, terminal_growth=0.025))

    def test_graham_value_buys_cheap_sells_at_value(self):
        # 内在价值 sqrt(22.5*8*50)=94.87；买入线 66.4，卖出线 90.1
        bars = make_bars([90, 70, 65, 80, 92, 85])
        sig = q.strat_graham_value(bars, eps=8, bvps=50)
        self.assertEqual(sig, [0.0, 0.0, 1.0, 1.0, 0.0, 0.0])

    def test_graham_value_loss_making_never_buys(self):
        bars = make_bars([10, 5, 2, 1])
        self.assertEqual(q.strat_graham_value(bars, eps=-2, bvps=50),
                         [0.0] * 4)

    def test_buffett_value_quality_gate(self):
        # 内在价值约 105.8，买入线 79.4；ROE 不过关再便宜也不买
        bars = make_bars([90, 75, 80, 110])
        self.assertEqual(
            q.strat_buffett_value(bars, fcf_per_share=6, roe=0.18),
            [0.0, 1.0, 1.0, 0.0])
        self.assertEqual(
            q.strat_buffett_value(bars, fcf_per_share=6, roe=0.05),
            [0.0] * 4)

    def test_buffett_value_sells_when_quality_breaks(self):
        bars = make_bars([75, 80, 82])
        sig = q.strat_buffett_value(
            bars, fcf_per_share=6, roe=[0.18, 0.18, 0.05])
        self.assertEqual(sig, [1.0, 1.0, 0.0])


    def test_munger_inversion_check(self):
        self.assertEqual(q.munger_inversion_check(0.25, 0.3, 6.0), [])
        self.assertTrue(q.munger_inversion_check(0.10, 0.3, 6.0))   # ROIC 平庸
        self.assertTrue(q.munger_inversion_check(0.25, 1.2, 6.0))   # 杠杆太高
        self.assertTrue(q.munger_inversion_check(0.25, 0.3, -1))    # 没现金流
        self.assertTrue(q.munger_inversion_check(None, 0.3, 6.0))   # 不知道别下注

    def test_munger_value_fair_price_and_sit(self):
        # DCF 内在价值约 98（growth=0.05）；合理价买入线约 88，
        # 涨到内在价值不卖（坐着不动），涨过 1.15 倍才卖
        bars = make_bars([95, 85, 98, 105, 114])
        self.assertEqual(
            q.strat_munger_value(bars, fcf_per_share=6, roic=0.25,
                                 debt_to_equity=0.3),
            [0.0, 1.0, 1.0, 1.0, 0.0])
        # 质量不过关（ROIC 平庸/杠杆高）再便宜也不买
        self.assertEqual(
            q.strat_munger_value(bars, fcf_per_share=6, roic=0.10,
                                 debt_to_equity=0.3), [0.0] * 5)
        self.assertEqual(
            q.strat_munger_value(bars, fcf_per_share=6, roic=0.25,
                                 debt_to_equity=1.2), [0.0] * 5)

    def test_munger_value_sells_when_quality_breaks(self):
        bars = make_bars([85, 88, 90])
        sig = q.strat_munger_value(
            bars, fcf_per_share=6, roic=[0.25, 0.25, 0.10],
            debt_to_equity=0.3)
        self.assertEqual(sig, [1.0, 1.0, 0.0])

    def test_fundamental_series_length_checked(self):
        bars = make_bars([10, 11, 12])
        with self.assertRaises(ValueError):
            q.strat_graham_value(bars, eps=[1, 2], bvps=50)

    def test_value_strategies_run_long_only_and_cli(self):
        bars = q.generate_demo_bars(750)
        for name in q.VALUE_STRATEGIES:
            signals = q.STRATEGIES[name](bars)
            self.assertEqual(len(signals), len(bars), name)
            self.assertTrue(all(s in (0.0, 1.0) for s in signals), name)
            res = q.backtest_strategy(bars, name)
            self.assertIn("sharpe", res.metrics, name)
        self.assertEqual(q.main(["value"]), 0)
        self.assertEqual(q.main(["compare", "--value"]), 0)


class TestMetrics(unittest.TestCase):
    def test_max_drawdown(self):
        eq = [("2024-01-01", 100), ("2024-01-02", 120),
              ("2024-01-03", 60), ("2024-01-04", 90)]
        mdd, days, peak, trough = q.max_drawdown(eq)
        self.assertAlmostEqual(mdd, -0.5)
        self.assertEqual((peak, trough), ("2024-01-02", "2024-01-03"))

    def test_period_returns(self):
        eq = [("2024-01-31", 100), ("2024-02-15", 110),
              ("2024-02-29", 121), ("2024-03-01", 121)]
        months = dict(q.period_returns(eq, "month"))
        self.assertAlmostEqual(months["2024-02"], 0.21)
        self.assertAlmostEqual(months["2024-03"], 0.0)

    def test_metrics_keys_complete(self):
        res = q.backtest_strategy(q.generate_demo_bars(300), "momentum")
        for key in ("cagr", "sharpe", "sortino", "calmar", "max_drawdown",
                    "win_rate", "profit_factor", "beta", "var_95_daily",
                    "benchmark_return", "exposure", "turnover"):
            self.assertIn(key, res.metrics)

    def test_win_rate_and_profit_factor(self):
        # 先涨后跌再涨的锯齿，RSI 策略应产生多笔交易
        closes = [100 - i for i in range(20)] + [80 + i * 2 for i in range(20)]
        bars = make_bars(closes)
        res = q.backtest_strategy(bars, "rsi_reversion")
        self.assertGreaterEqual(res.metrics["num_trades"], 1)
        self.assertTrue(0 <= res.metrics["win_rate"] <= 1)


class TestValidation(unittest.TestCase):
    def test_sweep_sorted_and_skips_invalid(self):
        bars = q.generate_demo_bars(400)
        rows = q.parameter_sweep(bars, "sma_cross",
                                 {"fast": [5, 20, 80], "slow": [40, 60]})
        self.assertTrue(rows)
        sharpes = [r["sharpe"] for r in rows]
        self.assertEqual(sharpes, sorted(sharpes, reverse=True))
        self.assertTrue(all(r["params"]["fast"] < r["params"]["slow"]
                            for r in rows))

    def test_walk_forward(self):
        bars = q.generate_demo_bars(1000)
        wf = q.walk_forward(bars, train_size=400, test_size=100)
        self.assertGreaterEqual(wf["num_folds"], 3)
        for fold in wf["folds"]:
            self.assertIn("test_return", fold)
            self.assertLess(fold["train_end"], fold["test_start"])

    def test_monte_carlo_ordering(self):
        res = q.backtest_strategy(q.generate_demo_bars(400), "sma_cross")
        mc = q.monte_carlo(res, paths=200)
        self.assertLessEqual(mc["final_return_p5"], mc["final_return_p50"])
        self.assertLessEqual(mc["final_return_p50"], mc["final_return_p95"])
        self.assertTrue(0 <= mc["prob_loss"] <= 1)

    def test_compare_strategies_sorted(self):
        results = q.compare_strategies(q.generate_demo_bars(400))
        self.assertEqual(len(results), len(q.STRATEGIES))
        sharpes = [r.metrics["sharpe"] for r in results]
        self.assertEqual(sharpes, sorted(sharpes, reverse=True))


class TestReporting(unittest.TestCase):
    def setUp(self):
        self.res = q.backtest_strategy(q.generate_demo_bars(300), "sma_cross")

    def test_summary_and_report(self):
        self.assertIn("Sharpe", q.format_summary(self.res))
        report = q.markdown_report(self.res)
        self.assertIn("最大回撤", report)
        self.assertIn("交易记录", report)

    def test_ascii_chart(self):
        chart = q.ascii_equity_chart(self.res.equity_curve)
        self.assertIn("█", chart)

    def test_exports(self):
        with tempfile.TemporaryDirectory() as td:
            eq, tr = Path(td) / "eq.csv", Path(td) / "tr.csv"
            q.write_equity_csv(self.res, eq)
            q.write_trades_csv(self.res, tr)
            with eq.open() as fh:
                self.assertEqual(len(list(csv.reader(fh))), 301)
            data = q.result_to_dict(self.res)
            self.assertEqual(data["strategy"], "sma_cross")

    def test_cli_demo_and_backtest(self):
        with tempfile.TemporaryDirectory() as td:
            out = str(Path(td) / "demo.csv")
            self.assertEqual(q.main(["demo", "--out", out, "--bars", "300"]), 0)
            self.assertEqual(q.main(
                ["backtest", "--csv", out, "--strategy", "momentum"]), 0)
            self.assertEqual(q.main(["compare", "--csv", out]), 0)
            self.assertEqual(q.main(["strategies"]), 0)


class TestStagedMarginShort(unittest.TestCase):
    def test_ibkr_threshold_constant(self):
        self.assertEqual(q.IBKR_MARGIN_MIN_EQUITY_USD, 2000.0)
        self.assertEqual(q.PHASE1_CASH_USD, 50.0)
        plan = q.staged_plan()
        self.assertFalse(plan["live_trading"])
        self.assertEqual(plan["phase1_mode"], "cash_long_only")

    def test_cash_phase_rejects_short(self):
        bars = make_bars([100 - i * 0.1 for i in range(300)])
        with self.assertRaises(ValueError):
            q.backtest_strategy(bars, "short_trend",
                                q.BacktestConfig(initial_cash=50))
        with self.assertRaises(ValueError):
            q.run_backtest(bars, [-1.0] * len(bars),
                           q.BacktestConfig(initial_cash=50))

    def test_margin_below_2000_rejected(self):
        bars = make_bars([100] * 300)
        with self.assertRaises(ValueError):
            q.backtest_strategy(
                bars, "short_trend",
                q.BacktestConfig(initial_cash=1999.99, account_mode="margin"))

    def test_short_profits_when_price_falls(self):
        closes = [100.0] * 210 + [100 - i * 0.5 for i in range(1, 61)]
        bars = make_bars(closes)
        res = q.backtest_strategy(
            bars, "short_trend",
            q.BacktestConfig(initial_cash=2000, account_mode="margin"))
        self.assertGreater(res.final_equity, 2000)
        self.assertTrue(any(tr.shares < 0 for tr in res.trades))

    def test_short_borrow_fee_and_margin_call(self):
        # 做空后暴涨：借券费计提 + 跌破维持保证金模拟强平
        closes = [100.0] * 210 + [99.0, 98.0] + [98 * (1.08 ** i) for i in range(1, 30)]
        bars = make_bars(closes)
        res = q.backtest_strategy(
            bars, "short_trend",
            q.BacktestConfig(initial_cash=2000, account_mode="margin",
                             short_borrow_fee_annual=0.05))
        self.assertGreater(res.total_costs, 0)
        self.assertLess(res.final_equity, 2000)

    def test_long_short_signals_range(self):
        bars = q.generate_demo_bars(400)
        sig = q.strat_long_short_trend(bars)
        self.assertTrue(all(s in (-1.0, 0.0, 1.0) for s in sig))

    def test_cli_staged_and_short(self):
        self.assertEqual(q.main(["staged"]), 0)
        self.assertEqual(q.main(["short"]), 0)


if __name__ == "__main__":
    unittest.main()
