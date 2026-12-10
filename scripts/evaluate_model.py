"""Évaluation du modèle BPI sur les matchs dont le résultat final est vérifié.

Lecture seule : aucune écriture dans Supabase.
Une seule prédiction par match (la plus ancienne), pour ne pas compter deux fois
un même match. Les chiffres sont provisoires tant qu'il y a moins de 100 matchs.

Points de repère :
- Brier du modèle à comparer à 0,25 (toujours 50 %) et au Brier d'un modèle qui
  prédit toujours la fréquence observée des victoires à domicile.
- Couverture de l'intervalle P10–P90 du total : attendue autour de 80 %.
- Le score final du fournisseur peut inclure les prolongations.
"""
import json
import math
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

THRESHOLD = 100
BINS = [(0, 20), (20, 40), (40, 60), (60, 80), (80, 100.0001)]


def home_win_probability(pred):
    """Probabilité (0–1) de victoire à domicile ; prolongations incluses si dispo."""
    if pred.get("home_win_with_ot") is not None:
        return float(pred["home_win_with_ot"]) / 100.0
    # Anciennes prédictions : égalité répartie à parts égales.
    return (float(pred["home_win"]) + 0.5 * float(pred.get("tie", 0.0))) / 100.0


def compute_metrics(rows):
    """rows : liste de dicts {pred: dict, final_home: int, final_away: int}."""
    usable = []
    for r in rows:
        p = r["pred"]
        try:
            prob = home_win_probability(p)
            total_mean = float(p["total_mean"])
            lo, hi = float(p["total_p10"]), float(p["total_p90"])
            margin_mean = float(p["home_mean"]) - float(p["away_mean"])
        except (KeyError, TypeError, ValueError):
            continue
        if r["final_home"] == r["final_away"]:
            continue  # résultat nul impossible en basket : donnée suspecte
        usable.append((prob, total_mean, lo, hi, margin_mean, r["final_home"], r["final_away"]))
    n = len(usable)
    out = {"n": n, "provisional": n < THRESHOLD, "skipped": len(rows) - n}
    if n == 0:
        return out

    outcomes = [1.0 if fh > fa else 0.0 for *_, fh, fa in usable]
    probs = [u[0] for u in usable]
    out["home_win_rate"] = sum(outcomes) / n
    out["brier"] = sum((p - o) ** 2 for p, o in zip(probs, outcomes)) / n
    out["brier_coin_flip"] = 0.25
    base = out["home_win_rate"]
    out["brier_home_rate_baseline"] = sum((base - o) ** 2 for o in outcomes) / n
    out["accuracy"] = sum((p >= 0.5) == (o == 1.0) for p, o in zip(probs, outcomes)) / n
    out["log_loss"] = -sum(
        math.log(min(max(p if o else 1 - p, 1e-6), 1)) for p, o in zip(probs, outcomes)
    ) / n

    totals = [fh + fa for *_, fh, fa in usable]
    out["total_mae"] = sum(abs(u[1] - t) for u, t in zip(usable, totals)) / n
    out["total_bias"] = sum(t - u[1] for u, t in zip(usable, totals)) / n  # >0 : le modèle sous-estime
    out["p10_p90_coverage"] = sum(u[2] <= t <= u[3] for u, t in zip(usable, totals)) / n
    margins = [fh - fa for *_, fh, fa in usable]
    out["margin_mae"] = sum(abs(u[4] - m) for u, m in zip(usable, margins)) / n

    calib = []
    for lo_b, hi_b in BINS:
        idx = [i for i, p in enumerate(probs) if lo_b <= p * 100 < hi_b]
        if idx:
            calib.append({
                "bin": f"{lo_b}-{min(hi_b, 100):.0f}%",
                "n": len(idx),
                "predicted": sum(probs[i] for i in idx) / len(idx),
                "observed": sum(outcomes[i] for i in idx) / len(idx),
            })
    out["calibration"] = calib
    return out


def render(m):
    if not m.get("n"):
        return "Aucun match vérifié exploitable."
    pct = lambda x: f"{x * 100:.1f} %"
    lines = [
        f"## Évaluation BPI sur {m['n']} matchs vérifiés"
        + (" (PROVISOIRE : moins de 100 matchs)" if m["provisional"] else ""),
        "",
        "### Probabilité de victoire à domicile",
        f"- Brier modèle : {m['brier']:.3f}  (pile ou face : 0.250 ; toujours la fréquence observée "
        f"{pct(m['home_win_rate'])} : {m['brier_home_rate_baseline']:.3f})",
        f"- Vainqueur correct : {pct(m['accuracy'])}",
        f"- Log-loss : {m['log_loss']:.3f}",
        "",
        "### Total de points",
        f"- Erreur moyenne : {m['total_mae']:.1f} points",
        f"- Biais : {m['total_bias']:+.1f} points (positif : le modèle sous-estime)",
        f"- Intervalle P10–P90 contient le total réel : {pct(m['p10_p90_coverage'])} (attendu ~80 %)",
        f"- Erreur moyenne sur l'écart de score : {m['margin_mae']:.1f} points",
        "",
        "### Calibration (probabilité annoncée vs fréquence observée)",
    ]
    for c in m["calibration"]:
        lines.append(f"- {c['bin']:>8} : {c['n']:>3} matchs, annoncé {pct(c['predicted'])}, observé {pct(c['observed'])}")
    if m["skipped"]:
        lines += ["", f"{m['skipped']} match(s) écarté(s) (champs manquants ou score nul)."]
    return "\n".join(lines)


def load_rows(database_url):
    import psycopg

    with psycopg.connect(database_url, connect_timeout=10) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT DISTINCT ON (p.fixture_id)
                p.prediction_json, r.final_home, r.final_away
            FROM public.bpi_predictions p
            JOIN public.bpi_match_results r ON r.fixture_id = p.fixture_id
            WHERE r.verification_status = 'verified'
            ORDER BY p.fixture_id, p.created_at_utc ASC
        """)
        rows = []
        for pred, fh, fa in cur.fetchall():
            if isinstance(pred, str):
                pred = json.loads(pred)
            rows.append({"pred": pred, "final_home": int(fh), "final_away": int(fa)})
    return rows


def main():
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise SystemExit("Secret DATABASE_URL requis.")
    text = render(compute_metrics(load_rows(database_url)))
    print(text)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


if __name__ == "__main__":
    main()
