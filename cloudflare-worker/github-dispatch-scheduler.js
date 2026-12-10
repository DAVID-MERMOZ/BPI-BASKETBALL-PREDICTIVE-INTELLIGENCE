/**
 * BPI external scheduler: triggers the existing GitHub Actions halftime scanner.
 * Deploy as a Cloudflare Worker with a 5-minute Cron Trigger.
 * Required Worker secret: GH_DISPATCH_TOKEN (fine-grained PAT, this repo only,
 * Actions permission: Read and write).
 *
 * Prevents duplicate dispatches while a real scanner is queued/running.
 * A queued run older than STALE_QUEUED_MINUTES is ignored ONLY when GitHub
 * confirms that it has no jobs. This prevents an orphaned queued run from
 * blocking the scanner forever without bypassing a queued run that has
 * actually been assigned jobs.
 */
const OWNER = "DAVID-MERMOZ";
const REPO = "BPI-BASKETBALL-PREDICTIVE-INTELLIGENCE";
const WORKFLOW = "bpi_live_monitor.yml";
const BRANCH = "main";
const STALE_QUEUED_MINUTES = 20;

function githubHeaders(env) {
  return {
    "Accept": "application/vnd.github+json",
    "Authorization": `Bearer ${env.GH_DISPATCH_TOKEN}`,
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "BPI-External-Scheduler"
  };
}

async function githubGet(url, env, label) {
  const response = await fetch(url, {
    headers: githubHeaders(env),
    signal: AbortSignal.timeout(20000)
  });
  if (!response.ok) {
    const detail = (await response.text()).slice(0, 300);
    throw new Error(`${label}: HTTP ${response.status} ${detail}`);
  }
  return response.json();
}

async function hasActiveRun(env) {
  const base = `https://api.github.com/repos/${OWNER}/${REPO}/actions/workflows/${WORKFLOW}/runs?branch=${BRANCH}&per_page=10`;

  // Any in-progress scanner is active, regardless of age.
  const running = await githubGet(`${base}&status=in_progress`, env, "GitHub running-run check");
  const runningRuns = Array.isArray(running.workflow_runs) ? running.workflow_runs : [];
  if (runningRuns.length > 0) {
    console.log(`Skipping dispatch: scanner already in progress (run #${runningRuns[0].id}).`);
    return true;
  }

  // A queued run is active only if it is recent, or if GitHub has assigned jobs.
  const queued = await githubGet(`${base}&status=queued`, env, "GitHub queued-run check");
  const queuedRuns = Array.isArray(queued.workflow_runs) ? queued.workflow_runs : [];
  const now = Date.now();

  for (const run of queuedRuns) {
    const createdAt = Date.parse(run.created_at || "");
    const ageMinutes = Number.isFinite(createdAt)
      ? (now - createdAt) / 60000
      : 0;

    if (ageMinutes <= STALE_QUEUED_MINUTES) {
      console.log(`Skipping dispatch: scanner queued recently (run #${run.id}, ${Math.max(0, Math.round(ageMinutes))} min).`);
      return true;
    }

    const jobsUrl = `https://api.github.com/repos/${OWNER}/${REPO}/actions/runs/${run.id}/jobs?per_page=100`;
    const jobsData = await githubGet(jobsUrl, env, `GitHub jobs check for run #${run.id}`);
    const jobs = Array.isArray(jobsData.jobs) ? jobsData.jobs : [];

    if (jobs.length > 0) {
      console.log(`Skipping dispatch: old queued run #${run.id} has ${jobs.length} job(s); leaving it untouched.`);
      return true;
    }

    console.warn(`Ignoring orphaned queued run #${run.id}: ${Math.floor(ageMinutes)} min old and GitHub reports zero jobs.`);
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
