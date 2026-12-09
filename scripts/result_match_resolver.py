"""Conservative matching of DataSportsAPI final games to archived BPI predictions."""
from datetime import datetime, timezone
from bpi_live_data import _norm


def _name(value):
    if isinstance(value, dict):
        return value.get("name") or value.get("shortName") or value.get("displayName") or ""
    return str(value or "")


def _time(value):
    if not value:
        return None
    if isinstance(value, (int, float)):
        # Accept Unix timestamps only when plausibly expressed in seconds.
        if value > 10_000_000_000:
            value = value / 1000
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (ValueError, OSError, OverflowError):
            return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _provider_start(match):
    for key in ("start_time", "startTime", "scheduled", "date", "datetime", "timestamp"):
        if match.get(key):
            return _time(match[key])
    return None


def resolve_prediction(match, predictions, max_minutes=180):
    """Return (canonical fixture_id, method, note), or (None, status, note).

    predictions are dicts with fixture_id, home_team, away_team,
    match_start_time_utc and competition.
    """
    provider_id = match.get("id")
    home = _norm(_name(match.get("home")))
    away = _norm(_name(match.get("away")))
    if not home or not away:
        return None, "insufficient", "Noms des équipes absents."

    if provider_id is not None:
        exact = [p for p in predictions if str(p["fixture_id"]) == str(provider_id)]
        if len(exact) == 1:
            p = exact[0]
            p_home, p_away = _norm(p.get("home_team")), _norm(p.get("away_team"))
            if (p_home, p_away) == (home, away):
                return int(p["fixture_id"]), "exact_id", "Identifiant fournisseur identique et équipes concordantes."
            if (p_home, p_away) == (away, home):
                return None, "reversed", "Identifiant identique mais ordre domicile/extérieur inversé."
            return None, "team_mismatch", "Identifiant identique mais noms des équipes discordants."
        if len(exact) > 1:
            return None, "ambiguous", "Plusieurs prédictions partagent cet identifiant."
    start = _provider_start(match)
    if start is None:
        return None, "insufficient", "Horaire du match fournisseur absent ou illisible."

    competition = str(match.get("competition") or match.get("league") or "").strip()
    candidates = []
    for p in predictions:
        if _norm(p.get("home_team")) != home or _norm(p.get("away_team")) != away:
            continue
        p_comp = str(p.get("competition") or "").strip()
        if competition and p_comp and _norm(competition) != _norm(p_comp):
            continue
        p_start = _time(p.get("match_start_time_utc"))
        if p_start is None:
            continue
        delta = abs((start - p_start).total_seconds()) / 60
        if delta <= max_minutes:
            candidates.append((delta, p))
    if len(candidates) == 1:
        delta, p = candidates[0]
        return int(p["fixture_id"]), "teams_time", f"Équipes dans le même ordre et horaire à {delta:.0f} min."
    if len(candidates) > 1:
        candidates.sort(key=lambda item: item[0])
        # Do not guess between close candidates; even the nearest must be clearly unique.
        if len(candidates) == 1 or candidates[1][0] - candidates[0][0] >= 30:
            delta, p = candidates[0]
            return int(p["fixture_id"]), "teams_time", f"Équipes dans le même ordre et horaire à {delta:.0f} min."
        return None, "ambiguous", "Plusieurs prédictions plausibles pour les mêmes équipes."
    reverse = any(
        _norm(p.get("home_team")) == away and _norm(p.get("away_team")) == home
        for p in predictions
    )
    if reverse:
        return None, "reversed", "Ordre domicile/extérieur inversé ou incompatible."
    return None, "unmatched", "Aucune prédiction ne satisfait les critères équipes/compétition/horaire."
