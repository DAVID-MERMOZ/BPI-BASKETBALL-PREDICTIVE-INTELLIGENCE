"""Moteur Monte Carlo exploratoire BPI.

Ce moteur n'est pas entraîné sur un historique réel et ses sorties ne sont pas calibrées.
Il sert à tester le pipeline et doit être remplacé/étalonné après constitution des données.
"""
import numpy as np


def estimate_possessions(stats):
    """Approximation standard des possessions d'une équipe sur une période."""
    return max(1.0, stats["fga"] - stats["orb"] + stats["tov"] + 0.44 * stats["fta"])


def simulate_second_half(home_ht, away_ht, h, a, n=10000, seed=None, team_context=None,
                         observed_weight=0.55, neutral_ppp=1.05, pace_scale=1.0):
    """Les trois derniers paramètres ne servent qu'au banc d'essai (scripts/replay_variants.py).

    Leurs valeurs par défaut reproduisent exactement le comportement de production.
    """
    if n < 1000:
        raise ValueError("Utiliser au moins 1 000 simulations.")
    hp = estimate_possessions(h)
    ap = estimate_possessions(a)
    # Le rythme partagé évite de supposer deux volumes de possessions indépendants.
    pace_mean = float(np.clip((hp + ap) / 2, 25, 65)) * pace_scale
    rng = np.random.default_rng(seed)

    # Régression prudente vers une efficacité neutre. Hypothèse provisoire,
    # non estimée sur une base historique.
    neutral_weight = round(1.0 - observed_weight, 10)  # évite 1-0,55 = 0,44999…
    h_observed = home_ht / hp
    a_observed = away_ht / ap
    h_ppp = float(np.clip(observed_weight * h_observed + neutral_weight * neutral_ppp, 0.65, 1.65))
    a_ppp = float(np.clip(observed_weight * a_observed + neutral_weight * neutral_ppp, 0.65, 1.65))

    # Une fluctuation commune du rythme conserve une corrélation entre équipes.
    pace = rng.normal(pace_mean, 3.5, n).clip(20, 72)
    h_eff = rng.normal(h_ppp, 0.16, n).clip(0.60, 1.75)
    a_eff = rng.normal(a_ppp, 0.16, n).clip(0.60, 1.75)
    h_second = rng.poisson(pace * h_eff)
    a_second = rng.poisson(pace * a_eff)

    home_final = home_ht + h_second
    away_final = away_ht + a_second
    totals = home_final + away_final
    margins = home_final - away_final

    # Prolongations : un match nul à la fin du temps réglementaire n'existe pas
    # réellement en basketball. Tirage effectué APRÈS les précédents pour ne pas
    # modifier les résultats existants à graine égale.
    # Hypothèse provisoire : prolongation de 5 min ≈ 22 % d'une mi-temps.
    ot_factor = 0.22
    tied = margins == 0
    n_tied = int(tied.sum())
    home_win_ot = float(np.mean(margins > 0) * 100)
    away_win_ot = float(np.mean(margins < 0) * 100)
    if n_tied:
        ot_pace = pace[tied] * ot_factor
        h_ot = rng.poisson(ot_pace * h_eff[tied])
        a_ot = rng.poisson(ot_pace * a_eff[tied])
        ot_margin = h_ot - a_ot
        # Égalité persistante après la prolongation (rare) : partage 50/50.
        home_wins = (ot_margin > 0).sum() + 0.5 * (ot_margin == 0).sum()
        away_wins = (ot_margin < 0).sum() + 0.5 * (ot_margin == 0).sum()
        home_win_ot += float(home_wins / n * 100)
        away_win_ot += float(away_wins / n * 100)
    # Contexte traçable, sans effet sur les probabilités avant backtest.
    context_diagnostics = None
    if team_context:
        try:
            from bpi_team_context import summarize_team_context
            summary = summarize_team_context(team_context)
            context_diagnostics = {}
            for side in ("home", "away"):
                item = summary.get(side) or {}
                standing = item.get("standing") or {}
                context_diagnostics[side] = {
                    "recent_form": item.get("metrics") or {},
                    "standing_position": standing.get("position"),
                    "standing_played": standing.get("played"),
                    "standing_wins": standing.get("wins"),
                    "standing_losses": standing.get("losses"),
                }
        except Exception:
            context_diagnostics = {"status": "unavailable"}

    return {
        "context_diagnostics": context_diagnostics,
        "context_used_for_probability_adjustment": False,
        "home_win": float(np.mean(margins > 0) * 100),
        "away_win": float(np.mean(margins < 0) * 100),
        "tie": float(np.mean(margins == 0) * 100),
        "home_win_with_ot": home_win_ot,
        "away_win_with_ot": away_win_ot,
        "ot_assumption": "prolongation 5 min ≈ 22% d'une mi-temps, non calibrée",
        "home_mean": float(np.mean(home_final)),
        "away_mean": float(np.mean(away_final)),
        "total_mean": float(np.mean(totals)),
        "total_median": float(np.median(totals)),
        "total_p10": float(np.percentile(totals, 10)),
        "total_p90": float(np.percentile(totals, 90)),
        "margin_p10": float(np.percentile(margins, 10)),
        "margin_p90": float(np.percentile(margins, 90)),
        "home_possessions_ht": float(hp),
        "away_possessions_ht": float(ap),
        "pace_mean": pace_mean,
        "home_ppp_assumed": h_ppp,
        "away_ppp_assumed": a_ppp,
    }
