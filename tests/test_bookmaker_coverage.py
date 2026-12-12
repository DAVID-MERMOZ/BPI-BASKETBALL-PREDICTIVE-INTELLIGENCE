import unittest

from bpi_market import bookmaker_coverage, consensus


def bookmaker(key, home=1.8, away=2.0):
    return {
        "key": key,
        "markets": [{
            "key": "h2h",
            "outcomes": [
                {"name": "Home", "price": home},
                {"name": "Away", "price": away},
            ],
        }],
    }


class BookmakerCoverageTests(unittest.TestCase):
    def event(self, books):
        return {"home_team": "Home", "away_team": "Away", "bookmakers": books}

    def test_betclic_alone_is_eligible(self):
        result = bookmaker_coverage(self.event([bookmaker("betclic")]))
        self.assertTrue(result["eligible"])
        self.assertTrue(result["betclic_present"])
        self.assertEqual(result["bookmakers_count"], 1)
        self.assertEqual(result["eligibility_reason"], "betclic_present")

    def test_two_non_betclic_bookmakers_are_rejected(self):
        result = bookmaker_coverage(self.event([
            bookmaker("book-a"), bookmaker("book-b")
        ]))
        self.assertFalse(result["eligible"])
        self.assertFalse(result["betclic_present"])
        self.assertEqual(result["bookmakers_count"], 2)

    def test_three_non_betclic_bookmakers_are_eligible(self):
        result = bookmaker_coverage(self.event([
            bookmaker("book-a"), bookmaker("book-b"), bookmaker("book-c")
        ]))
        self.assertTrue(result["eligible"])
        self.assertEqual(result["bookmakers_count"], 3)
        self.assertEqual(result["eligibility_reason"], "three_or_more_bookmakers")

    def test_betclic_plus_other_bookmaker_is_eligible(self):
        result = bookmaker_coverage(self.event([
            bookmaker("betclic_fr"), bookmaker("book-a")
        ]))
        self.assertTrue(result["eligible"])
        self.assertTrue(result["betclic_present"])

    def test_duplicate_bookmaker_is_counted_once(self):
        result = bookmaker_coverage(self.event([
            bookmaker("book-a"), bookmaker("book-a"), bookmaker("book-b")
        ]))
        self.assertFalse(result["eligible"])
        self.assertEqual(result["bookmakers_count"], 2)

    def test_invalid_or_incomplete_market_does_not_count(self):
        result = bookmaker_coverage(self.event([
            bookmaker("book-a", away=None),
            {"key": "book-b", "markets": [{"key": "spreads", "outcomes": []}]},
        ]))
        self.assertFalse(result["eligible"])
        self.assertEqual(result["bookmakers_count"], 0)

    def test_betclic_detected_from_title_even_when_key_is_generic(self):
        book = bookmaker("operator_742")
        book["title"] = "Betclic"
        result = bookmaker_coverage(self.event([book]))
        self.assertTrue(result["eligible"])
        self.assertTrue(result["betclic_present"])
        self.assertEqual(result["bookmakers_count"], 1)

    def test_betclic_detected_from_name_even_when_key_is_generic(self):
        book = bookmaker("operator_742")
        book["name"] = "Betclic France"
        result = bookmaker_coverage(self.event([book]))
        self.assertTrue(result["eligible"])
        self.assertTrue(result["betclic_present"])

    def test_non_finite_prices_do_not_count(self):
        for bad_price in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(price=bad_price):
                result = bookmaker_coverage(self.event([
                    bookmaker("book-a", home=bad_price),
                    bookmaker("book-b", away=bad_price),
                    bookmaker("book-c"),
                ]))
                self.assertFalse(result["eligible"])
                self.assertEqual(result["bookmakers_count"], 1)

    def test_same_operator_with_different_keys_and_same_title_counts_once(self):
        first = bookmaker("operator-1")
        first["title"] = "Book Alpha"
        second = bookmaker("operator-2")
        second["title"] = "Book Alpha"
        result = bookmaker_coverage(self.event([first, second, bookmaker("book-b")]))
        self.assertFalse(result["eligible"])
        self.assertEqual(result["bookmakers_count"], 2)

    def test_same_key_with_conflicting_labels_counts_once_and_keeps_betclic(self):
        first = bookmaker("operator-1")
        first["title"] = "Generic"
        second = bookmaker("operator-1")
        second["title"] = "Betclic"
        result = bookmaker_coverage(self.event([first, second]))
        self.assertTrue(result["eligible"])
        self.assertTrue(result["betclic_present"])
        self.assertEqual(result["bookmakers_count"], 1)
    def test_empty_event_is_not_eligible(self):
        result = bookmaker_coverage(None)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["bookmakers_count"], 0)

    def test_consensus_ignores_non_finite_prices(self):
        event = self.event([
            bookmaker("book-a", home=float("nan")),
            bookmaker("book-b", away=float("inf")),
            bookmaker("book-c"),
        ])
        result = consensus(event)
        self.assertIsNotNone(result)
        self.assertEqual(result["bookmakers_used"], 1)
        self.assertTrue(0 < result["home_fair_probability"] < 1)
        self.assertTrue(0 < result["away_fair_probability"] < 1)


if __name__ == "__main__":
    unittest.main()
