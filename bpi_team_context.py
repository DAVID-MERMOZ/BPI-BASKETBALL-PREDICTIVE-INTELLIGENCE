"""Contexte pré-match BPI (forme, résultats récents et classement).

Les données restent descriptives tant qu'une validation chronologique n'a pas
démontré leur valeur prédictive. Aucun champ manquant n'est imputé.
"""
from datetime import datetime, timezone
from bpi_live_data import _get, LiveDataError


def _data(payload):
    return payload.get("data") if isinstance(payload, dict) else None


def _team_id(row):
    team = row.get("team") if isinstance(row, dict) else None
    return str(team.get("id")) if isinstance(team, dict) and team.get("id") is not None else None


def collect_team_context(fixture, api_key):
    fixture_id = fixture.get("id")
    league = fixture.get("league") or {}
    season = fixture.get("season") or {}
    context = {
        "source": "DataSportsAPI",
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "fixture_id": fixture_id, "league_id": league.get("id"),
        "season_id": season.get("id"),
        "fixture_start_utc": fixture.get("startTime") or fixture.get("start_time"),
        "home_team": (fixture.get("home") or {}).get("name"),
        "away_team": (fixture.get("away") or {}).get("name"),
        "home_team_id": (fixture.get("home") or {}).get("id"),
        "away_team_id": (fixture.get("away") or {}).get("id"),
        "form": None, "team_form": None, "standings": None, "warnings": [],
    }
    if not fixture_id:
        context["warnings"].append("Identifiant du match absent : contexte non collecté.")
        return context

    endpoints = (
        ("form", f"/fixtures/{int(fixture_id)}/form"),
        ("team_form", f"/fixtures/{int(fixture_id)}/team-form"),
        ("standings", f"/fixtures/{int(fixture_id)}/standings"),
    )
    for key, path in endpoints:
        try:
            payload = _get(path, api_key)
            data = _data(payload)
            if key == "standings":
                context[key] = {
                    "rows": data if isinstance(data, list) else [],
                    "meta": payload.get("meta") if isinstance(payload.get("meta"), dict) else {},
                }
            else:
                context[key] = data if isinstance(data, (dict, list)) else None
        except LiveDataError as exc:
            context["warnings"].append(f"{key} indisponible : {exc}")

    if not any(context.get(k) for k in ("form", "team_form", "standings")):
        context["warnings"].append("Aucune donnée de contexte exploitable.")
    return context


def _recent_for_side(team_form, side):
    if isinstance(team_form, dict):
        value = team_form.get(side)
        if isinstance(value, dict):
            value = value.get("matches") or value.get("fixtures") or value.get("data") or []
        return value if isinstance(value, list) else []
    if isinstance(team_form, list):
        wanted = "home" if side == "home" else "away"
        return [x for x in team_form if isinstance(x, dict)
                and str(x.get("side", "")).lower() == wanted]
    return []


def _metrics(matches, fixture_start):
    valid = []
    for match in matches:
        if not isinstance(match, dict):
            continue
        try:
            scored = float(match["scoreFor"])
            conceded = float(match["scoreAgainst"])
        except (KeyError, TypeError, ValueError):
            continue
        valid.append((match, scored, conceded))
    scored_values = [x[1] for x in valid]
    conceded_values = [x[2] for x in valid]
    results = [str(x[0].get("result", "")).upper() for x in valid]
    wins = sum(r in ("W", "WIN", "WON") for r in results)
    losses = sum(r in ("L", "LOSS", "LOST") for r in results)
    rest_days = None
    dated = []
    for match, _, _ in valid:
        raw = match.get("startTime") or match.get("start_time")
        if raw:
            try:
                dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                dated.append(dt)
            except ValueError:
                pass
    if fixture_start and dated:
        try:
            target = datetime.fromisoformat(str(fixture_start).replace("Z", "+00:00"))
            if target.tzinfo is None:
                target = target.replace(tzinfo=timezone.utc)
            previous = max((d for d in dated if d < target), default=None)
            if previous:
                rest_days = round((target - previous).total_seconds() / 86400, 2)
        except ValueError:
            pass
    return {
        "sample_size": len(valid),
        "wins": wins if results else None,
        "losses": losses if results else None,
        "win_rate_pct": round(100 * wins / len(results), 1) if results else None,
        "avg_points_for": round(sum(scored_values) / len(scored_values), 2) if scored_values else None,
        "avg_points_against": round(sum(conceded_values) / len(conceded_values), 2) if conceded_values else None,
        "avg_point_diff": round(sum(a-b for a,b in zip(scored_values, conceded_values)) / len(valid), 2) if valid else None,
        "rest_days": rest_days,
        "recent_results": results,
    }


def summarize_team_context(context):
    form = context.get("form") or {}
    standings = context.get("standings") or {}
    standing_rows = standings.get("rows") or []
    summary = {}
    for side in ("home", "away"):
        team_id = context.get(f"{side}_team_id")
        team_form = form.get(side) if isinstance(form, dict) else None
        recent = _recent_for_side(context.get("team_form"), side)
        standing = next((row for row in standing_rows if _team_id(row) == str(team_id)), None)
        form_results = team_form.get("results") if isinstance(team_form, dict) else None
        summary[side] = {
            "position_form": team_form.get("position") if isinstance(team_form, dict) else None,
            "wins_form": team_form.get("wins") if isinstance(team_form, dict) else None,
            "losses_form": team_form.get("losses") if isinstance(team_form, dict) else None,
            "recent_results": form_results if isinstance(form_results, list) else [],
            "recent_matches": recent,
            "metrics": _metrics(recent, context.get("fixture_start_utc")),
            "standing": standing,
        }
    return summary
