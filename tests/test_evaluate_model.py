import unittest

from scripts.evaluate_model import compute_metrics, home_win_probability, render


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


if __name__ == "__main__":
    unittest.main()
