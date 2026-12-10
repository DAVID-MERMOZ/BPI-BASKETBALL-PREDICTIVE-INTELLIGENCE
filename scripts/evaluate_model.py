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
import random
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


def _normal_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def compute_halftime_baseline(rows):
    """Compare le modèle à une règle simple fondée uniquement sur le score à la mi-temps.

    Référence : P(domicile gagne) = Φ(écart_mi-temps / σ), avec un seul paramètre σ
    ajusté sur les mêmes matchs (avantage accordé à la référence : comparaison prudente).
    """
    data = []
    for r in rows:
        ht_h, ht_a = r.get("ht_home"), r.get("ht_away")
        if ht_h is None or ht_a is None or r["final_home"] == r["final_away"]:
            continue
        try:
            prob = home_win_probability(r["pred"])
        except (KeyError, TypeError, ValueError):
            continue
        data.append((prob, ht_h - ht_a, 1.0 if r["final_home"] > r["final_away"] else 0.0))
    n = len(data)
    if n < 10:
        return {"n": n}

    def brier_for(sigma, subset):
        return sum((_normal_cdf(m / sigma) - o) ** 2 for _, m, o in subset) / len(subset)

    sigma = min((x / 2 for x in range(10, 61)), key=lambda sg: brier_for(sg, data))
    decided = [(m, o) for _, m, o in data if m != 0]
    leader_acc = sum((m > 0) == (o == 1.0) for m, o in decided) / len(decided) if decided else None
    model_brier = sum((p - o) ** 2 for p, _, o in data) / n
    base_brier = brier_for(sigma, data)

    rng = random.Random(12345)
    diffs = []
    for _ in range(2000):
        sample = [data[rng.randrange(n)] for _ in range(n)]
        diffs.append(
            sum((_normal_cdf(m / sigma) - o) ** 2 for _, m, o in sample) / n
            - sum((p - o) ** 2 for p, _, o in sample) / n
        )
    diffs.sort()
    return {
        "n": n,
        "sigma": sigma,
        "leader_accuracy": leader_acc,
        "leader_n": len(decided),
        "model_brier": model_brier,
        "baseline_brier": base_brier,
        "skill": 1.0 - model_brier / base_brier if base_brier else None,
        "diff_low": diffs[int(0.025 * len(diffs))],
        "diff_high": diffs[int(0.975 * len(diffs)) - 1],
    }


def _ols(xs, ys):
    """Régression linéaire simple y = a + b·x (retourne a, b)."""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    var = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var if var else 0.0
    return my - b * mx, b


def _mae_diff_ci(model_err, base_err, seed=2024):
    """Intervalle bootstrap à 95 % de MAE(modèle) - MAE(référence) ; négatif = modèle meilleur."""
    n = len(model_err)
    rng = random.Random(seed)
    diffs = []
    for _ in range(2000):
        idx = [rng.randrange(n) for _ in range(n)]
        diffs.append(sum(model_err[i] for i in idx) / n - sum(base_err[i] for i in idx) / n)
    diffs.sort()
    return diffs[int(0.025 * len(diffs))], diffs[int(0.975 * len(diffs)) - 1]


def compute_score_baselines(rows):
    """Total de points et écart de score : modèle contre références fondées sur la mi-temps.

    Références (paramètres ajustés sur les mêmes matchs : avantage à la référence) :
    - total  : « 2 × total de la mi-temps » (sans paramètre) et régression a + b·total_mi-temps ;
    - écart  : « écart final = écart à la mi-temps » et régression a + b·écart_mi-temps.
    """
    data = []
    for r in rows:
        if r.get("ht_home") is None or r.get("ht_away") is None:
            continue
        try:
            pred = r["pred"]
            data.append((
                float(pred["total_mean"]), float(pred["home_mean"]) - float(pred["away_mean"]),
                r["ht_home"] + r["ht_away"], r["ht_home"] - r["ht_away"],
                r["final_home"] + r["final_away"], r["final_home"] - r["final_away"],
            ))
        except (KeyError, TypeError, ValueError):
            continue
    n = len(data)
    if n < 10:
        return {"n": n}
    m_tot, m_mar, h_tot, h_mar, f_tot, f_mar = zip(*data)

    a_t, b_t = _ols(h_tot, f_tot)
    a_m, b_m = _ols(h_mar, f_mar)
    err = lambda pred, actual: [abs(p - a) for p, a in zip(pred, actual)]
    e_model_t = err(m_tot, f_tot)
    e_double = err([2 * x for x in h_tot], f_tot)
    e_ols_t = err([a_t + b_t * x for x in h_tot], f_tot)
    e_model_m = err(m_mar, f_mar)
    e_same = err(h_mar, f_mar)
    e_ols_m = err([a_m + b_m * x for x in h_mar], f_mar)
    mean = lambda v: sum(v) / len(v)
    return {
        "n": n,
        "total_model": mean(e_model_t), "total_double": mean(e_double), "total_ols": mean(e_ols_t),
        "total_ci": _mae_diff_ci(e_model_t, e_ols_t),
        "margin_model": mean(e_model_m), "margin_same": mean(e_same), "margin_ols": mean(e_ols_m),
        "margin_ci": _mae_diff_ci(e_model_m, e_ols_m),
    }


MIN_GROUP = 8


def compute_by_competition(rows):
    """Découpe par compétition : modèle contre régressions de référence ajustées sur l'ensemble.

    Les références (σ du vainqueur, régressions du total et de l'écart) sont ajustées
    une seule fois sur tous les matchs, puis appliquées à chaque groupe.
    Les compétitions de moins de MIN_GROUP matchs sont regroupées dans « Autres ».
    """
    data = []
    for r in rows:
        if r.get("ht_home") is None or r.get("ht_away") is None or r["final_home"] == r["final_away"]:
            continue
        try:
            pred = r["pred"]
            data.append({
                "comp": (r.get("competition") or "Inconnue").strip() or "Inconnue",
                "prob": home_win_probability(pred),
                "m_tot": float(pred["total_mean"]),
                "m_mar": float(pred["home_mean"]) - float(pred["away_mean"]),
                "h_tot": r["ht_home"] + r["ht_away"], "h_mar": r["ht_home"] - r["ht_away"],
                "f_tot": r["final_home"] + r["final_away"], "f_mar": r["final_home"] - r["final_away"],
            })
        except (KeyError, TypeError, ValueError):
            continue
    n = len(data)
    if n < 2 * MIN_GROUP:
        return []
    sigma = min((x / 2 for x in range(10, 61)),
                key=lambda sg: sum((_normal_cdf(d["h_mar"] / sg) - (d["f_mar"] > 0)) ** 2 for d in data))
    a_t, b_t = _ols([d["h_tot"] for d in data], [d["f_tot"] for d in data])
    a_m, b_m = _ols([d["h_mar"] for d in data], [d["f_mar"] for d in data])

    groups = {}
    for d in data:
        groups.setdefault(d["comp"], []).append(d)
    big = {k: v for k, v in groups.items() if len(v) >= MIN_GROUP}
    other = [d for k, v in groups.items() if len(v) < MIN_GROUP for d in v]
    if len(other) >= MIN_GROUP:
        big["Autres (petites compétitions)"] = other

    out = []
    for name, g in big.items():
        k = len(g)
        mean = lambda v: sum(v) / len(v)
        out.append({
            "competition": name, "n": k,
            "brier_model": mean([(d["prob"] - (d["f_mar"] > 0)) ** 2 for d in g]),
            "brier_base": mean([(_normal_cdf(d["h_mar"] / sigma) - (d["f_mar"] > 0)) ** 2 for d in g]),
            "total_model": mean([abs(d["m_tot"] - d["f_tot"]) for d in g]),
            "total_base": mean([abs(a_t + b_t * d["h_tot"] - d["f_tot"]) for d in g]),
            "total_bias": mean([d["f_tot"] - d["m_tot"] for d in g]),
            "margin_model": mean([abs(d["m_mar"] - d["f_mar"]) for d in g]),
            "margin_base": mean([abs(a_m + b_m * d["h_mar"] - d["f_mar"]) for d in g]),
        })
    return sorted(out, key=lambda x: -x["n"])


MIN_MARKET_MATCHES = 30


def compute_market_comparison(rows):
    """Modèle contre probabilités sans marge du marché, sur les matchs qui ont des cotes enregistrées."""
    data = []
    for r in rows:
        mk = r.get("market") or {}
        if mk.get("status") != "OK" or r["final_home"] == r["final_away"]:
            continue
        try:
            market_p = float(mk["home_fair_probability"])
            model_p = home_win_probability(r["pred"])
        except (KeyError, TypeError, ValueError):
            continue
        data.append((model_p, market_p, 1.0 if r["final_home"] > r["final_away"] else 0.0))
    n = len(data)
    out = {"n": n, "enough": n >= MIN_MARKET_MATCHES}
    if n < 10:
        return out
    model_err = [(m - o) ** 2 for m, _, o in data]
    market_err = [(k - o) ** 2 for _, k, o in data]
    out.update({
        "model_brier": sum(model_err) / n,
        "market_brier": sum(market_err) / n,
        "model_accuracy": sum((m >= 0.5) == (o == 1.0) for m, _, o in data) / n,
        "market_accuracy": sum((k >= 0.5) == (o == 1.0) for _, k, o in data) / n,
        "ci": _mae_diff_ci(model_err, market_err),
    })
    return out


def render(m, base=None, scores=None, by_comp=None, market=None):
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
    if base and base.get("sigma"):
        lines += [
            "",
            "### Comparaison avec une règle simple (score à la mi-temps seul)",
            f"- L'équipe qui mène à la mi-temps gagne dans {pct(base['leader_accuracy'])} des cas "
            f"({base['leader_n']} matchs sans égalité à la pause)",
            f"- Brier du modèle : {base['model_brier']:.3f} ; Brier de la règle simple : {base['baseline_brier']:.3f} "
            f"(σ ajusté = {base['sigma']:.1f} points)",
            f"- Gain du modèle sur la règle : {pct(base['skill'])} "
            f"(différence de Brier, intervalle à 95 % : {base['diff_low']:+.3f} à {base['diff_high']:+.3f})",
            "- Lecture : si l'intervalle contient 0, on ne peut pas affirmer que le modèle fait mieux "
            "que la règle du score à la mi-temps.",
        ]
    if scores and scores.get("total_model") is not None:
        verdict = lambda lo, hi: (
            "le modèle fait mieux" if hi < 0 else
            "la référence fait mieux" if lo > 0 else
            "pas de différence démontrable"
        )
        lines += [
            "",
            "### Total de points et écart de score contre des références simples",
            f"- Total, erreur moyenne : modèle {scores['total_model']:.1f} ; « 2 × total mi-temps » "
            f"{scores['total_double']:.1f} ; régression sur la mi-temps {scores['total_ols']:.1f}",
            f"  Différence modèle - régression : IC 95 % {scores['total_ci'][0]:+.1f} à {scores['total_ci'][1]:+.1f} "
            f"→ {verdict(*scores['total_ci'])}",
            f"- Écart de score, erreur moyenne : modèle {scores['margin_model']:.1f} ; « écart final = écart mi-temps » "
            f"{scores['margin_same']:.1f} ; régression sur la mi-temps {scores['margin_ols']:.1f}",
            f"  Différence modèle - régression : IC 95 % {scores['margin_ci'][0]:+.1f} à {scores['margin_ci'][1]:+.1f} "
            f"→ {verdict(*scores['margin_ci'])}",
        ]
    if by_comp:
        lines += [
            "",
            "### Par compétition (M = modèle, R = régression de référence ; erreurs en points)",
        ]
        for c in by_comp:
            lines.append(
                f"- {c['competition']} ({c['n']} matchs) : Brier M {c['brier_model']:.3f} / R {c['brier_base']:.3f} ; "
                f"total M {c['total_model']:.1f} / R {c['total_base']:.1f} (biais {c['total_bias']:+.1f}) ; "
                f"écart M {c['margin_model']:.1f} / R {c['margin_base']:.1f}"
            )
        lines.append("- Attention : chaque groupe compte peu de matchs ; seuls les écarts nets sont à prendre au sérieux.")
    if market is not None:
        lines += ["", "### Contre le marché (cotes des bookmakers, marge retirée)"]
        if market.get("model_brier") is None:
            lines.append(f"- {market['n']} match(s) avec cotes enregistrées : trop peu pour comparer (minimum 10, idéalement 30+).")
        else:
            lo, hi = market["ci"]
            verdict = ("le modèle fait mieux que le marché" if hi < 0 else
                       "le marché fait mieux que le modèle" if lo > 0 else "pas de différence démontrable")
            lines += [
                f"- {market['n']} matchs avec cotes" + ("" if market["enough"] else " (PROVISOIRE : moins de 30)"),
                f"- Brier modèle : {market['model_brier']:.3f} ; Brier marché : {market['market_brier']:.3f}",
                f"- Vainqueur correct : modèle {market['model_accuracy'] * 100:.1f} % ; marché {market['market_accuracy'] * 100:.1f} %",
                f"- Différence de Brier modèle - marché, IC 95 % : {lo:+.3f} à {hi:+.3f} → {verdict}",
                "- Un marché qui fait mieux est la situation normale : battre les cotes est le test réellement difficile.",
            ]
    if m["skipped"]:
        lines += ["", f"{m['skipped']} match(s) écarté(s) (champs manquants ou score nul)."]
    return "\n".join(lines)


def load_rows(database_url):
    import psycopg

    with psycopg.connect(database_url, connect_timeout=10) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT DISTINCT ON (p.fixture_id)
                p.prediction_json, r.final_home, r.final_away, p.halftime_home, p.halftime_away, p.competition, p.stats_json
            FROM public.bpi_predictions p
            JOIN public.bpi_match_results r ON r.fixture_id = p.fixture_id
            WHERE r.verification_status = 'verified'
            ORDER BY p.fixture_id, p.created_at_utc ASC
        """)
        rows = []
        for pred, fh, fa, hth, hta, comp, stats in cur.fetchall():
            if isinstance(pred, str):
                pred = json.loads(pred)
            if isinstance(stats, str):
                stats = json.loads(stats)
            rows.append({"pred": pred, "final_home": int(fh), "final_away": int(fa),
                         "ht_home": hth, "ht_away": hta, "competition": comp,
                         "market": (stats or {}).get("market_odds")})
    return rows


def main():
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise SystemExit("Secret DATABASE_URL requis.")
    rows = load_rows(database_url)
    text = render(compute_metrics(rows), compute_halftime_baseline(rows), compute_score_baselines(rows),
                  compute_by_competition(rows), compute_market_comparison(rows))
    print(text)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


if __name__ == "__main__":
    main()
