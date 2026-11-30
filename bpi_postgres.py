"""Persistance PostgreSQL centrale des prédictions BPI (côté serveur uniquement)."""
import json
import os

import psycopg


MODEL_VERSION = "BPI-MC-1.0"


def prediction_key(fixture_id, model_version=MODEL_VERSION):
    """Clé stable : une prédiction originale par fixture et version du modèle."""
    return f"datasportsapi:basketball:{int(fixture_id)}:halftime:{model_version}"


def save_live_prediction(
    fixture_id, competition, home_team, away_team, halftime_home, halftime_away,
    stats, prediction, workflow_run=None, database_url=None, source="live_monitor",
):
    """Insère une prédiction sans jamais écraser l'originale; renvoie True si créée."""
    url = (database_url or os.getenv("DATABASE_URL", "")).strip()
    if not url:
        raise RuntimeError("Secret DATABASE_URL absent : prédiction non persistée.")
    if source not in {"live_monitor", "streamlit", "manual_import"}:
        raise ValueError("Source de prédiction BPI invalide.")
    key = prediction_key(fixture_id)
    sql = """
        INSERT INTO public.bpi_predictions (
            prediction_key, fixture_id, source, competition,
            home_team, away_team, halftime_home, halftime_away,
            stats_json, prediction_json, model_version, created_by_workflow_run
        )
        VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s,
            %s::jsonb, %s::jsonb, %s, %s
        )
        ON CONFLICT DO NOTHING
        RETURNING id
    """
    with psycopg.connect(url, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    key, int(fixture_id), source, competition, home_team, away_team,
                    int(halftime_home), int(halftime_away),
                    json.dumps(stats, ensure_ascii=False),
                    json.dumps(prediction, ensure_ascii=False),
                    MODEL_VERSION, str(workflow_run) if workflow_run else None,
                ),
            )
            return cur.fetchone() is not None
