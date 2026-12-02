"""Contexte pré-match BPI (forme et classement) via DataSportsAPI.

Les réponses sont rattachées au fixture exact et horodatées. Les erreurs
(quota, couverture, identifiants manquants) sont non bloquantes.
"""
from datetime import datetime, timezone

from bpi_live_data import _get, LiveDataError


def _unwrap(payload):
    data = payload.get("data") if isinstance(payload, dict) else None
    return data if isinstance(data, dict) else {}


def collect_team_context(fixture, api_key):
    """Collecte forme de compétition + classement du fixture, sans deviner d'ID."""
    fixture_id = fixture.get("id")
    league = fixture.get("league") or {}
    season = fixture.get("season") or {}
    context = {
        "source": "DataSportsAPI",
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "fixture_id": fixture_id,
        "league_id": league.get("id"),
        "season_id": season.get("id"),
        "home_team": (fixture.get("home") or {}).get("name"),
        "away_team": (fixture.get("away") or {}).get("name"),
        "home_team_id": (fixture.get("home") or {}).get("id"),
        "away_team_id": (fixture.get("away") or {}).get("id"),
        "form": None,
        "standings": None,
        "warnings": [],
    }
    if not fixture_id:
        context["warnings"].append("Identifiant du match absent : forme et classement non collectés.")
        return context

    # L'endpoint /form renvoie les résultats récents dans la compétition.
    try:
        context["form"] = _unwrap(_get(f"/fixtures/{int(fixture_id)}/form", api_key))
    except LiveDataError as exc:
        context["warnings"].append(f"Forme indisponible : {exc}")

    # L'endpoint /standings choisit la bonne poule/conférence pour ce match.
    try:
        payload = _get(f"/fixtures/{int(fixture_id)}/standings", api_key)
        if isinstance(payload, dict):
            context["standings"] = {
                "rows": payload.get("data") if isinstance(payload.get("data"), list) else [],
                "meta": payload.get("meta") if isinstance(payload.get("meta"), dict) else {},
            }
    except LiveDataError as exc:
        context["warnings"].append(f"Classement indisponible : {exc}")

    if context["form"] is None and context["standings"] is None:
        context["warnings"].append("Aucun contexte d'équipe exploitable n'a été reçu. La prédiction ne doit pas inventer ces données.")
    return context


def summarize_team_context(context):
    """Produit deux lignes lisibles, sans calculer de statistiques absentes."""
    form = context.get("form") or {}
    standings = context.get("standings") or {}
    rows = standings.get("rows") or []
    summary = {}
    for side in ("home", "away"):
        team_form = form.get(side) if isinstance(form, dict) else None
        results = team_form.get("results") if isinstance(team_form, dict) else None
        recent = team_form.get("lastFixtures") if isinstance(team_form, dict) else None
        if not isinstance(recent, list):
            recent = []
        summary[side] = {
            "position_form": team_form.get("position") if isinstance(team_form, dict) else None,
            "wins_form": team_form.get("wins") if isinstance(team_form, dict) else None,
            "losses_form": team_form.get("losses") if isinstance(team_form, dict) else None,
            "recent_results": results if isinstance(results, list) else [],
            "recent_matches": recent,
            "standing": next(
                (row for row in rows
                 if isinstance(row, dict)
                 and (row.get("team") or {}).get("id") == ((context.get("home_team_id") if side == "home" else context.get("away_team_id")))),
                None,
            ),
        }
    return summary
