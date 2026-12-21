import unittest

import paper_run


def fake_payload(n=300):
    base = 1700000000
    return {"chart": {"result": [{
        "timestamp": [base + i * 86400 for i in range(n)],
        "indicators": {
            "quote": [{
                "open": [100.0 + i * 0.1 for i in range(n)],
                "high": [101.0 + i * 0.1 for i in range(n)],
                "low": [99.0 + i * 0.1 for i in range(n)],
                "close": [100.5 + i * 0.1 for i in range(n)],
                "volume": [1000000] * n,
            }],
            "adjclose": [{"adjclose": [50.25 + i * 0.05 for i in range(n)]}],
        },
    }]}}


class TestParseYahoo(unittest.TestCase):
    def test_rows_and_adjustment(self):
        rows = paper_run.parse_yahoo_chart(fake_payload())
        self.assertEqual(len(rows), 300)
        # adjclose is half of close -> OHLC scaled by 0.5
        self.assertAlmostEqual(rows[0][4], 50.25)
        self.assertAlmostEqual(rows[0][1], 50.0)

    def test_too_few_bars_rejected(self):
        with self.assertRaises(ValueError):
            paper_run.parse_yahoo_chart(fake_payload(50))

    def test_report_labels_paper_only(self):
        rows = paper_run.parse_yahoo_chart(fake_payload())
        report = paper_run.build_report("SPY", "test", rows, "M", "V",
                                        "2026-12-21")
        self.assertIn("no real orders", report)
        self.assertIn("SPY", report)


if __name__ == "__main__":
    unittest.main()
