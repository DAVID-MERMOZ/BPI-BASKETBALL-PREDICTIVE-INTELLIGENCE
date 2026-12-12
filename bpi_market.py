"""Cotes du marché (The Odds API) enregistrées au moment de la prédiction.

Sert uniquement à COMPARER plus tard le modèle au marché. Aucune probabilité du modèle
n'est ajustée, aucune mise n'est recommandée.

Économie de crédits (1 marché × 1 région = 1 crédit par requête) :
- seules les compétitions couvertes sont interrogées ;
- une requête par sport et par cycle suffit pour tous les matchs de ce sport (cache) ;
- arrêt dès que le quota restant passe sous une réserve, ou sur erreur 401/429.
"""
import math
import statistics
import unicodedata
from datetime import datetime, timezone
from difflib import SequenceMatcher

import requests

BASE_URL = "https://api.the-odds-api.com/v4"
REGIONS = "eu"
MARKETS = "h2h"
DEFAULT_RESERVE = 40  # crédits gardés en réserve pour ne jamais tomber à zéro

# Compétitions du fournisseur de données -> clé de sport The Odds API.
# Clés à valider avec scripts/probe_theoddsapi.py (liste des sports : gratuite).
SPORT_RULES = (
    (("wnba",), "basketball_wnba"),
    (("euroleague",), "basketball_euroleague"),
    (("ncaa", "women"), "basketball_wncaab"),
    (("ncaa",), "basketball_ncaab"),
    (("nba",), "basketball_nba"),
)


class MarketOddsError(Exception):
    """Erreur lisible, sans jamais contenir la clé d'API."""


def sport_key_for(competition):
    name = _norm(competition)
    for words, sport in SPORT_RULES:
        if all(w in name for w in words):
            return sport
    return None


def _norm(text):
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    cleaned = "".join(ch if ch.isalnum() else " " for ch in text.casefold())
    return " ".join(cleaned.split())


def _similarity(a, b):
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.0
    ta, tb = set(a.split()), set(b.split())
    jaccard = len(ta & tb) / len(ta | tb)
    contained = 1.0 if (a in b or b in a) and min(len(ta), len(tb)) >= 2 else 0.0
    return max(SequenceMatcher(None, a, b).ratio(), jaccard, 0.9 * contained)


def match_event(events, home, away, threshold=0.82):
    """Retrouve le match par noms d'équipes. Retourne (événement, inversé) ou None.

    Les deux équipes doivent correspondre et le meilleur candidat doit être net.
    """
    scored = []
    for event in events or []:
        eh, ea = event.get("home_team"), event.get("away_team")
        straight = min(_similarity(home, eh), _similarity(away, ea))
        swapped = min(_similarity(home, ea), _similarity(away, eh))
        best, flag = (straight, False) if straight >= swapped else (swapped, True)
        scored.append((best, flag, event))
    scored.sort(key=lambda t: -t[0])
    if not scored or scored[0][0] < threshold:
        return None
    if len(scored) > 1 and scored[1][0] >= scored[0][0] - 0.05 and scored[1][0] >= threshold:
        return None  # ambigu : mieux vaut ne rien enregistrer
    return scored[0][2], scored[0][1]


def _bookmaker_labels(book):
    """Toutes les étiquettes normalisées disponibles pour un opérateur."""
    if not isinstance(book, dict):
        return set()
    return {_norm(book.get(field)) for field in ("key", "title", "name") if _norm(book.get(field))}


def _is_betclic(book, aliases):
    """Détecte Betclic dans toutes les étiquettes disponibles du fournisseur."""
    labels = _bookmaker_labels(book)
    return any(label == alias or label.startswith(alias + " ") for label in labels for alias in aliases)


def bookmaker_coverage(event, betclic_aliases=("betclic",)):
    """Betclic seul suffit ; sinon trois opérateurs distincts avec deux prix h2h valides."""
    if not isinstance(event, dict):
        return {"bookmakers_count": 0, "bookmakers": [], "betclic_present": False,
                "eligible": False, "eligibility_reason": "invalid_event"}

    aliases = {_norm(alias) for alias in betclic_aliases if _norm(alias)}
    operators = []
    betclic_present = False
    home, away = event.get("home_team"), event.get("away_team")

    for book in event.get("bookmakers") or []:
        if not isinstance(book, dict):
            continue
        labels = _bookmaker_labels(book)
        if not labels:
            continue
        has_valid_h2h = False
        for market in book.get("markets") or []:
            if not isinstance(market, dict) or market.get("key") != "h2h":
                continue
            prices = {o.get("name"): o.get("price") for o in market.get("outcomes") or [] if isinstance(o, dict)}
            try:
                hp, ap = float(prices.get(home)), float(prices.get(away))
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(hp) and math.isfinite(ap) and hp > 1.0 and ap > 1.0:
                has_valid_h2h = True
                break
        if not has_valid_h2h:
            continue

        is_betclic = _is_betclic(book, aliases)
        matches = [op for op in operators if op["labels"] & labels]
        if matches:
            canonical = matches[0]
            canonical["labels"].update(labels)
            canonical["betclic"] = canonical["betclic"] or is_betclic
            for duplicate in matches[1:]:
                canonical["labels"].update(duplicate["labels"])
                canonical["betclic"] = canonical["betclic"] or duplicate["betclic"]
                operators.remove(duplicate)
        else:
            operators.append({"labels": set(labels), "betclic": is_betclic})
        betclic_present = betclic_present or is_betclic

    count = len(operators)
    eligible = betclic_present or count >= 3
    reason = "betclic_present" if betclic_present else ("three_or_more_bookmakers" if count >= 3 else "insufficient_bookmaker_coverage")
    return {"bookmakers_count": count, "bookmakers": [sorted(op["labels"])[0] for op in operators],
            "betclic_present": betclic_present, "eligible": eligible, "eligibility_reason": reason}


def consensus(event, swapped=False):
    """Probabilités sans marge (médiane des bookmakers) pour domicile/extérieur du fournisseur de données."""
    eh, ea = event.get("home_team"), event.get("away_team")
    books, home_p, away_p, overrounds = [], [], [], []
    for book in event.get("bookmakers") or []:
        for market in book.get("markets") or []:
            if market.get("key") != "h2h":
                continue
            prices = {o.get("name"): o.get("price") for o in market.get("outcomes") or []}
            ph, pa = prices.get(eh), prices.get(ea)
            try:
                ph, pa = float(ph), float(pa)
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(ph) and math.isfinite(pa)) or ph <= 1.0 or pa <= 1.0:
                continue
            ih, ia = 1.0 / ph, 1.0 / pa
            total = ih + ia
            fh, fa = ih / total, ia / total
            if swapped:
                fh, fa, ph, pa = fa, fh, pa, ph
            home_p.append(fh)
            away_p.append(fa)
            overrounds.append(total - 1.0)
            books.append({"book": book.get("key"), "home": ph, "away": pa,
                          "last_update": market.get("last_update") or book.get("last_update")})
    if not books:
        return None
    return {
        "bookmakers_used": len(books),
        "home_fair_probability": statistics.median(home_p),
        "away_fair_probability": statistics.median(away_p),
        "median_overround": statistics.median(overrounds),
        "bookmakers": books[:15],
    }


def _http_fetch(path, api_key, params=None):
    query = {"apiKey": api_key, **(params or {})}
    try:
        response = requests.get(f"{BASE_URL}{path}", params=query, timeout=20)
    except requests.RequestException as exc:
        raise MarketOddsError(f"Réseau indisponible ({type(exc).__name__}).") from None
    headers = {
        "remaining": response.headers.get("x-requests-remaining"),
        "used": response.headers.get("x-requests-used"),
        "last": response.headers.get("x-requests-last"),
    }
    if response.status_code == 401:
        raise MarketOddsError("Clé The Odds API refusée (HTTP 401).")
    if response.status_code == 429:
        raise MarketOddsError("Limite de requêtes The Odds API atteinte (HTTP 429).")
    if response.status_code != 200:
        raise MarketOddsError(f"The Odds API a répondu HTTP {response.status_code}.")
    try:
        return response.json(), headers
    except ValueError:
        raise MarketOddsError("Réponse The Odds API illisible.") from None


def list_sports(api_key, fetch=_http_fetch, include_out_of_season=False):
    """Liste des sports : ne consomme aucun crédit.

    include_out_of_season=True demande aussi les ligues hors saison, utile pour
    vérifier les clés configurées sans les activer en production.
    """
    params = {"all": "true"} if include_out_of_season else None
    if params is None:
        data, headers = fetch("/sports", api_key)
    else:
        data, headers = fetch("/sports", api_key, params)
    return data, headers


class MarketOddsSession:
    """Une session par cycle du scanner : cache par sport, réserve de crédits, jamais d'exception."""

    def __init__(self, api_key, fetch=_http_fetch, reserve=DEFAULT_RESERVE):
        self.api_key = api_key
        self.fetch = fetch
        self.reserve = reserve
        self.cache = {}
        self.remaining = None
        self.disabled_reason = None

    def _events(self, sport):
        if sport in self.cache:
            return self.cache[sport]
        data, headers = self.fetch(
            f"/sports/{sport}/odds", self.api_key,
            {"regions": REGIONS, "markets": MARKETS, "oddsFormat": "decimal"},
        )
        try:
            self.remaining = int(float(headers.get("remaining")))
        except (TypeError, ValueError):
            pass
        if self.remaining is not None and self.remaining < self.reserve:
            self.disabled_reason = f"Réserve de crédits atteinte ({self.remaining} restants)."
        self.cache[sport] = data if isinstance(data, list) else []
        return self.cache[sport]

    def snapshot(self, competition, home, away):
        captured_at = datetime.now(timezone.utc).isoformat()
        base = {"provider": "the-odds-api", "captured_at": captured_at, "competition": competition}
        if self.disabled_reason:
            return {**base, "status": "ODDS_UNAVAILABLE", "reason": self.disabled_reason}
        sport = sport_key_for(competition)
        if sport is None:
            return {**base, "status": "UNSUPPORTED_COMPETITION"}
        try:
            events = self._events(sport)
        except MarketOddsError as exc:
            if "401" in str(exc) or "429" in str(exc):
                self.disabled_reason = str(exc)
            else:
                self.cache[sport] = []  # sport hors saison : inutile de réinterroger à chaque match
            return {**base, "status": "ODDS_UNAVAILABLE", "reason": str(exc), "sport_key": sport}
        found = match_event(events, home, away)
        if not found:
            return {**base, "status": "NO_EVENT", "sport_key": sport, "events_seen": len(events),
                    "quota_remaining": self.remaining}
        event, swapped = found
        coverage = bookmaker_coverage(event)
        result = consensus(event, swapped)
        if not result:
            return {**base, "status": "NO_MARKET", "sport_key": sport, "event_id": event.get("id"),
                    "quota_remaining": self.remaining, **coverage}
        return {**base, "status": "OK", "sport_key": sport, "event_id": event.get("id"),
                "commence_time": event.get("commence_time"), "quota_remaining": self.remaining,
                **coverage, **result}
