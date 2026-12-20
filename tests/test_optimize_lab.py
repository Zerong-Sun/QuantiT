import importlib.util
import unittest

import numpy as np
import pandas as pd

from scripts.optimize_lab import minimum_variance, replay, shrinkage, step


class TestOptimizer(unittest.TestCase):
    def test_cost_drift_and_closing(self):
        target = pd.Series([.5,.5])
        drift, net, stress, traded = step(target*0, target, pd.Series([.2,0.]))
        self.assertAlmostEqual(drift.iloc[0], .6/1.1)
        self.assertAlmostEqual(net, .999*1.1-1)
        self.assertAlmostEqual(stress, .998*1.1-1)
        self.assertEqual(traded, 1)
        _, net, _, traded = step(drift, target, target*0, True)
        self.assertAlmostEqual(traded, 1+1/11)
        self.assertAlmostEqual(net, (1-.001/11)*.999-1)

    def test_ledoit_wolf(self):
        x = np.random.default_rng(7).normal(size=(120,5))*np.arange(1,6)
        x -= x.mean(axis=0)
        samples = np.einsum("ni,nj->nij", x, x)
        cov = samples.mean(axis=0)
        target = np.trace(cov)/5*np.eye(5)
        beta = np.square(samples-cov).sum()/len(x)**2
        alpha = min(1., beta/np.square(target-cov).sum())
        expected = (1-alpha)*cov+alpha*target
        np.testing.assert_allclose(shrinkage(pd.DataFrame(x))/252, expected)

    def test_no_backfill(self):
        px = pd.DataFrame({"x":[10.,np.nan,11.]}, index=pd.date_range("2024-01-01", periods=3, freq="MS"))
        with self.assertRaisesRegex(ValueError, "opening"):
            replay(px, px, "2024-01", "2024-02")

    @unittest.skipUnless(importlib.util.find_spec("pypfopt"), "optional PyPortfolioOpt")
    def test_lag_and_limits(self):
        rng = np.random.default_rng(22)
        px = pd.DataFrame((1+rng.normal(size=(270,24))*.01).cumprod(axis=0),
                          index=pd.bdate_range("2023-01-01", periods=270))
        date = px.index[-3]
        w = minimum_variance(px, date)
        px.loc[date:,0] *= 10
        pd.testing.assert_series_equal(w, minimum_variance(px, date))
        self.assertAlmostEqual(float(w.sum()), 1.)
        self.assertTrue(w.between(.009999,.100001).all())
