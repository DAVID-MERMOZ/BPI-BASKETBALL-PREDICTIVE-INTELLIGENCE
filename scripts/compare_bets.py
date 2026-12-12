"""Compare des paris déjà joués avec ce que BPI avait estimé à la mi-temps (lecture seule).

Entrée : variable LEGS_JSON, liste d'objets
  {"home": str, "away": str, "kind": "total_over|total_under|margin_max|win_and_margin",
   "side": "home|away", "line": float, "won": bool}
- total_over/total_under : total de points du match (line = ligne du pari) ;
- margin_max : l'équipe "side" ne perd pas ou perd d'au plus `line` points ;
- win_and_margin : l'équipe "side" gagne et son écart reste <= line.
Pour chaque pari dont le match figure parmi les prédictions BPI (mi-temps), on calcule la
probabilité de BPI que le pari soit gagné (approximation normale sur les résultats du moteur).
BPI prédit à la mi-temps, les paris ont été placés avant : ce n'est pas une comparaison à armes égales.
"""
import difflib
import json
import math
import os
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

Z90 = 2.5631  # écart entre P10 et P90 en nombre d'écarts-types


def _norm(text):
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()


def _sim(a, b):
    return difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def _cdf(x, mean, sd):
    return 0.5 * (1 + math.erf((x - mean) / (max(sd, 1e-6) * math.sqrt(2))))


def leg_probability(leg, pred, ht_home, ht_away, swapped):
    """Probabilité BPI que le pari soit gagné, à partir du résumé du moteur (hors prolongation)."""
    total_sd = (pred["total_p90"] - pred["total_p10"]) / Z90
    margin_mean = pred["home_mean"] - pred["away_mean"]
    margin_sd = (pred["margin_p90"] - pred["margin_p10"]) / Z90
    if swapped:  # le match est enregistré avec domicile/extérieur inversés
        margin_mean = -margin_mean
    kind, line = leg["kind"], float(leg["line"])
    if kind == "total_over":
        return 1 - _cdf(line, pred["total_mean"], total_sd)
    if kind == "total_under":
        return _cdf(line, pred["total_mean"], total_sd)
    sign = 1 if leg["side"] == "home" else -1
    m_mean = sign * margin_mean  # écart du point de vue de l'équipe du pari
    if kind == "margin_max":
        return 1 - _cdf(-line, m_mean, margin_sd)  # P(écart >= -line)
    if kind == "win_and_margin":
        return max(0.0, _cdf(line, m_mean, margin_sd) - _cdf(0, m_mean, margin_sd))
    raise ValueError(kind)


def main():
    import psycopg
    legs = json.loads(os.environ["LEGS_JSON"])
    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT DISTINCT ON (fixture_id) home_team, away_team, halftime_home, halftime_away,
                   prediction_json
            FROM public.bpi_predictions
            WHERE created_at_utc >= '2026-12-08'
            ORDER BY fixture_id, created_at_utc ASC
        """)
        rows = cur.fetchall()
    print(f"{len(rows)} prédiction(s) BPI examinée(s) depuis le 8 décembre.")
    found = []
    for leg in legs:
        best = None
        for home, away, ht_h, ht_a, pred in rows:
            direct = min(_sim(leg["home"], home), _sim(leg["away"], away))
            swap = min(_sim(leg["home"], away), _sim(leg["away"], home))
            score, swapped = (direct, False) if direct >= swap else (swap, True)
            if best is None or score > best[0]:
                best = (score, swapped, home, away, ht_h, ht_a, pred)
        label = f'{leg["home"]} - {leg["away"]} | {leg["kind"]} {leg.get("side", "")} {leg["line"]}'
        if best and best[0] >= 0.75:
            p = leg_probability(leg, best[6], best[4], best[5], best[1])
            found.append((p, bool(leg["won"])))
            print(f"MATCH  {label} | mi-temps {best[4]}-{best[5]} | BPI {p:.0%} | résultat {'gagné' if leg['won'] else 'perdu'}")
        else:
            print(f"ABSENT {label} | pas de prédiction BPI | résultat {'gagné' if leg['won'] else 'perdu'}")
    if found:
        brier = sum((p - (1 if w else 0)) ** 2 for p, w in found) / len(found)
        hits = sum(1 for p, w in found if (p >= 0.5) == w)
        print(f"\n{len(found)} pari(s) couvert(s) par BPI : bien classés {hits}/{len(found)}, Brier {brier:.3f} (0,250 = pile ou face).")
    else:
        print("\nAucun pari n'a de prédiction BPI correspondante.")


if __name__ == "__main__":
    main()
