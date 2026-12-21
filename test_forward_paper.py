import unittest
from types import SimpleNamespace as NS
import forward_paper as fp

def bars(prices, start=1):
    return [NS(date=f"2026-01-{start+i:02d}", open=p, high=p, low=p,
               close=p, volume=0) for i, p in enumerate(prices)]

class ForwardPaperTest(unittest.TestCase):
    def make_state(self):
        pending = {n: {s: 1.0 for s in fp.SYMBOLS} for n in fp.STRATEGIES}
        state = fp.new_state("2026-01-01", "2026-01-01", pending)
        state["execute_not_before"] = "2026-01-02"
        return state

    def test_execute_next_open_and_ledger(self):
        state = self.make_state()
        data = {s: bars([100.0, 100.0, 110.0]) for s in fp.SYMBOLS}
        # signals_for needs real strategy bars; stub it for unit isolation
        orig = fp.signals_for
        fp.signals_for = lambda b, d: {n: {s: 1.0 for s in fp.SYMBOLS}
                                       for n in fp.STRATEGIES}
        try:
            ledger, trades = fp.process_new_days(state, data)
        finally:
            fp.signals_for = orig
        self.assertEqual(len(ledger), 2 * len(fp.STRATEGIES))
        self.assertTrue(trades)
        eq = fp.latest_equities(state)
        # bought at 100 on day2, marked 110 on day3, minus costs
        self.assertTrue(all(105 < v < 110 for v in eq.values()))

    def test_idempotent_rerun(self):
        state = self.make_state()
        data = {s: bars([100.0, 100.0]) for s in fp.SYMBOLS}
        orig = fp.signals_for
        fp.signals_for = lambda b, d: {n: {s: 0.0 for s in fp.SYMBOLS}
                                       for n in fp.STRATEGIES}
        try:
            fp.process_new_days(state, data)
            ledger2, trades2 = fp.process_new_days(state, data)
        finally:
            fp.signals_for = orig
        self.assertEqual(ledger2, [])
        self.assertEqual(trades2, [])

    def test_main_strategy_rule(self):
        state = self.make_state()
        for d in range(1, 21):
            for n in fp.STRATEGIES:
                state["history"].append(
                    {"date": f"2026-02-{d:02d}", "strategy": n,
                     "equity": 120.0 if n == fp.STRATEGIES[0] else 100.0})
        state["last_processed_date"] = "2026-02-20"
        fp.update_main_strategy(state)
        self.assertEqual(state["main_strategy"], fp.STRATEGIES[0])

if __name__ == "__main__":
    unittest.main()
