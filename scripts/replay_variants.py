"""Banc d'essai : rejoue le moteur sur les statistiques de mi-temps déjà enregistrées.

Lecture seule. Ne modifie ni la base ni le moteur de production.

Principe
- Chaque variante change trois réglages du moteur : le poids donné à l'efficacité
  observée en première mi-temps, l'efficacité « neutre » vers laquelle on revient,
  et un facteur de rythme pour la seconde mi-temps.
- Pour éviter de choisir le réglage qui s'ajuste au hasard de 100 matchs, on utilise
  une validation walk-forward : le réglage est choisi sur les matchs passés,
  puis mesuré sur le bloc chronologique suivant. Seules ces mesures « hors
  échantillon » comptent.
- Comparaison avec le moteur actuel et avec une régression sur le score à la mi-temps
  (elle aussi ajustée uniquement sur la partie d'apprentissage).
"""
import itertools
import json
import math
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import simulate_second_half
from scripts.evaluate_model import _mae_diff_ci, _normal_cdf, _ols, home_win_probability

CURRENT = (0.55, 1.05, 1.0)  # réglages actuels de production
WEIGHTS = (0.0, 0.15, 0.25, 0.35, 0.55, 0.75)
NEUTRALS = (1.05, 1.10, 1.15)
PACE_SCALES = (1.0, 1.06, 1.12)
N_SIMS = 3000
FOLDS = 5
REPEATS = 3


def all_variants():
    grid = list(itertools.product(WEIGHTS, NEUTRALS, PACE_SCALES))
    if CURRENT not in grid:
        grid.insert(0, CURRENT)
    return grid


def precompute(matches, variants, n_sims=N_SIMS):
    """Pour chaque match et chaque variante : (probabilité domicile, total moyen, écart moyen).

    La même graine est utilisée pour toutes les variantes d'un match, ce qui réduit
    le bruit de simulation dans les comparaisons.
    """
    table = {}
    for i, m in enumerate(matches):
        for v in variants:
            res = simulate_second_half(
                m["ht_home"], m["ht_away"], m["stats"]["home"], m["stats"]["away"],
                n=n_sims, seed=1000 + i,
                observed_weight=v[0], neutral_ppp=v[1], pace_scale=v[2],
            )
            table[(i, v)] = (
                home_win_probability(res), res["total_mean"], res["home_mean"] - res["away_mean"],
            )
    return table


def _errors(matches, table, v, idx):
    """Erreurs (Brier, |total|, |écart|) de la variante v sur les matchs idx."""
    out = []
    for i in idx:
        p, tot, mar = table[(i, v)]
        m = matches[i]
        out.append((
            (p - (1.0 if m["final_home"] > m["final_away"] else 0.0)) ** 2,
            abs(tot - (m["final_home"] + m["final_away"])),
            abs(mar - (m["final_home"] - m["final_away"])),
        ))
    return out


def _select(matches, table, variants, train):
    """Variante minimisant la moyenne des trois rapports d'erreur par rapport au moteur actuel."""
    base = [sum(e[k] for e in _errors(matches, table, CURRENT, train)) / len(train) for k in range(3)]
    best, best_score = CURRENT, 1.0
    for v in variants:
        err = _errors(matches, table, v, train)
        score = sum((sum(e[k] for e in err) / len(train)) / max(base[k], 1e-9) for k in range(3)) / 3
        if score < best_score - 1e-12:
            best, best_score = v, score
    return best


def cross_validate(matches, table, variants, folds=FOLDS, repeats=1, seed=7):
    """Validation walk-forward : apprentissage passé, test futur, sans mélange aléatoire."""
    n = len(matches)
    per_match = {i: {"sel": [], "cur": [], "ols": []} for i in range(n)}
    chosen = []
    first_test = max(10, int(n * 0.40))
    remaining = n - first_test
    if remaining < 1:
        return {name: [[] for _ in range(3)] for name in ("sel", "cur", "ols")}, chosen
    actual_folds = min(folds, remaining)
    boundaries = [first_test + (remaining * f) // actual_folds for f in range(actual_folds + 1)]
    for f in range(actual_folds):
        train = list(range(boundaries[f]))
        test = list(range(boundaries[f], boundaries[f + 1]))
        if not train or not test:
            continue
        v = _select(matches, table, variants, train)
        chosen.append(v)
        h_tot = [matches[i]["ht_home"] + matches[i]["ht_away"] for i in train]
        f_tot = [matches[i]["final_home"] + matches[i]["final_away"] for i in train]
        h_mar = [matches[i]["ht_home"] - matches[i]["ht_away"] for i in train]
        f_mar = [matches[i]["final_home"] - matches[i]["final_away"] for i in train]
        a_t, b_t = _ols(h_tot, f_tot)
        a_m, b_m = _ols(h_mar, f_mar)
        sigma = min((x / 2 for x in range(10, 61)), key=lambda sg: sum(
            (_normal_cdf(hm / sg) - (fm > 0)) ** 2 for hm, fm in zip(h_mar, f_mar)))
        sel = _errors(matches, table, v, test)
        cur = _errors(matches, table, CURRENT, test)
        for i, es, ec in zip(test, sel, cur):
            m = matches[i]
            ht_t = m["ht_home"] + m["ht_away"]
            ht_m = m["ht_home"] - m["ht_away"]
            win = 1.0 if m["final_home"] > m["final_away"] else 0.0
            per_match[i]["sel"].append(es)
            per_match[i]["cur"].append(ec)
            per_match[i]["ols"].append((
                (_normal_cdf(ht_m / sigma) - win) ** 2,
                abs(a_t + b_t * ht_t - (m["final_home"] + m["final_away"])),
                abs(a_m + b_m * ht_m - (m["final_home"] - m["final_away"])),
            ))
    tested = [i for i in range(n) if per_match[i]["sel"]]
    avg = lambda lst, k: sum(e[k] for e in lst) / len(lst)
    series = {name: [[avg(per_match[i][name], k) for i in tested] for k in range(3)]
              for name in ("sel", "cur", "ols")}
    return series, chosen


def summarize(matches, variants, n_sims=N_SIMS):
    n = len(matches)
    if n < 11:
        return {"n": n, "insufficient_oos": True, "n_variants": len(variants)}
    table = precompute(matches, variants, n_sims)
    series, chosen = cross_validate(matches, table, variants)
    mean = lambda v: sum(v) / len(v)
    labels = ("Brier (vainqueur)", "Erreur total (pts)", "Erreur écart (pts)")
    metrics = []
    for k, label in enumerate(labels):
        metrics.append({
            "label": label,
            "selected": mean(series["sel"][k]),
            "current": mean(series["cur"][k]),
            "regression": mean(series["ols"][k]),
            "ci_vs_current": _mae_diff_ci(series["sel"][k], series["cur"][k]),
            "ci_vs_regression": _mae_diff_ci(series["sel"][k], series["ols"][k]),
        })
    counts = {}
    for v in chosen:
        counts[v] = counts.get(v, 0) + 1
    all_idx = list(range(n))
    in_sample = sorted(
        ((sum(e[0] for e in _errors(matches, table, v, all_idx)) / n,
          sum(e[1] for e in _errors(matches, table, v, all_idx)) / n,
          sum(e[2] for e in _errors(matches, table, v, all_idx)) / n, v) for v in variants),
        key=lambda t: (t[1] / 10 + t[2] / 10 + t[0] * 5),
    )[:5]
    return {
        "n": n, "metrics": metrics, "chosen": sorted(counts.items(), key=lambda kv: -kv[1]),
        "total_choices": len(chosen), "in_sample_top": in_sample,
        "n_variants": len(variants),
    }


def render(res):
    if not res.get("n"):
        return "Aucun match exploitable pour le banc d'essai."
    if res.get("insufficient_oos"):
        return f"Seulement {res['n']} matchs exploitables : minimum 11 requis pour produire un bloc hors échantillon. Aucune comparaison n'est calculée."
    verdict = lambda lo, hi: "meilleur" if hi < 0 else "moins bon" if lo > 0 else "pas de différence démontrable"
    lines = [
        f"## Banc d'essai du moteur sur {res['n']} matchs ({res['n_variants']} variantes, validation croisée)",
        "",
        "Mesures hors échantillon : le réglage est choisi sur une partie des matchs et jugé sur les autres.",
        "",
        "### Réglage choisi par la validation croisée contre le moteur actuel et la régression",
    ]
    for m in res["metrics"]:
        lines += [
            f"- {m['label']} : choisi {m['selected']:.3f} ; actuel {m['current']:.3f} ; régression {m['regression']:.3f}",
            f"  vs actuel : IC 95 % {m['ci_vs_current'][0]:+.3f} à {m['ci_vs_current'][1]:+.3f} → {verdict(*m['ci_vs_current'])}",
            f"  vs régression : IC 95 % {m['ci_vs_regression'][0]:+.3f} à {m['ci_vs_regression'][1]:+.3f} → {verdict(*m['ci_vs_regression'])}",
        ]
    lines += ["", "### Stabilité : réglages (poids observé, efficacité neutre, facteur de rythme) retenus"]
    for v, c in res["chosen"][:5]:
        tag = " ← réglage actuel" if v == CURRENT else ""
        lines.append(f"- {v} : retenu {c} fois sur {res['total_choices']}{tag}")
    lines += ["", "### Meilleures variantes sur l'ensemble des matchs (optimiste, à ne pas utiliser seule)"]
    for b, t, mg, v in res["in_sample_top"]:
        lines.append(f"- {v} : Brier {b:.3f} ; total {t:.1f} ; écart {mg:.1f}")
    lines += [
        "",
        "Règle de décision : ne changer le moteur que si le réglage choisi est « meilleur » que le moteur "
        "actuel sur le total ou l'écart ET que le même réglage revient dans la majorité des tirages.",
    ]
    return "\n".join(lines)


def _validated_replay_stats(stats):
    """Return a copy with finite, nonnegative integer inputs, or None if incomplete.

    Missing optional statistics are not replaced with zero: those fixtures are
    excluded from replay so the research benchmark follows production validation.
    """
    if not isinstance(stats, dict):
        return None
    clean = {}
    for side in ("home", "away"):
        values = stats.get(side)
        if not isinstance(values, dict):
            return None
        clean[side] = {}
        for key in ("fga", "orb", "tov", "fta"):
            value = values.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None
            if not math.isfinite(value) or value < 0 or int(value) != value:
                return None
            clean[side][key] = float(value)
    return clean


def load_matches(database_url):
    import psycopg

    with psycopg.connect(database_url, connect_timeout=10) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT DISTINCT ON (p.fixture_id)
                p.stats_json, p.halftime_home, p.halftime_away, r.final_home, r.final_away,
                p.created_at_utc
            FROM public.bpi_predictions p
            JOIN public.bpi_match_results r ON r.fixture_id = p.fixture_id
            WHERE r.verification_status = 'verified'
            ORDER BY p.fixture_id, p.created_at_utc ASC
        """)
        matches = []
        for stats, hh, ha, fh, fa, created_at in cur.fetchall():
            if isinstance(stats, str):
                stats = json.loads(stats)
            stats = _validated_replay_stats(stats)
            if stats is None or fh == fa:
                continue
            matches.append({"stats": stats, "ht_home": int(hh), "ht_away": int(ha),
                            "final_home": int(fh), "final_away": int(fa), "created_at": created_at})
    matches.sort(key=lambda m: m["created_at"])
    return matches


def main():
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise SystemExit("Secret DATABASE_URL requis.")
    text = render(summarize(load_matches(database_url), all_variants()))
    print(text)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


if __name__ == "__main__":
    main()
