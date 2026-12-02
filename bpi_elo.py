"""Elo BPI strictement fondé sur des résultats explicitement vérifiés.

Les classements sont isolés par compétition/ligue. Les lignes non vérifiées,
incomplètes ou sans identifiants ne sont jamais utilisées.
"""
from datetime import datetime


def calculate_elo_ratings(results, initial_rating=1500.0, k_factor=20.0,
                           home_advantage=0.0):
    if initial_rating <= 0 or k_factor <= 0:
        raise ValueError("initial_rating et k_factor doivent être positifs.")

    eligible = []
    rejected = 0
    for row in results or []:
        if not isinstance(row, dict) or row.get("verified") is not True:
            rejected += 1
            continue
        required = ("played_at", "league_id", "home_team_id", "away_team_id",
                    "home_score", "away_score")
        if any(row.get(key) is None for key in required):
            rejected += 1
            continue
        if str(row["home_team_id"]) == str(row["away_team_id"]):
            rejected += 1
            continue
        try:
            played_at = datetime.fromisoformat(
                str(row["played_at"]).replace("Z", "+00:00")
            )
            hs, aws = float(row["home_score"]), float(row["away_score"])
            if hs < 0 or aws < 0:
                raise ValueError
        except (TypeError, ValueError):
            rejected += 1
            continue
        eligible.append((played_at, row, hs, aws))

    eligible.sort(key=lambda item: item[0])
    ratings = {}
    history = []
    for played_at, row, home_score, away_score in eligible:
        league = str(row["league_id"])
        home_id, away_id = str(row["home_team_id"]), str(row["away_team_id"])
        home_key, away_key = (league, home_id), (league, away_id)
        home_rating = ratings.get(home_key, float(initial_rating))
        away_rating = ratings.get(away_key, float(initial_rating))
        expected_home = 1.0 / (
            1.0 + 10.0 ** ((away_rating - (home_rating + home_advantage)) / 400.0)
        )
        expected_away = 1.0 - expected_home
        if home_score > away_score:
            actual_home, actual_away = 1.0, 0.0
        elif home_score < away_score:
            actual_home, actual_away = 0.0, 1.0
        else:
            actual_home = actual_away = 0.5

        # Ratings enregistrés avant le match : utilisables sans fuite future.
        history.append({
            "fixture_id": row.get("fixture_id"),
            "played_at": played_at.isoformat(),
            "league_id": league,
            "home_team_id": home_id,
            "away_team_id": away_id,
            "home_elo_before": round(home_rating, 3),
            "away_elo_before": round(away_rating, 3),
            "home_expected": round(expected_home, 6),
            "home_actual": actual_home,
        })
        ratings[home_key] = home_rating + k_factor * (actual_home - expected_home)
        ratings[away_key] = away_rating + k_factor * (actual_away - expected_away)

    final = {
        league: {team: round(rating, 3)
                 for (lg, team), rating in ratings.items() if lg == league}
        for league in sorted({key[0] for key in ratings})
    }
    return {
        "initial_rating": float(initial_rating),
        "k_factor": float(k_factor),
        "home_advantage": float(home_advantage),
        "eligible_verified_matches": len(eligible),
        "rejected_unverified_or_invalid": rejected,
        "ratings_by_league": final,
        "pre_match_history": history,
        "status": "descriptive_unless_backtested",
    }
