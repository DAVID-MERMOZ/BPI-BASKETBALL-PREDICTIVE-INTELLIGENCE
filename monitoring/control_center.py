#!/usr/bin/env python3
"""Read-only BPI control-center checks. Never sends Telegram messages or changes production state."""
import json, os, sys
from datetime import datetime, timezone
from urllib.parse import quote

import requests

BASE = "https://api.cloudflare.com/client/v4"
GITHUB = "https://api.github.com"
REPO = os.getenv("GITHUB_REPOSITORY", "DAVID-MERMOZ/BPI-BASKETBALL-PREDICTIVE-INTELLIGENCE")
WORKFLOW = "bpi_live_monitor.yml"
TIMEOUT = 15
report = {"checked_at_utc": datetime.now(timezone.utc).isoformat(), "mode": "READ_ONLY", "checks": {}}

def put(name, status, **details):
    report["checks"][name] = {"status": status, **details}

def cloudflare():
    token, account = os.getenv("CLOUDFLARE_API_TOKEN"), os.getenv("CLOUDFLARE_ACCOUNT_ID")
    names = [x.strip() for x in os.getenv("CLOUDFLARE_WORKER_NAMES", "bpi-external-scheduler,bpi-monitor").split(",") if x.strip()]
    if not token or not account:
        put("cloudflare", "NOT_CONFIGURED", required_secrets=["CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"])
        return
    headers = {"Authorization": "Bearer " + token}
    try:
        r = requests.get(f"{BASE}/accounts/{quote(account, safe='')}/workers/scripts", headers=headers, timeout=TIMEOUT)
        r.raise_for_status()
        payload = r.json()
        if not payload.get("success"):
            raise RuntimeError("Cloudflare API returned success=false")
        scripts = {x.get("id"): x for x in payload.get("result", [])}
        items = {}
        for name in names:
            if name not in scripts:
                items[name] = {"status": "NOT_FOUND"}
                continue
            item = scripts[name]
            sr = requests.get(f"{BASE}/accounts/{quote(account, safe='')}/workers/scripts/{quote(name, safe='')}/schedules", headers=headers, timeout=TIMEOUT)
            sr.raise_for_status()
            sp = sr.json()
            if not sp.get("success"):
                raise RuntimeError(f"Cloudflare schedules query failed for {name}")
            schedules = sp.get("result", {}).get("schedules", [])
            items[name] = {
                "status": "DEPLOYED",
                "modified_on": item.get("modified_on"),
                "handlers": item.get("handlers", []),
                "cron_schedules": [{"cron": x.get("cron")} for x in schedules],
            }
        put("cloudflare", "OK" if all(x["status"] == "DEPLOYED" for x in items.values()) else "WARNING", workers=items)
    except Exception as e:
        put("cloudflare", "ERROR", error=f"{type(e).__name__}: {str(e)[:240]}")

def github_actions():
    token = os.getenv("GITHUB_TOKEN")
    if not token:
        put("github_actions", "NOT_CONFIGURED")
        return
    try:
        r = requests.get(f"{GITHUB}/repos/{REPO}/actions/workflows/{WORKFLOW}/runs?per_page=10",
                         headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json"},
                         timeout=TIMEOUT)
        r.raise_for_status()
        runs = r.json().get("workflow_runs", [])
        latest = runs[0] if runs else None
        put("github_actions", "OK" if latest and latest.get("conclusion") == "success" else "WARNING",
            recent_runs=[{"id": x.get("id"), "event": x.get("event"), "status": x.get("status"),
                          "conclusion": x.get("conclusion"), "created_at": x.get("created_at"),
                          "updated_at": x.get("updated_at")} for x in runs[:10]])
    except Exception as e:
        put("github_actions", "ERROR", error=f"{type(e).__name__}: {str(e)[:240]}")

def telegram():
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        put("telegram", "NOT_CONFIGURED")
        return
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=TIMEOUT)
        r.raise_for_status()
        p = r.json()
        if not p.get("ok"):
            raise RuntimeError("Telegram getMe returned ok=false")
        bot = p.get("result", {})
        put("telegram", "OK", bot_username=bot.get("username"), can_join_groups=bot.get("can_join_groups"))
    except Exception as e:
        put("telegram", "ERROR", error=f"{type(e).__name__}: {str(e)[:200]}")

def database():
    url = os.getenv("DATABASE_URL")
    if not url:
        put("supabase_database", "NOT_CONFIGURED")
        return
    try:
        import psycopg
        with psycopg.connect(url, connect_timeout=10) as conn:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute("SELECT COUNT(*) FROM public.bpi_predictions")
                count = cur.fetchone()[0]
        put("supabase_database", "OK", bpi_predictions_rows=count, query_mode="READ_ONLY")
    except Exception as e:
        put("supabase_database", "ERROR", error=f"{type(e).__name__}: {str(e)[:220]}")

cloudflare()
github_actions()
telegram()
database()
overall = "ERROR" if any(x["status"] == "ERROR" for x in report["checks"].values()) else (
    "WARNING" if any(x["status"] in ("WARNING", "NOT_CONFIGURED") for x in report["checks"].values()) else "OK"
)
report["overall"] = overall
print(json.dumps(report, ensure_ascii=False, indent=2))
with open("bpi-control-center-report.json", "w", encoding="utf-8") as f:
    json.dump(report, f, ensure_ascii=False, indent=2)
with open(os.environ.get("GITHUB_STEP_SUMMARY", "/dev/null"), "a", encoding="utf-8") as f:
    f.write("# BPI Control Center — rapport en lecture seule\n\n")
    f.write(f"**État global : {overall}**  \nVérifié : {report['checked_at_utc']}\n\n")
    for name, check in report["checks"].items():
        f.write(f"## {name} — {check['status']}\n\n")
        f.write("```json\n" + json.dumps(check, ensure_ascii=False, indent=2) + "\n```\n\n")
if overall == "ERROR":
    sys.exit(1)
