"""Collecte les résultats finaux des matchs BPI prédits, sans toucher aux prédictions."""
import json
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psycopg

from bpi_live_data import LiveDataError, get_recent_finished_matches, _norm
from scripts.monitor_live import _load_quota_state, _quota_cooldown_active, _record_quota_limit, _clear_quota_limit

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")


def _team_name(value):
    if isinstance(value, dict):
        return value.get("name") or value.get("shortName") or value.get("displayName") or ""
    return str(value or "")


def _score(value):
    if not isinstance(value, dict):
        return None
    current = value.get("current")
    if isinstance(current, bool) or not isinstance(current, (int, float)):
        return None
    if int(current) != current or current < 0:
        return None
    return int(current)


def collect_results(api_key=None, database_url=None):
    api_key = (api_key or os.getenv("DATASPORTSAPI_API_KEY", "")).strip()
    database_url = (database_url or os.getenv("DATABASE_URL", "")).strip()
    if not api_key:
        raise RuntimeError("Secret DATASPORTSAPI_API_KEY absent.")
    if not database_url:
        raise RuntimeError("Secret DATABASE_URL absent.")

    # Fenêtre 30 min > intervalle cron 10 min : les fins de matchs sont rattrapées
    # même si un lancement GitHub Actions est légèrement retardé.
    quota_state = _load_quota_state()
    if _quota_cooldown_active(quota_state):
        logging.warning("Collecte des résultats différée : pause API persistante active. Aucune requête envoyée.")
        return 0, 0
    try:
        finished = get_recent_finished_matches(api_key, minutes=30)
    except LiveDataError as exc:
        if "quota" in str(exc).casefold() or "429" in str(exc):
            _record_quota_limit(quota_state)
            logging.warning("Collecte des résultats différée après limitation API : %s", exc)
            return 0, 0
        raise
    _clear_quota_limit(quota_state)
    logging.info("%d match(s) terminé(s) reçus dans la fenêtre récente.", len(finished))

    with psycopg.connect(database_url, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT DISTINCT ON (fixture_id)
                    fixture_id, home_team, away_team
                FROM public.bpi_predictions
                ORDER BY fixture_id, created_at_utc ASC
            """)
            predictions = {
                int(row[0]): (str(row[1]), str(row[2]))
                for row in cur.fetchall()
            }

            saved = 0
            skipped = 0
            unmatched_finished = 0
            logging.info("%d prédiction(s) distincte(s) disponibles pour rapprochement.", len(predictions))
            for match in finished:
                fixture_id = match.get("id")
                if isinstance(fixture_id, bool) or not isinstance(fixture_id, int):
                    skipped += 1
                    continue
                expected = predictions.get(fixture_id)
                if expected is None:
                    unmatched_finished += 1
                    logging.info("Fixture terminée %s ignorée : aucune prédiction BPI centrale correspondante.", fixture_id)
                    continue
                if str(match.get("sport") or "").casefold() != "basketball":
                    logging.warning("Fixture %s ignorée : sport différent de basketball.", fixture_id)
                    skipped += 1
                    continue

                home = _team_name(match.get("home"))
                away = _team_name(match.get("away"))
                if not home or not away or (_norm(home), _norm(away)) != (_norm(expected[0]), _norm(expected[1])):
                    logging.warning("Fixture %s ignorée : équipes ou ordre domicile/extérieur non concordants.", fixture_id)
                    skipped += 1
                    continue

                home_score = _score(match.get("homeScore"))
                away_score = _score(match.get("awayScore"))
                status = match.get("status") or {}
                if home_score is None or away_score is None or status.get("type") != "finished":
                    logging.warning("Fixture %s ignorée : statut final ou score incomplet.", fixture_id)
                    skipped += 1
                    continue

                cur.execute("""
                    INSERT INTO public.bpi_match_results (
                        fixture_id, final_home, final_away, provider_status,
                        provider_payload, fetched_at_utc, verified_at_utc,
                        verification_status, verification_note
                    )
                    VALUES (%s, %s, %s, %s, %s::jsonb, now(), now(), 'verified', %s)
                    ON CONFLICT (fixture_id) DO NOTHING
                    RETURNING fixture_id
                """, (
                    fixture_id, home_score, away_score, str(status.get("type")),
                    json.dumps(match, ensure_ascii=False),
                    "Statut finished confirmé par DataSportsAPI; fixture_id et ordre des équipes concordent avec la prédiction originale.",
                ))
                if cur.fetchone() is not None:
                    saved += 1
                    logging.info("Résultat final vérifié et enregistré : fixture %s (%s-%s).",
                                 fixture_id, home_score, away_score)

    logging.info("Collecte terminée : %d résultat(s) ajouté(s), %d entrée(s) ignorée(s), %d match(s) terminé(s) sans prédiction correspondante.", saved, skipped, unmatched_finished)
    return saved, skipped


if __name__ == "__main__":
    try:
        collect_results()
    except (LiveDataError, psycopg.Error, RuntimeError, ValueError) as exc:
        logging.error("Collecteur de résultats interrompu : %s", exc)
        raise SystemExit(1)
