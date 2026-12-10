import unittest

from bpi_market import (MarketOddsError, MarketOddsSession, consensus, match_event,
                        sport_key_for)


def event(home, away, prices, event_id="e1"):
    """prices : liste de (bookmaker, prix domicile, prix extérieur)."""
    return {
        "id": event_id, "sport_key": "basketball_ncaab", "commence_time": "2026-12-10T00:00:00Z",
        "home_team": home, "away_team": away,
        "bookmakers": [{"key": b, "last_update": "t", "markets": [{"key": "h2h", "outcomes": [
            {"name": home, "price": ph}, {"name": away, "price": pa}]}]} for b, ph, pa in prices],
    }


class SportRulesTests(unittest.TestCase):
    def test_competitions_map_to_sport_keys(self):
        self.assertEqual(sport_key_for("NBA"), "basketball_nba")
        self.assertEqual(sport_key_for("NCAA Men's Division I"), "basketball_ncaab")
        self.assertEqual(sport_key_for("NCAA Women's Division I"), "basketball_wncaab")
        self.assertEqual(sport_key_for("EuroLeague"), "basketball_euroleague")
        self.assertIsNone(sport_key_for("Europe Cup"))
        self.assertIsNone(sport_key_for("Cook Islands U15"))


class MatchingTests(unittest.TestCase):
    def test_same_names_and_swapped_orientation(self):
        ev = [event("Southern Illinois Salukis", "Southeast Missouri State Redhawks", [("a", 1.5, 2.7)])]
        self.assertEqual(match_event(ev, "Southern Illinois Salukis", "Southeast Missouri State Redhawks")[1], False)
        self.assertEqual(match_event(ev, "Southeast Missouri State Redhawks", "Southern Illinois Salukis")[1], True)

    def test_short_vs_full_names_match(self):
        ev = [event("Texas Tech Red Raiders", "Drexel Dragons", [("a", 1.2, 4.5)])]
        self.assertIsNotNone(match_event(ev, "Texas Tech", "Drexel Dragons"))

    def test_unrelated_teams_do_not_match(self):
        ev = [event("Duke Blue Devils", "Kentucky Wildcats", [("a", 1.5, 2.7)])]
        self.assertIsNone(match_event(ev, "Texas Tech Red Raiders", "Drexel Dragons"))

    def test_ambiguous_candidates_are_rejected(self):
        ev = [event("Miami Heat", "Boston Celtics", [("a", 1.9, 1.9)], "e1"),
              event("Miami Heat", "Boston Celtics", [("a", 1.9, 1.9)], "e2")]
        self.assertIsNone(match_event(ev, "Miami Heat", "Boston Celtics"))


class ConsensusTests(unittest.TestCase):
    def test_fair_probabilities_sum_to_one_and_use_median(self):
        ev = event("A", "B", [("x", 1.50, 2.60), ("y", 1.55, 2.50), ("z", 1.45, 2.80)])
        c = consensus(ev)
        self.assertAlmostEqual(c["home_fair_probability"] + c["away_fair_probability"], 1.0, places=2)
        self.assertEqual(c["bookmakers_used"], 3)
        self.assertGreater(c["home_fair_probability"], 0.5)

    def test_swapped_orientation_flips_probabilities(self):
        ev = event("A", "B", [("x", 1.50, 2.60)])
        straight, swapped = consensus(ev), consensus(ev, swapped=True)
        self.assertAlmostEqual(straight["home_fair_probability"], swapped["away_fair_probability"])


class SessionTests(unittest.TestCase):
    def _fetcher(self, events, remaining="400", calls=None):
        def fetch(path, key, params=None):
            if calls is not None:
                calls.append(path)
            return events, {"remaining": remaining}
        return fetch

    def test_ok_snapshot_and_one_request_per_sport(self):
        calls = []
        ev = [event("A Team", "B Team", [("x", 1.5, 2.6)])]
        s = MarketOddsSession("k", fetch=self._fetcher(ev, calls=calls))
        first = s.snapshot("NCAA Men's Division I", "A Team", "B Team")
        s.snapshot("NCAA Men's Division I", "A Team", "B Team")
        self.assertEqual(first["status"], "OK")
        self.assertEqual(first["quota_remaining"], 400)
        self.assertEqual(len(calls), 1)

    def test_unsupported_competition_costs_nothing(self):
        calls = []
        s = MarketOddsSession("k", fetch=self._fetcher([], calls=calls))
        self.assertEqual(s.snapshot("Europe Cup", "A", "B")["status"], "UNSUPPORTED_COMPETITION")
        self.assertEqual(calls, [])

    def test_low_quota_disables_further_requests(self):
        calls = []
        s = MarketOddsSession("k", fetch=self._fetcher([], remaining="10", calls=calls), reserve=40)
        s.snapshot("NBA", "A", "B")
        out = s.snapshot("NCAA Men's Division I", "A", "B")
        self.assertEqual(out["status"], "ODDS_UNAVAILABLE")
        self.assertEqual(len(calls), 1)

    def test_http_error_is_recorded_not_raised_and_stops_session(self):
        def refuse(path, key, params=None):
            raise MarketOddsError("Clé The Odds API refusée (HTTP 401).")
        s = MarketOddsSession("k", fetch=refuse)
        self.assertEqual(s.snapshot("NBA", "A", "B")["status"], "ODDS_UNAVAILABLE")
        self.assertIn("401", s.disabled_reason)
        self.assertNotIn("k=", str(s.snapshot("NBA", "A", "B")))


if __name__ == "__main__":
    unittest.main()
