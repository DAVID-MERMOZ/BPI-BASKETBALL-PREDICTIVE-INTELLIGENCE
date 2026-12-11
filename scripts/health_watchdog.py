#!/usr/bin/env python3
"""Watchdog for BPI scheduled collection workflows.

Alerts Telegram only when a workflow is failing/stale or when it recovers.
No prediction data is changed by this script.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = "https://api.github.com"
REPO = os.environ["GITHUB_REPOSITORY"]
TOKEN = os.environ["GITHUB_TOKEN"]
BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
STATE_PATH = "data/watchdog_state.json"

WORKFLOWS = {
    "live_monitor": {
        "file": "bpi_live_monitor.yml",
        "label": "Scanner des matchs à la mi-temps",
        "stale_minutes": 35,
    },
    "results_collector": {
        "file": "bpi_results_collector.yml",
        "label": "Collecteur des résultats finaux",
        "stale_minutes": 45,
    },
}


def request_json(url: str):
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {TOKEN}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def telegram(message: str):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = urllib.parse.urlencode(
        {"chat_id": CHAT_ID, "text": message, "disable_web_page_preview": "true"}
    ).encode()
    req = urllib.request.Request(url, data=payload, method="POST")
    with urllib.request.urlopen(req, timeout=20) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError("Telegram API did not confirm message delivery")


def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def load_quota_state():
    """Read the persisted provider cooldown without triggering any API call."""
    url = f"{API}/repos/{REPO}/contents/data/api_quota_state.json?ref=main"
    try:
        payload = request_json(url)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {}
        raise
    encoded = payload.get("content", "")
    if not encoded:
        return {}
    return json.loads(base64.b64decode(encoded).decode("utf-8"))


def quota_cooldown_issue(quota_state, now):
    """Return a watchdog issue while the live scanner is intentionally paused."""
    retry_at = quota_state.get("retry_after_utc")
    if not retry_at:
        return None
    try:
        retry = datetime.fromisoformat(retry_at.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return "État de quota illisible"
    if retry.tzinfo is None:
        retry = retry.replace(tzinfo=timezone.utc)
    if now < retry:
        count = quota_state.get("consecutive_429", "inconnu")
        return f"Scanner suspendu par le quota fournisseur jusqu'au {retry.astimezone(timezone.utc).isoformat()} (429 consécutifs={count})"
    return None


def save_state(state):
    os.makedirs("data", exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")


def main():
    now = datetime.now(timezone.utc)
    state = load_state()
    changes = []

    for key, config in WORKFLOWS.items():
        endpoint = (
            f"{API}/repos/{REPO}/actions/workflows/"
            f"{config['file']}/runs?branch=main&per_page=1"
        )
        try:
            data = request_json(endpoint)
            runs = data.get("workflow_runs", [])
            if not runs:
                issue = "Aucune exécution trouvée"
                detail = "GitHub n'a retourné aucun run pour ce workflow."
                run_url = ""
            else:
                run = runs[0]
                created = datetime.fromisoformat(
                    run["created_at"].replace("Z", "+00:00")
                )
                age = max(0, int((now - created).total_seconds() / 60))
                run_url = run.get("html_url", "")
                if run.get("status") != "completed":
                    issue = "Exécution bloquée ou encore en cours" if age > config["stale_minutes"] else None
                    detail = f"Statut={run.get('status')}, âge={age} min"
                elif run.get("conclusion") != "success":
                    issue = f"Dernière exécution en échec ({run.get('conclusion')})"
                    detail = f"Run #{run.get('id')}, âge={age} min"
                elif age > config["stale_minutes"]:
                    issue = f"Aucune exécution récente (seuil {config['stale_minutes']} min)"
                    detail = f"Dernier run réussi #{run.get('id')}, âge={age} min"
                else:
                    issue = None
                    detail = f"Dernier run réussi #{run.get('id')}, âge={age} min"

            if key == "live_monitor":
                quota_state = load_quota_state()
                quota_issue = quota_cooldown_issue(quota_state, now)
                if quota_issue:
                    issue = quota_issue
                    detail = (
                        f"Le dernier run GitHub peut être vert sans scan réel; "
                        f"cooldown DataSportsAPI actif, retry_after_utc={quota_state.get('retry_after_utc')}"
                    )

            previous = state.get(key, {}).get("issue")
            if issue:
                if issue != previous:
                    msg = f"⚠️ BPI — ALERTE DE SURVEILLANCE\n{config['label']}\n{issue}\n{detail}"
                    if run_url:
                        msg += f"\n{run_url}"
                    telegram(msg)
                    changes.append(f"{key}: ALERTE — notification envoyée — {detail}")
                else:
                    changes.append(f"{key}: ALERTE ACTIVE — déjà notifiée — {issue} — {detail}")
            elif previous:
                telegram(f"✅ BPI — RÉTABLISSEMENT\n{config['label']} fonctionne à nouveau.\n{detail}")
                changes.append(f"{key}: retour à la normale — {detail}")
            else:
                changes.append(f"{key}: OK — {detail}")
            state[key] = {"issue": issue, "checked_at": now.isoformat(), "detail": detail}

        except Exception as exc:
            # Keep the last known issue; a transient watchdog/API failure is visible in Actions logs.
            print(f"ERROR {key}: {type(exc).__name__}: {exc}")
            changes.append(f"{key}: vérification impossible")
            state.setdefault(key, {"issue": "watchdog_check_failed"})

    save_state(state)
    for line in changes:
        print(line)


if __name__ == "__main__":
    main()
