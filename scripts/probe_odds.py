"""Test d'accès aux cotes DataSportsAPI (lecture seule, une seule requête).

Dit si le forfait donne accès à GET /fixtures/{id}/odds et montre la structure
réelle des marchés. Sans fixture_id fourni, prend la prédiction la plus récente
de la base. N'affiche jamais de secret.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bpi_odds import OddsError, analyze_live_odds, get_fixture_odds


def latest_fixture(database_url):
    import psycopg

    with psycopg.connect(database_url, connect_timeout=10) as conn, conn.cursor() as cur:
        cur.execute("SELECT fixture_id, home_team, away_team FROM public.bpi_predictions "
                    "ORDER BY created_at_utc DESC LIMIT 1")
        row = cur.fetchone()
    return row


def describe(markets):
    lines = [f"- Marchés reçus : {len(markets)}"]
    for market in markets[:15]:
        if not isinstance(market, dict):
            lines.append(f"  - entrée de type {type(market).__name__}")
            continue
        choices = market.get("choices") or market.get("outcomes") or market.get("selections") or []
        names = [str(c.get("name") or c.get("label") or c.get("key")) for c in choices if isinstance(c, dict)]
        lines.append(
            f"  - {market.get('key') or market.get('kind') or market.get('name')} | période={market.get('period')} "
            f"| ligne={market.get('line')} | live={market.get('live')} | suspendu={market.get('suspended')} "
            f"| choix={names}"
        )
    if len(markets) > 15:
        lines.append(f"  - … et {len(markets) - 15} autre(s)")
    usable = analyze_live_odds(markets)
    lines.append(f"- Marchés exploitables par le module actuel (live, non suspendus, 2 issues) : {len(usable['markets'])}")
    if not usable["markets"]:
        lines.append("  (normal si le match est terminé : les cotes live disparaissent)")
    return lines


def main():
    api_key = os.getenv("DATASPORTSAPI_API_KEY", "").strip()
    database_url = os.getenv("DATABASE_URL", "").strip()
    fixture = (os.getenv("FIXTURE_ID") or "").strip()
    if not api_key:
        raise SystemExit("Secret DATASPORTSAPI_API_KEY requis.")
    label = ""
    if not fixture:
        if not database_url:
            raise SystemExit("Donner un FIXTURE_ID ou le secret DATABASE_URL.")
        found = latest_fixture(database_url)
        if not found:
            raise SystemExit("Aucune prédiction en base.")
        fixture, label = str(found[0]), f" ({found[1]} - {found[2]})"
    lines = [f"## Test d'accès aux cotes : fixture {fixture}{label}"]
    try:
        markets = get_fixture_odds(fixture, api_key)
        lines.append("- Accès : OUI (le forfait donne accès à l'endpoint des cotes)")
        lines += describe(markets)
    except OddsError as exc:
        lines.append(f"- Accès : NON ou erreur : {exc}")
    text = "\n".join(lines)
    print(text)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


if __name__ == "__main__":
    main()
