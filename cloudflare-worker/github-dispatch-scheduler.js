/**
 * BPI external scheduler: triggers the existing GitHub Actions halftime scanner.
 * Deploy as a Cloudflare Worker with a 5-minute Cron Trigger.
 * Required Worker secret: GH_DISPATCH_TOKEN (fine-grained PAT, this repo only,
 * Actions permission: Read and write).
 */
const OWNER = "DAVID-MERMOZ";
const REPO = "BPI-BASKETBALL-PREDICTIVE-INTELLIGENCE";
const WORKFLOW = "bpi_live_monitor.yml";
const BRANCH = "main";

async function triggerGitHub(env) {
  if (!env.GH_DISPATCH_TOKEN) throw new Error("Missing GH_DISPATCH_TOKEN Worker secret.");
  const url = `https://api.github.com/repos/${OWNER}/${REPO}/actions/workflows/${WORKFLOW}/dispatches`;
  const response = await fetch(url, {
    method: "POST",
    headers: {
      "Accept": "application/vnd.github+json",
      "Authorization": `Bearer ${env.GH_DISPATCH_TOKEN}`,
      "X-GitHub-Api-Version": "2022-11-28",
      "Content-Type": "application/json",
      "User-Agent": "BPI-External-Scheduler"
    },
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
