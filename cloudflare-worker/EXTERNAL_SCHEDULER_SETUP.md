# BPI external scheduler (Cloudflare Workers)

This Worker is an external clock for the existing GitHub Actions halftime scanner.
It does not collect sports data itself and does not send Telegram messages. It asks
GitHub to start the existing `bpi_live_monitor.yml` workflow.

## Cloudflare setup

1. In Cloudflare, open **Workers & Pages** and create a Worker named
   `bpi-external-scheduler`.
2. Paste the contents of `cloudflare-worker/github-dispatch-scheduler.js`
   into the Worker's editor and deploy.
3. In the Worker settings, add a **Secret** named `GH_DISPATCH_TOKEN`.
4. Create a GitHub fine-grained personal access token restricted to this
   repository only, with **Actions: Read and write** permission. The Worker also reads workflow-run status to avoid duplicate dispatches; this permission covers that check. Add it as the
   Cloudflare secret; never commit it to this repository or paste it into chat.
5. In the Worker's **Triggers** settings, add a Cron Trigger:
   `*/5 * * * *` (every five minutes, UTC).
6. Check **Observability / Logs** after the next scheduled tick. A successful
   dispatch should log “Accepted BPI scanner dispatch”. Then verify a new run
   appears under the repository's Actions tab.

## Important safeguards

- The Worker checks for queued or in-progress scanner runs before dispatching; if one exists, it skips that tick to avoid building a queue.\n- Keep the existing GitHub workflow and its concurrency group enabled.
- The Worker dispatches the same scanner; it does not create a second collector
  or a second prediction engine.
- GitHub may queue or delay runs, so this improves the trigger source but does
  not guarantee execution at an exact minute.
- If the PAT is revoked or expires, the Worker logs a dispatch error. Rotate the
  secret in Cloudflare; do not put the token in source control.
- The Worker has no public endpoint that accepts arbitrary dispatch requests;
  only its scheduled event triggers GitHub.
