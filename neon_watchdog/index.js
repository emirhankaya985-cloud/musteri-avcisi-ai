const repository = 'emirhankaya985-cloud/musteri-avcisi-ai';
const api = `https://api.github.com/repos/${repository}`;
const workflows = ['lead-digest.yml', 'osm-incremental-discovery.yml'];

async function github(path, token, method = 'GET', body) {
  const response = await fetch(`${api}${path}`, {
    method,
    headers: {
      Accept: 'application/vnd.github+json',
      Authorization: `Bearer ${token}`,
      'X-GitHub-Api-Version': '2022-11-28',
      'Content-Type': 'application/json',
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) throw new Error(`GitHub HTTP ${response.status}`);
  return response.status === 204 ? null : response.json();
}

export default {
  async fetch(request) {
    const invocationId = request.headers.get('x-neon-trigger-invocation-id');
    let delivery;
    try { delivery = await request.json(); } catch { delivery = null; }
    if (!invocationId || !delivery || delivery.invocation_id !== invocationId ||
        delivery.trigger?.type !== 'schedule' ||
        delivery.trigger?.name !== 'musteri-avcisi-free-watchdog' ||
        typeof delivery.data?.scheduled_at !== 'string') {
      return new Response('Unauthorized trigger', { status: 401 });
    }
    const token = process.env.GITHUB_ACTIONS_DISPATCH_TOKEN;
    if (!token) return new Response('Missing GitHub dispatch token', { status: 503 });

    const scheduled = new Date(delivery.data.scheduled_at);
    if (Number.isNaN(scheduled.getTime())) return new Response('Invalid schedule', { status: 400 });
    const now = new Date();
    if (now.getUTCHours() > 16 || now.getTime() - scheduled.getTime() > 45 * 60 * 1000) {
      return new Response('Expired or outside Istanbul window');
    }
    const hour = scheduled.getUTCHours();
    if (hour < 9 || hour > 16) return new Response('Outside Istanbul window');
    const slotStart = new Date(scheduled);
    slotStart.setUTCMinutes(0, 0, 0);
    const slotEnd = new Date(slotStart.getTime() + 60 * 60 * 1000);
    const result = [];
    for (const workflow of workflows) {
      if (workflow === 'osm-incremental-discovery.yml' && hour !== 9) continue;
      const data = await github(`/actions/workflows/${workflow}/runs?branch=main&per_page=100`, token);
      const runs = data.workflow_runs.filter((run) =>
        run.head_branch === 'main' &&
        ['schedule', 'workflow_dispatch'].includes(run.event) &&
        new Date(run.created_at) >= slotStart && new Date(run.created_at) < slotEnd
      );
      const alreadyRunning = runs.some((run) => ['queued', 'in_progress', 'waiting'].includes(run.status));
      const succeeded = runs.some((run) => ['success', 'skipped', 'neutral'].includes(run.conclusion));
      const dispatched = runs.some((run) => run.event === 'workflow_dispatch');
      if (!alreadyRunning && !succeeded && !dispatched) {
        await github(`/actions/workflows/${workflow}/dispatches`, token, 'POST', { ref: 'main' });
        result.push(`${workflow}:dispatched`);
      } else {
        result.push(`${workflow}:covered`);
      }
    }
    return Response.json({ scheduledAt: scheduled.toISOString(), result });
  },
};
