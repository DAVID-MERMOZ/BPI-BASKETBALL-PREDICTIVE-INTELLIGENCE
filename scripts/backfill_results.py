"""Rattrape les résultats finaux des prédictions BPI qui n'ont pas de résultat.

Le collecteur normal ne regarde que les 30 dernières minutes ; un match terminé
pendant une interruption est donc perdu. Ce script interroge directement
GET /fixtures/{id} pour chaque prédiction sans résultat.

Garde-fous :
- simulation par défaut ; aucune écriture sans --apply ;
- résultat accepté uniquement si le fournisseur indique le statut 'finished',
  deux scores entiers valides, et si les noms d'équipes correspondent à la prédiction ;
- les prédictions ne sont jamais modifiées ; ON CONFLICT DO NOTHING ;
- la réponse brute du fournisseur est conservée pour audit.
"""
import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bpi_live_data import LiveDataError, _get, _norm

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

# La limite du forfait semble être par minute : on attend la fenêtre suivante.
QUOTA_WAIT_SECONDS = 65
MAX_QUOTA_WAITS = 2


def _name(value):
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


def parse_final_result(payload, prediction):
    """Retourne (final_home, final_away, match) ou (None, None, raison)."""
    match = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(match, list) and len(match) == 1:
        match = match[0]
    if not isinstance(match, dict):
        return None, None, "réponse sans objet match exploitable"
    status = str((match.get("status") or {}).get("type") or "").casefold()
    if status != "finished":
        return None, None, f"statut fournisseur '{status or 'inconnu'}' (pas finished)"
    if match.get("id") is not None and str(match.get("id")) != str(prediction["fixture_id"]):
        return None, None, "identifiant du match différent de la prédiction"
    if _norm(_name(match.get("home"))) != _norm(prediction["home_team"]) \
            or _norm(_name(match.get("away"))) != _norm(prediction["away_team"]):
        return None, None, "noms d'équipes différents de la prédiction"
    home, away = _score(match.get("homeScore")), _score(match.get("awayScore"))
    if home is None or away is None:
        return None, None, "score final incomplet"
    return home, away, match


def backfill(api_key, database_url, apply=False, limit=60, pause=2.0, since="2026-12-02", min_age_hours=4):
    import psycopg

    found = rejected = 0
    quota_stop = False
    with psycopg.connect(database_url, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT DISTINCT ON (p.fixture_id)
                    p.fixture_id, p.home_team, p.away_team
                FROM public.bpi_predictions p
                LEFT JOIN public.bpi_match_results r ON r.fixture_id = p.fixture_id
                WHERE r.fixture_id IS NULL
                  AND p.created_at_utc >= %s::timestamptz
                  AND p.created_at_utc <= now() - make_interval(hours => %s)
                ORDER BY p.fixture_id, p.created_at_utc ASC
                LIMIT %s
            """, (since, int(min_age_hours), limit))
            pending = [{"fixture_id": int(r[0]), "home_team": str(r[1]), "away_team": str(r[2])}
                       for r in cur.fetchall()]
            logging.info("%d prédiction(s) sans résultat à examiner (mode %s).",
                         len(pending), "ÉCRITURE" if apply else "SIMULATION")
            for pred in pending:
                payload = None
                for attempt in range(MAX_QUOTA_WAITS + 1):
                    try:
                        payload = _get(f"/fixtures/{pred['fixture_id']}", api_key)
                        break
                    except LiveDataError as exc:
                        if "quota" in str(exc).casefold() or "429" in str(exc):
                            if attempt < MAX_QUOTA_WAITS:
                                logging.info("Limite API atteinte : attente de %d s puis reprise (%d/%d).",
                                             QUOTA_WAIT_SECONDS, attempt + 1, MAX_QUOTA_WAITS)
                                time.sleep(QUOTA_WAIT_SECONDS)
                                continue
                            logging.warning("Limite API toujours atteinte : arrêt propre. Relancer plus tard.")
                            quota_stop = True
                            break
                        logging.warning("Fixture %s : %s", pred["fixture_id"], exc)
                        rejected += 1
                        break
                if quota_stop:
                    break
                if payload is None:
                    continue
                home, away, detail = parse_final_result(payload, pred)
                if home is None:
                    rejected += 1
                    logging.info("Fixture %s (%s - %s) non retenue : %s",
                                 pred["fixture_id"], pred["home_team"], pred["away_team"], detail)
                else:
                    found += 1
                    logging.info("Fixture %s (%s - %s) : %s-%s confirmé finished.",
                                 pred["fixture_id"], pred["home_team"], pred["away_team"], home, away)
                    if apply:
                        cur.execute("""
                            INSERT INTO public.bpi_match_results (
                                fixture_id, final_home, final_away, provider_status,
                                provider_payload, fetched_at_utc, verified_at_utc,
                                verification_status, verification_note
                            )
                            VALUES (%s, %s, %s, 'finished', %s::jsonb, now(), now(), 'verified', %s)
                            ON CONFLICT (fixture_id) DO NOTHING
                        """, (
                            pred["fixture_id"], home, away,
                            json.dumps(detail, ensure_ascii=False),
                            "Rattrapage : statut finished et noms d'équipes confirmés par GET /fixtures/{id}.",
                        ))
                time.sleep(pause)
    logging.info("Terminé : %d résultat(s) %s, %d non retenu(s).",
                 found, "écrit(s)" if apply else "trouvé(s) (rien écrit)", rejected)
    return found, rejected


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="écrire dans Supabase (sinon simulation)")
    parser.add_argument("--limit", type=int, default=60, help="nombre maximal de matchs par exécution")
    parser.add_argument("--since", default="2026-12-02", help="le forfait DataSportsAPI ne couvre pas les données plus anciennes")
    parser.add_argument("--min-age-hours", type=int, default=4, help="ignore les prédictions récentes : le match est probablement encore en cours")
    args = parser.parse_args()
    api_key = os.getenv("DATASPORTSAPI_API_KEY", "").strip()
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not api_key or not database_url:
        raise SystemExit("Secrets DATASPORTSAPI_API_KEY et DATABASE_URL requis.")
    backfill(api_key, database_url, apply=args.apply, limit=args.limit, since=args.since, min_age_hours=args.min_age_hours)


if __name__ == "__main__":
    main()
