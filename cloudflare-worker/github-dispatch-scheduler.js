/**
 * BPI external scheduler: triggers the existing GitHub Actions halftime scanner.
 * Deploy as a Cloudflare Worker with a 5-minute Cron Trigger.
 * Required Worker secret: GH_DISPATCH_TOKEN (fine-grained PAT, this repo only,
 * Actions permission: Read and write).
 *
 * Checks for queued/running scanner jobs first to prevent a backlog of dispatches.
 */
const OWNER = "DAVID-MERMOZ";
const REPO = "BPI-BASKETBALL-PREDICTIVE-INTELLIGENCE";
const WORKFLOW = "bpi_live_monitor.yml";
const BRANCH = "main";

function githubHeaders(env) {
  return {
    "Accept": "application/vnd.github+json",
    "Authorization": `Bearer ${env.GH_DISPATCH_TOKEN}`,
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "BPI-External-Scheduler"
  };
}

async function hasActiveRun(env) {
  const base = `https://api.github.com/repos/${OWNER}/${REPO}/actions/workflows/${WORKFLOW}/runs?branch=${BRANCH}&per_page=10`;
  const statuses = ["queued", "in_progress"];
  const responses = await Promise.all(statuses.map(status =>
    fetch(`${base}&status=${status}`, {
      headers: githubHeaders(env),
      signal: AbortSignal.timeout(20000)
    })
  ));

  for (let i = 0; i < responses.length; i++) {
    const response = responses[i];
    if (!response.ok) {
      const detail = (await response.text()).slice(0, 300);
      throw new Error(`GitHub active-run check failed: HTTP ${response.status} ${detail}`);
    }
    const data = await response.json();
    const runs = Array.isArray(data.workflow_runs) ? data.workflow_runs : [];
    if (runs.length > 0) {
      console.log(`Skipping dispatch: scanner already ${statuses[i]} (run #${runs[0].id}).`);
      return true;
    }
  }
  return false;
}

async function triggerGitHub(env) {
  if (!env.GH_DISPATCH_TOKEN) throw new Error("Missing GH_DISPATCH_TOKEN Worker secret.");
  if (await hasActiveRun(env)) return;

  const url = `https://api.github.com/repos/${OWNER}/${REPO}/actions/workflows/${WORKFLOW}/dispatches`;
  const response = await fetch(url, {
    method: "POST",
    headers: { ...githubHeaders(env), "Content-Type": "application/json" },
    body: JSON.stringify({ ref: BRANCH }),
    signal: AbortSignal.timeout(20000)
  });
  if (response.status !== 204) {
    const detail = (await response.text()).slice(0, 500);
    throw new Error(`GitHub dispatch failed: HTTP ${response.status} ${detail}`);
  }
  console.log(`Accepted BPI scanner dispatch at ${new Date().toISOString()}`);
}

export default {
  async scheduled(controller, env, ctx) {
    ctx.waitUntil(triggerGitHub(env).catch(error => {
      console.error("BPI external scheduler error:", error.message);
      throw error;
    }));
  },
  async fetch() {
    return new Response("BPI external scheduler configured for scheduled triggers.", { status: 200 });
  }
};
