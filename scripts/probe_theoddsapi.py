"""Test d'accès The Odds API.

Par défaut : liste des sports de basket (GRATUIT, aucun crédit consommé) et vérification
des clés utilisées par le projet. Avec SPORT_KEY : une requête de cotes (1 crédit) pour ce
sport, afin de voir les matchs et le nombre de bookmakers. N'affiche jamais la clé.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bpi_market import MarketOddsError, SPORT_RULES, _http_fetch, list_sports


def main():
    api_key = os.getenv("ODDS_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("Secret ODDS_API_KEY requis.")
    lines = ["## Test d'accès The Odds API"]
    try:
        sports, headers = list_sports(api_key, include_out_of_season=True)
    except MarketOddsError as exc:
        lines.append(f"- Accès : NON : {exc}")
        sports = None
    else:
        lines.append("- Accès : OUI (clé valide)")
        lines.append(f"- Crédits restants (si indiqué) : {headers.get('remaining')} ; utilisés : {headers.get('used')}")
        basket = [s for s in sports if str(s.get("key", "")).startswith("basketball")]
        by_key = {s["key"]: s for s in basket}
        lines.append("- Sports de basket proposés (saisons actives et hors saison) :")
        for s in basket:
            lines.append(f"  - {s['key']} : {s.get('title')} (actif : {s.get('active')})")
        lines.append("- Clés utilisées par BPI :")
        for _, key in SPORT_RULES:
            state = "présente" if key in by_key else "ABSENTE : à corriger dans bpi_market.py"
            lines.append(f"  - {key} : {state}")
    sport = (os.getenv("SPORT_KEY") or "").strip()
    if sport and sports is not None:
        try:
            data, headers = _http_fetch(
                f"/sports/{sport}/odds", api_key, {"regions": "eu", "markets": "h2h", "oddsFormat": "decimal"})
            lines.append(f"- Requête de cotes {sport} : {len(data)} match(s) ; crédits restants : {headers.get('remaining')} "
                         f"(coût de la requête : {headers.get('last')})")
            for ev in data[:8]:
                lines.append(f"  - {ev.get('home_team')} - {ev.get('away_team')} | début {ev.get('commence_time')} "
                             f"| {len(ev.get('bookmakers') or [])} bookmaker(s)")
        except MarketOddsError as exc:
            lines.append(f"- Requête de cotes {sport} : erreur : {exc}")
    text = "\n".join(lines)
    print(text)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


if __name__ == "__main__":
    main()
