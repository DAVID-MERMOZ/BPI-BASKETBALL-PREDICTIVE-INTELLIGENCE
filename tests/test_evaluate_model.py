import unittest

from scripts.evaluate_model import compute_score_baselines, compute_halftime_baseline, compute_metrics, home_win_probability, render


def row(home_win, fh, fa, total_mean=160, p10=145, p90=175, ot=None):
    pred = {
        "home_win": home_win, "away_win": 100 - home_win, "tie": 0.0,
        "total_mean": total_mean, "total_p10": p10, "total_p90": p90,
        "home_mean": 82, "away_mean": 78,
    }
    if ot is not None:
        pred["home_win_with_ot"] = ot
    return {"pred": pred, "final_home": fh, "final_away": fa}


class EvaluateTests(unittest.TestCase):
    def test_perfect_confident_predictions_have_zero_brier(self):
        m = compute_metrics([row(100, 90, 80), row(0, 70, 85)])
        self.assertAlmostEqual(m["brier"], 0.0)
        self.assertEqual(m["accuracy"], 1.0)

    def test_coin_flip_predictions_have_brier_025(self):
        m = compute_metrics([row(50, 90, 80), row(50, 70, 85)])
        self.assertAlmostEqual(m["brier"], 0.25)

    def test_coverage_and_bias(self):
        m = compute_metrics([row(60, 90, 80), row(60, 100, 90)])  # totaux 170 et 190
        self.assertEqual(m["p10_p90_coverage"], 0.5)
        self.assertAlmostEqual(m["total_bias"], 20.0)  # (10 + 30) / 2 : modèle sous-estime

    def test_overtime_probability_preferred_and_ties_split_for_old_rows(self):
        self.assertAlmostEqual(home_win_probability({"home_win": 55, "tie": 4, "home_win_with_ot": 57}), 0.57)
        self.assertAlmostEqual(home_win_probability({"home_win": 55, "tie": 4}), 0.57)

    def test_invalid_rows_are_skipped_and_marked_provisional(self):
        m = compute_metrics([row(60, 80, 80), {"pred": {}, "final_home": 90, "final_away": 80}, row(60, 90, 80)])
        self.assertEqual((m["n"], m["skipped"], m["provisional"]), (1, 2, True))
        self.assertIn("PROVISOIRE", render(m))


class HalftimeBaselineTests(unittest.TestCase):
    def _rows(self, n=40):
        rows = []
        for i in range(n):
            lead = 10 if i % 2 == 0 else -10
            r = row(90 if lead > 0 else 10, 90 if lead > 0 else 70, 80 if lead > 0 else 85)
            r["ht_home"], r["ht_away"] = (45, 35) if lead > 0 else (35, 45)
            rows.append(r)
        return rows

    def test_baseline_reports_leader_accuracy_and_interval(self):
        b = compute_halftime_baseline(self._rows())
        self.assertEqual(b["leader_accuracy"], 1.0)
        self.assertLessEqual(b["diff_low"], b["diff_high"])
        self.assertIn("règle simple", render(compute_metrics(self._rows()), b))

    def test_baseline_skipped_when_too_few_matches(self):
        self.assertEqual(compute_halftime_baseline(self._rows(5))["n"], 5)
        self.assertNotIn("règle simple", render(compute_metrics(self._rows(5)), compute_halftime_baseline(self._rows(5))))


class ScoreBaselineTests(unittest.TestCase):
    def _rows(self, model_total_error):
        rows = []
        for i in range(30):
            ht_h, ht_a = 40 + i % 5, 38 + i % 3
            fin_h, fin_a = ht_h + 41, ht_a + 39          # total final = 2 × total mi-temps + 4... déterministe
            r = row(60, fin_h, fin_a, total_mean=(fin_h + fin_a) + model_total_error)
            r["pred"]["home_mean"], r["pred"]["away_mean"] = fin_h, fin_a   # écart parfait
            r["ht_home"], r["ht_away"] = ht_h, ht_a
            rows.append(r)
        return rows

    def test_accurate_model_beats_baselines_with_ci_below_zero(self):
        s = compute_score_baselines(self._rows(0))
        self.assertAlmostEqual(s["total_model"], 0.0)
        self.assertAlmostEqual(s["margin_model"], 0.0)
        self.assertLess(s["margin_ci"][1], 0.0 + 1e-9)
        text = render(compute_metrics(self._rows(0)), None, s)
        self.assertIn("références simples", text)

    def test_biased_model_total_is_worse_than_regression(self):
        s = compute_score_baselines(self._rows(15))
        self.assertGreater(s["total_model"], s["total_ols"])
        self.assertGreater(s["total_ci"][0], 0.0)

    def test_too_few_matches_returns_only_count(self):
        self.assertEqual(compute_score_baselines(self._rows(0)[:5]), {"n": 5})


if __name__ == "__main__":
    unittest.main()
