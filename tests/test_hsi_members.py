import importlib.util
import unittest

import pandas as pd

from scripts.hsi_members import ROOT, RELEASES, membership, timeline


class TestHsiMembership(unittest.TestCase):
    def test_no_anticipation_and_removed_stock(self):
        states = {"2021-06-07":{"1211.HK","3328.HK"}, "2021-09-06":{"1211.HK","3968.HK"}}
        months = pd.period_range("2021-06","2022-01",freq="M")
        result = membership(states, ["1211.HK","3328.HK","3968.HK"], months)
        self.assertTrue(result.iloc[0].isna().all())
        self.assertEqual(result.loc["2021-09"].tolist(), [1,1,0])
        self.assertEqual(result.loc["2021-10"].tolist(), [1,0,1])
        self.assertTrue(result.iloc[-1].isna().all())

    def test_month_end_effective_date(self):
        states = {"2026-01-31":{"0001.HK"}}
        result = membership(states, ["0001.HK"], pd.period_range("2026-01","2026-02",freq="M"))
        self.assertTrue(pd.isna(result.iloc[0,0]))
        self.assertEqual(result.iloc[1,0],1)

    @unittest.skipUnless(importlib.util.find_spec("fitz") and
                         all((ROOT/"validation/hsi"/f"h{s[:8]}.pdf").exists() for s in RELEASES),
                         "optional local archive of official review PDFs")
    def test_official_archive(self):
        states, sources = timeline(ROOT/"validation/hsi")
        self.assertEqual(len(sources),25)
        self.assertEqual(len(states["2021-03-15"]),55)
        self.assertEqual(len(states["2026-09-07"]),95)
        self.assertEqual(states["2025-12-08"]-states["2026-01-15"], {"0011.HK"})
        self.assertEqual(states["2026-09-07"]-states["2026-06-08"], {"2338.HK","1347.HK"})
        self.assertNotIn("3328.HK",states["2021-09-06"])
