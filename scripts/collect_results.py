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

from bpi_live_data import LiveDataError, get_recent_finished_matches, _norm, is_finished, status_label
from scripts.monitor_live import _load_quota_state, _quota_cooldown_active, _record_quota_limit, _clear_quota_limit
from scripts.result_match_resolver import resolve_prediction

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
                    fixture_id, home_team, away_team, match_start_time_utc, competition
                FROM public.bpi_predictions
                ORDER BY fixture_id, created_at_utc ASC
            """)
            predictions = [
                {"fixture_id": int(row[0]), "home_team": str(row[1]),
                 "away_team": str(row[2]), "match_start_time_utc": row[3],
                 "competition": row[4]}
                for row in cur.fetchall()
            ]

            # Revisit durable unmatched fixtures even after they leave the provider's 30-minute window.
            cur.execute("""
                SELECT provider_fixture_id, provider_payload
                FROM public.bpi_unmatched_provider_results
                WHERE resolution_status = 'pending'
                ORDER BY last_seen_at_utc ASC
                LIMIT 250
            """)
            pending_payloads = {}
            for provider_id, payload in cur.fetchall():
                if isinstance(payload, str):
                    payload = json.loads(payload)
                if isinstance(payload, dict):
                    pending_payloads[int(provider_id)] = payload
            # Fresh provider payload takes precedence over its archived copy.
            for match in finished:
                if isinstance(match, dict) and isinstance(match.get("id"), int):
                    pending_payloads[match["id"]] = match

            saved = 0
            skipped = 0
            unmatched_finished = 0
            logging.info("%d prédiction(s) distincte(s) disponibles; %d fixture(s) en attente à réexaminer.",
                         len(predictions), len(pending_payloads))
            for match in pending_payloads.values():
                provider_id = match.get("id")
                if isinstance(provider_id, bool) or not isinstance(provider_id, int):
                    skipped += 1
                    continue
                if str(match.get("sport") or "").casefold() != "basketball":
                    logging.warning("Fixture fournisseur %s ignorée : sport différent de basketball.", provider_id)
                    skipped += 1
                    continue

                status = status_label(match)
                home_score = _score(match.get("homeScore"))
                away_score = _score(match.get("awayScore"))
                if home_score is None or away_score is None or not is_finished(match):
                    logging.warning("Fixture fournisseur %s ignorée : statut final ou score incomplet (%s).", provider_id, status)
                    skipped += 1
                    continue

                canonical_id, method, note = resolve_prediction(match, predictions)
                if canonical_id is None:
                    unmatched_finished += 1
                    cur.execute("""
                        INSERT INTO public.bpi_unmatched_provider_results (
                            provider_fixture_id, provider_payload, provider_status,
                            first_seen_at_utc, last_seen_at_utc, attempts, resolution_status
                        )
                        VALUES (%s, %s::jsonb, %s, now(), now(), 1, 'pending')
                        ON CONFLICT (provider_fixture_id) DO UPDATE SET
                            provider_payload = EXCLUDED.provider_payload,
                            provider_status = EXCLUDED.provider_status,
                            last_seen_at_utc = now(),
                            attempts = public.bpi_unmatched_provider_results.attempts + 1
                        WHERE public.bpi_unmatched_provider_results.resolution_status = 'pending'
                    """, (provider_id, json.dumps(match, ensure_ascii=False), status))
                    logging.info("Fixture fournisseur %s conservée en file de rapprochement (%s) : %s", provider_id, method, note)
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
                    canonical_id, home_score, away_score, status,
                    json.dumps(match, ensure_ascii=False),
                    f"Statut finished confirmé par DataSportsAPI; rapprochement {method}. {note} Identifiant fournisseur conservé dans provider_payload: {provider_id}.",
                ))
                inserted = cur.fetchone() is not None
                if inserted:
                    saved += 1
                    logging.info("Résultat final vérifié : prédiction BPI %s liée au fixture fournisseur %s (%s-%s) via %s.",
                                 canonical_id, provider_id, home_score, away_score, method)
                else:
                    # A verified result is immutable here. A changed provider score is queued for
                    # explicit review; it never silently overwrites the authoritative row.
                    cur.execute("""
                        SELECT final_home, final_away
                        FROM public.bpi_match_results
                        WHERE fixture_id = %s
                    """, (canonical_id,))
                    existing = cur.fetchone()
                    if existing is not None and (int(existing[0]), int(existing[1])) != (home_score, away_score):
                        cur.execute("""
                            INSERT INTO public.bpi_result_correction_candidates (
                                fixture_id, current_home, current_away, proposed_home, proposed_away,
                                provider_status, provider_payload
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                            ON CONFLICT (fixture_id, proposed_home, proposed_away) DO UPDATE SET
                                last_seen_at_utc = now(),
                                occurrences = public.bpi_result_correction_candidates.occurrences + 1,
                                provider_status = EXCLUDED.provider_status,
                                provider_payload = EXCLUDED.provider_payload
                            WHERE public.bpi_result_correction_candidates.review_status = 'pending'
                        """, (canonical_id, int(existing[0]), int(existing[1]), home_score, away_score,
                              status, json.dumps(match, ensure_ascii=False)))
                        logging.warning(
                            "Correction de score mise en revue pour fixture %s : %s-%s -> %s-%s.",
                            canonical_id, existing[0], existing[1], home_score, away_score
                        )

                # Close a previously unmatched provider fixture only after a safe resolver match.
                cur.execute("""
                    UPDATE public.bpi_unmatched_provider_results
                    SET resolution_status = 'resolved',
                        canonical_fixture_id = %s,
                        resolution_method = %s,
                        resolution_note = %s,
                        resolved_at_utc = now(),
                        last_seen_at_utc = now()
                    WHERE provider_fixture_id = %s
                      AND resolution_status = 'pending'
                """, (canonical_id, method, note, provider_id))

    logging.info("Collecte terminée : %d résultat(s) ajouté(s), %d entrée(s) ignorée(s), %d match(s) terminé(s) sans prédiction correspondante.", saved, skipped, unmatched_finished)
    return saved, skipped


if __name__ == "__main__":
    failed = False
    try:
        collect_results()
    except (LiveDataError, psycopg.Error, RuntimeError, ValueError) as exc:
        logging.error("Collecteur de résultats interrompu : %s", exc)
        failed = True
    # Rattrapage des matchs que la fenêtre de 30 minutes n'a pas vus (lancements GitHub espacés).
    if not _quota_cooldown_active(_load_quota_state()):
        from scripts.backfill_results import run_catch_up
        run_catch_up(
            os.getenv("DATASPORTSAPI_API_KEY", "").strip(), os.getenv("DATABASE_URL", "").strip(),
            on_quota=lambda: _record_quota_limit(_load_quota_state()),
        )
    if failed:
        raise SystemExit(1)
