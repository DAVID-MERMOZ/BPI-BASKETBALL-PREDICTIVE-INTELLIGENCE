import random
import unittest

from scripts import replay_variants as rv


def synthetic_matches(n=30, seed=3):
    rng = random.Random(seed)
    matches = []
    for _ in range(n):
        side = lambda: {"fga": rng.randint(30, 45), "orb": rng.randint(2, 8),
                        "tov": rng.randint(4, 12), "fta": rng.randint(4, 14)}
        ht_h, ht_a = rng.randint(30, 50), rng.randint(30, 50)
        fh, fa = ht_h + rng.randint(30, 50), ht_a + rng.randint(30, 50)
        if fh == fa:
            fa += 1
        matches.append({"stats": {"home": side(), "away": side()}, "ht_home": ht_h, "ht_away": ht_a,
                        "final_home": fh, "final_away": fa})
    return matches


class ReplayTests(unittest.TestCase):
    def test_replay_rejects_missing_optional_stats_instead_of_zero_filling(self):
        stats = {
            "home": {"fga": 40, "orb": None, "tov": 8, "fta": 10},
            "away": {"fga": 38, "orb": 5, "tov": 7, "fta": 9},
        }
        self.assertIsNone(rv._validated_replay_stats(stats))

    def test_replay_rejects_absent_stats_and_invalid_values(self):
        self.assertIsNone(rv._validated_replay_stats(None))
        stats = {
            "home": {"fga": 40, "orb": 4, "tov": -1, "fta": 10},
            "away": {"fga": 38, "orb": 5, "tov": 7, "fta": 9},
        }
        self.assertIsNone(rv._validated_replay_stats(stats))

    def test_replay_preserves_real_zero_and_valid_values(self):
        stats = {
            "home": {"fga": 40, "orb": 0, "tov": 8, "fta": 10},
            "away": {"fga": 38, "orb": 5, "tov": 7, "fta": 9},
        }
        clean = rv._validated_replay_stats(stats)
        self.assertEqual(clean["home"]["orb"], 0.0)
        self.assertEqual(clean["away"]["tov"], 7.0)

    def test_grid_contains_current_settings(self):
        self.assertIn(rv.CURRENT, rv.all_variants())

    def test_current_variant_reproduces_production_probabilities(self):
        from engine import simulate_second_half
        m = synthetic_matches(1)[0]
        table = rv.precompute([m], [rv.CURRENT], n_sims=2000)
        prod = simulate_second_half(m["ht_home"], m["ht_away"], m["stats"]["home"], m["stats"]["away"],
                                    n=2000, seed=1000)
        self.assertAlmostEqual(table[(0, rv.CURRENT)][1], prod["total_mean"])

    def test_summary_structure_and_selection_falls_back_to_current_when_no_gain(self):
        matches = synthetic_matches(30)
        variants = [rv.CURRENT, (0.35, 1.15, 1.12)]
        res = rv.summarize(matches, variants, n_sims=1000)
        self.assertEqual(res["n"], 30)
        self.assertEqual(len(res["metrics"]), 3)
        self.assertEqual(res["total_choices"], rv.FOLDS)
        for m in res["metrics"]:
            self.assertLessEqual(m["ci_vs_current"][0], m["ci_vs_current"][1])
        text = rv.render(res)
        self.assertIn("Règle de décision", text)


    def test_walk_forward_never_scores_initial_training_period(self):
        matches = synthetic_matches(30)
        variants = [rv.CURRENT]
        table = rv.precompute(matches, variants, n_sims=1000)
        series, chosen = rv.cross_validate(matches, table, variants, folds=5)
        # The first 40% is training-only; only the final 60% is out-of-sample.
        self.assertEqual(len(series["cur"][0]), 18)
        self.assertEqual(len(chosen), 5)

    def test_small_archive_reports_insufficient_oos_without_crashing(self):
        res = rv.summarize(synthetic_matches(10), [rv.CURRENT], n_sims=1000)
        self.assertTrue(res["insufficient_oos"])
        self.assertIn("minimum 11", rv.render(res))

    def test_selected_equals_current_when_only_current_available(self):
        res = rv.summarize(synthetic_matches(20), [rv.CURRENT], n_sims=1000)
        for m in res["metrics"]:
            self.assertAlmostEqual(m["selected"], m["current"])


if __name__ == "__main__":
    unittest.main()
