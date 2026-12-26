import fs from 'node:fs';
import crypto from 'node:crypto';
import { spawn } from 'node:child_process';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

export async function syncPlatformAuth(file = '/etc/opencode/credentials.json') {
  const snapshot = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : { providers: {} };
  const password = crypto.randomBytes(32).toString('hex');
  const child = spawn('opencode', ['serve', '--stdio', '--port', '0', '--hostname', '127.0.0.1'], {
    cwd: process.env.HOME,
    env: { ...process.env, OPENCODE_PASSWORD: password, OPENCODE_SERVER_PASSWORD: password },
    stdio: ['pipe', 'pipe', 'ignore'],
  });
  let output = '', startupError;
  child.on('error', error => { startupError = error; });
  child.stdout.on('data', chunk => { output = (output + chunk).slice(-65536); });
  const exited = new Promise(resolve => child.on('close', resolve));
  try {
    let origin;
    for (let i = 0; i < 300; i++) {
      if (startupError || child.exitCode !== null) throw new Error('Credential service failed to start');
      origin = /\{"url":"([^"]+)"\}/.exec(output)?.[1];
      if (origin) break;
      await delay(100);
    }
    if (!origin) throw new Error('Credential service startup timed out');
    const call = async (method, endpoint, body) => {
      const response = await fetch(origin + endpoint, {
        method, headers: { Authorization: `Basic ${Buffer.from(`opencode:${password}`).toString('base64')}`, 'Content-Type': 'application/json' },
        body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(15000),
      });
      if (!response.ok) throw new Error(`Credential synchronization failed (${response.status})`);
      return response.status === 204 ? undefined : response.json();
    };
    const saved = (await call('GET', '/api/credential')).data;
    const retained = new Set();
    for (const [provider, key] of Object.entries(snapshot.providers)) {
      if (typeof key !== 'string' || !key) throw new Error('Invalid platform credential snapshot');
      const integrationID = `coding-fleet.${provider}`;
      const existing = saved.find(item => item.integrationID === integrationID && item.value.type === 'key' && item.value.key === key);
      if (existing) {
        retained.add(existing.id);
        await call('POST', `/api/credential/${encodeURIComponent(existing.id)}/activate`);
      } else {
        const created = await call('POST', '/api/credential', { integrationID, label: 'Coding Fleet', value: { type: 'key', key }, activate: true });
        retained.add(created.data.id);
      }
    }
    // New credentials are activated before obsolete platform rows are removed.
    // A retry after interruption converges without touching personal accounts.
    for (const item of saved) {
      if (item.integrationID.startsWith('coding-fleet.') && !retained.has(item.id)) {
        await call('DELETE', `/api/credential/${encodeURIComponent(item.id)}`);
      }
    }
    return { managed: retained.size };
  } finally {
    child.stdin.end();
    child.kill('SIGTERM');
    const kill = setTimeout(() => child.kill('SIGKILL'), 5000);
    await exited;
    clearTimeout(kill);
  }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  try { console.log(JSON.stringify(await syncPlatformAuth())); }
  catch (error) { console.error(`[coding-fleet credentials] ${error.message}`); process.exitCode = 1; }
}
