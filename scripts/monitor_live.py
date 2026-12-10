"""Surveillance des matchs de basket à la mi-temps et alertes Telegram BPI.

Le moteur appelé est un prototype exploratoire non entraîné/non calibré.
Aucune recommandation de mise n'est produite.
"""
import json
import logging
import os
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone

# Permet l’import des modules situés à la racine quand le script est lancé par chemin.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import requests
import psycopg

from bpi_live_data import (
    LiveDataError,
    current_score,
    extract_first_half_inputs,
    get_live_matches,
    get_match_statistics_diagnostic,
    is_halftime,
)
from bpi_odds import OddsError, analyze_live_odds, get_fixture_odds
from bpi_validation import validate_halftime_data
from engine import simulate_second_half
from bpi_postgres import save_live_prediction

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
STATE_PATH = Path("data/telegram_notified.json")
QUOTA_STATE_PATH = Path("data/api_quota_state.json")


def _compact_two_way(markets, limit=12):
    """Copie compacte des marchés à deux issues, pour retrouver la structure réelle des cotes."""
    out = []
    for market in markets or []:
        if not isinstance(market, dict):
            continue
        choices = market.get("choices") or market.get("outcomes") or market.get("selections") or []
        if not isinstance(choices, list) or len(choices) != 2:
            continue
        out.append({
            "key": market.get("key") or market.get("kind") or market.get("name"),
            "period": market.get("period"), "line": market.get("line"),
            "live": market.get("live"), "suspended": market.get("suspended"),
            "choices": [
                {"name": c.get("name") or c.get("label") or c.get("key"),
                 "decimal": c.get("decimal", c.get("odds", c.get("price")))}
                for c in choices if isinstance(c, dict)
            ],
        })
        if len(out) >= limit:
            break
    return out


def _capture_odds(fixture_id, api_key):
    """Photographie des cotes au moment de la prédiction, pour comparer plus tard le modèle au marché.

    Ne bloque jamais la prédiction : toute erreur est enregistrée comme statut, sans exception.
    Aucun ajustement des probabilités du modèle n'en découle.
    """
    captured_at = datetime.now(timezone.utc).isoformat()
    try:
        markets = get_fixture_odds(fixture_id, api_key)
    except OddsError as exc:
        return {"status": "ODDS_UNAVAILABLE", "reason": str(exc), "captured_at": captured_at}
    except Exception as exc:  # pragma: no cover - filet de sécurité
        return {"status": "ODDS_UNAVAILABLE", "reason": type(exc).__name__, "captured_at": captured_at}
    snapshot = analyze_live_odds(markets, None, now=captured_at)
    return {
        "status": snapshot["status"],
        "captured_at": captured_at,
        "raw_market_count": len(markets),
        "usable_markets": snapshot["markets"],
        "raw_two_way_markets": _compact_two_way(markets),
    }


def _name(obj):
    if isinstance(obj, dict):
        return obj.get("name") or obj.get("shortName") or obj.get("displayName") or "Équipe inconnue"
    return str(obj or "Équipe inconnue")


def _fixture_id(match):
    return match.get("id") or match.get("fixtureId") or match.get("fixture_id")


def _competition(match):
    for key in ("competition", "tournament", "league"):
        value = match.get(key)
        if value:
            return _name(value)
    return "Compétition non précisée"


def _load_state():
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, OSError):
        logging.warning("État de déduplication illisible; démarrage avec un état vide.")
        return {}


def _save_state(state):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _utc_now():
    return datetime.now(timezone.utc)


def _load_quota_state():
    try:
        data = json.loads(QUOTA_STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"consecutive_429": 0}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {"consecutive_429": 0}


def _save_quota_state(state):
    QUOTA_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    QUOTA_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _quota_cooldown_active(state):
    retry_at = state.get("retry_after_utc")
    if not retry_at:
        return False
    try:
        return _utc_now() < datetime.fromisoformat(retry_at)
    except ValueError:
        return False


def _record_quota_limit(state):
    count = min(int(state.get("consecutive_429", 0)) + 1, 5)
    delays = [30, 60, 120, 240, 360]
    retry_at = _utc_now() + timedelta(minutes=delays[count - 1])
    state.update({
        "consecutive_429": count,
        "retry_after_utc": retry_at.isoformat(),
        "last_error": "HTTP_429",
        "updated_at_utc": _utc_now().isoformat(),
    })
    _save_quota_state(state)
    logging.warning("Quota API : pause persistante de %d minutes.", delays[count - 1])


def _clear_quota_limit(state):
    if state.get("consecutive_429") or state.get("retry_after_utc"):
        _save_quota_state({
            "consecutive_429": 0,
            "retry_after_utc": None,
            "last_error": None,
            "updated_at_utc": _utc_now().isoformat(),
        })
        logging.info("Flux API rétabli : compteur de quota réinitialisé.")


def _telegram_send(token, chat_id, message):
    response = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": message, "disable_web_page_preview": True},
        timeout=20,
    )
    try:
        payload = response.json()
    except ValueError:
        if response.status_code >= 400:
            raise RuntimeError(f"Telegram a refusé l'envoi (HTTP {response.status_code}, réponse non JSON).")
        raise RuntimeError("Telegram a renvoyé une réponse illisible.")

    if response.status_code >= 400 or not payload.get("ok"):
        # Expose uniquement le diagnostic Telegram, jamais l'URL/token du bot.
        description = str(payload.get("description") or "raison non précisée")
        error_code = payload.get("error_code") or response.status_code
        raise RuntimeError(f"Telegram a refusé l'envoi (code {error_code}) : {description}")


def _prediction_message(match, home, away, score_h, score_a, stats_h, stats_a, result, warnings):
    total = result["total_mean"]
    margin = result["home_mean"] - result["away_mean"]
    favorite = home if margin > 0 else away if margin < 0 else "Équilibre"
    quality = "Données complètes" if not warnings else "Données avec réserves : " + " ".join(warnings)
    ot_line = ""
    if result.get("home_win_with_ot") is not None:
        ot_line = (
            f"Avec prolongations simulées : {result['home_win_with_ot']:.1f}% – "
            f"{result['away_win_with_ot']:.1f}%\n"
        )
    return (
        "🏀 BPI — ALERTE MI-TEMPS\n"
        f"{home} {score_h}–{score_a} {away}\n"
        f"Compétition : {_competition(match)}\n\n"
        "SIMULATION EXPLORATOIRE — NON CALIBRÉE\n"
        f"Équipe projetée en tête : {favorite}\n"
        f"Probabilité simulée victoire domicile : {result['home_win']:.1f}%\n"
        f"Probabilité simulée victoire extérieur : {result['away_win']:.1f}%\n"
        f"{ot_line}"
        f"Score final moyen simulé : {result['home_mean']:.1f}–{result['away_mean']:.1f}\n"
        f"Total moyen simulé : {total:.1f}\n"
        f"Intervalle central 80% du total : {result['total_p10']:.0f}–{result['total_p90']:.0f}\n\n"
        f"Contrôle des données : {quality}\n"
        "⚠️ Prototype non entraîné et non calibré : ces pourcentages ne sont pas des probabilités fiables. "
        "Aucune recommandation de pari ni de mise. Vérification humaine requise."
    )


def main():
    api_key = os.getenv("DATASPORTSAPI_API_KEY", "").strip()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    database_url = os.getenv("DATABASE_URL", "").strip()
    missing = [key for key, value in (
        ("DATASPORTSAPI_API_KEY", api_key),
        ("TELEGRAM_BOT_TOKEN", token),
        ("TELEGRAM_CHAT_ID", chat_id),
    ) if not value]
    if missing:
        raise SystemExit("Secrets GitHub manquants : " + ", ".join(missing))
    if not database_url:
        logging.warning(
            "DATABASE_URL absent : les alertes Telegram restent actives, "
            "mais aucune prédiction ne pourra être persistée dans Supabase."
        )

    state = _load_state()
    quota_state = _load_quota_state()
    if _quota_cooldown_active(quota_state):
        logging.info("SCAN ignoré : pause quota active jusqu'à %s UTC.", quota_state.get("retry_after_utc"))
        return
    try:
        matches = get_live_matches(api_key)
        _clear_quota_limit(quota_state)
    except LiveDataError as exc:
        message = str(exc).casefold()
        if "429" in message or "quota" in message or "limite de requêtes" in message:
            _record_quota_limit(quota_state)
        logging.warning("SCAN DIFFÉRÉ : flux LIVE indisponible (%s). Aucun match traité; état conservé.", exc)
        return
    logging.info("%d match(s) LIVE reçus du fournisseur.", len(matches))
    sent = 0
    halftime_count = 0
    skipped_status = 0
    skipped_saved = 0
    processed = 0
    # Test du 2026-12-10 : HTTP 403, cotes non incluses au forfait. Désactivé pour ne pas
    # gaspiller le quota ; réactiver avec la variable d'environnement BPI_CAPTURE_ODDS=true.
    odds_enabled = os.getenv("BPI_CAPTURE_ODDS", "").strip().casefold() == "true"

    for match in matches:
        if not isinstance(match, dict):
            logging.warning("Entrée LIVE ignorée : format %s au lieu d'un objet.", type(match).__name__)
            continue
        status = match.get("status") or {}
        status_label = " / ".join(
            str(status.get(k) or "") for k in ("description", "shortName", "type")
        ).strip(" /") or "statut non renseigné"
        fixture_id = _fixture_id(match)
        home = _name(match.get("home"))
        away = _name(match.get("away"))
        if not is_halftime(match):
            skipped_status += 1
            logging.info(
                "SKIP statut: fixture=%s | %s - %s | fournisseur_status=%s",
                fixture_id or "sans_id", home, away, status_label,
            )
            continue
        halftime_count += 1
        logging.info(
            "MI-TEMPS détectée: fixture=%s | %s - %s | fournisseur_status=%s",
            fixture_id or "sans_id", home, away, status_label,
        )
        if fixture_id is None:
            logging.warning("Match à la pause ignoré : identifiant fournisseur absent (%s - %s).", home, away)
            continue
        key = str(fixture_id)
        if key in state and state[key].get("database_saved"):
            skipped_saved += 1
            logging.info("SKIP déjà persisté: fixture=%s; aucune nouvelle alerte ni modification.", key)
            continue

        try:
            processed += 1
            score_h, score_a = current_score(match)
            diagnostic = get_match_statistics_diagnostic(fixture_id, api_key)
            logging.info(
                "STATISTIQUES reçues: fixture=%s | périodes=%s",
                key, ", ".join(diagnostic["diagnostic"].get("period_names", [])) or "aucune",
            )
            stats = extract_first_half_inputs(diagnostic["periods"], allow_all_period=True)
            errors, warnings = validate_halftime_data(
                score_h, score_a, stats["home"], stats["away"]
            )
            if errors:
                logging.warning("Match %s ignoré : validation bloquante : %s", key, " | ".join(errors))
                continue
            result = simulate_second_half(score_h, score_a, stats["home"], stats["away"])
            odds_snapshot = None
            if odds_enabled:
                odds_snapshot = _capture_odds(fixture_id, api_key)
                reason = str(odds_snapshot.get("reason") or "")
                if odds_snapshot["status"] == "ODDS_UNAVAILABLE" and ("403" in reason or "429" in reason):
                    odds_enabled = False  # inutile de réessayer pendant ce cycle
                    logging.warning("Cotes désactivées pour ce cycle : %s", reason)
            # La prédiction est écrite dans Supabase avant toute tentative Telegram.
            # Une panne temporaire de Supabase ne doit plus bloquer Telegram.
            # Si l'alerte a déjà été envoyée, le prochain cycle retente uniquement
            # la persistance, sans renvoyer le même message.
            database_saved = False
            try:
                if not database_url:
                    raise RuntimeError("DATABASE_URL absent")
                inserted = save_live_prediction(
                    fixture_id=fixture_id,
                    competition=_competition(match),
                    home_team=home,
                    away_team=away,
                    halftime_home=score_h,
                    halftime_away=score_a,
                    stats={"home": stats["home"], "away": stats["away"], "validation_warnings": warnings,
                           "market_odds": odds_snapshot},
                    prediction=result,
                    workflow_run=os.getenv("GITHUB_RUN_ID"),
                    database_url=database_url,
                )
                database_saved = True
                if inserted:
                    logging.info("Prédiction %s enregistrée dans Supabase.", key)
                else:
                    logging.info("Prédiction %s déjà enregistrée; aucune modification de l’originale.", key)
            except (psycopg.Error, RuntimeError) as exc:
                logging.error(
                    "Supabase indisponible pour le match %s (%s). "
                    "L'alerte Telegram reste autorisée; la persistance sera retentée au prochain cycle.",
                    key, type(exc).__name__,
                )

            # Si Telegram avait déjà reçu cette alerte, ne pas la dupliquer.
            if key in state:
                state[key]["database_saved"] = database_saved or state[key].get("database_saved", False)
                _save_state(state)
                continue

            message = _prediction_message(
                match, home, away, score_h, score_a,
                stats["home"], stats["away"], result, warnings
            )
            _telegram_send(token, chat_id, message)
            state[key] = {
                "status": "telegram_sent",
                "home": home,
                "away": away,
                "halftime_score": [score_h, score_a],
                # Ne marquer comme persistée que si Supabase a confirmé
                # l'insertion ou l'existence de la prédiction.
                # Si database_saved est False, le prochain cycle retentera
                # la sauvegarde sans renvoyer l'alerte Telegram.
                "database_saved": database_saved,
            }
            _save_state(state)
            sent += 1
            if database_saved:
                logging.info("Alerte envoyée et prédiction persistée pour le match %s.", key)
            else:
                logging.warning(
                    "Alerte envoyée pour le match %s, mais prédiction NON persistée dans Supabase; "
                    "une nouvelle tentative aura lieu au prochain cycle.",
                    key,
                )
        except (LiveDataError, requests.RequestException, ValueError, TypeError, RuntimeError) as exc:
            logging.warning("Match %s non traité : %s", key, exc)

    _save_state(state)
    logging.info(
        "BILAN SCAN: LIVE=%d | mi-temps=%d | hors-mi-temps=%d | déjà-persistés=%d | traités=%d | alertes=%d",
        len(matches), halftime_count, skipped_status, skipped_saved, processed, sent,
    )


if __name__ == "__main__":
    main()
