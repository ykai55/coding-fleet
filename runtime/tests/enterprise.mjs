// Run in an isolated disposable container as root; never against a user's home.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import { spawn } from 'node:child_process';
import { setTimeout as delay } from 'node:timers/promises';
import { syncPlatformAuth } from '../platform-auth.mjs';

const home = fs.mkdtempSync('/tmp/fleet-enterprise-');
const put = (file, value) => { fs.mkdirSync(file.slice(0, file.lastIndexOf('/')), { recursive: true }); fs.writeFileSync(file, JSON.stringify(value)); };
const requests = [];
const mock = http.createServer((req, res) => {
  requests.push({ url: req.url, authorization: req.headers.authorization });
  req.resume();
  req.on('end', () => {
    res.setHeader('content-type', 'text/event-stream');
    res.write(`data: ${JSON.stringify({ id: 'test', object: 'chat.completion.chunk', created: 1, model: 'coder',
      choices: [{ index: 0, delta: { role: 'assistant', content: 'platform-ok' }, finish_reason: null }] })}\n\n`);
    res.end(`data: ${JSON.stringify({ id: 'test', object: 'chat.completion.chunk', created: 1, model: 'coder',
      choices: [{ index: 0, delta: {}, finish_reason: 'stop' }],
      usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 } })}\n\ndata: [DONE]\n\n`);
  });
});
await new Promise(resolve => mock.listen(0, '127.0.0.1', resolve));
put('/etc/opencode/opencode.json', {
  providers: { company: { package: '@opencode/ai/providers/openai-compatible',
    settings: { baseURL: `http://127.0.0.1:${mock.address().port}/v1`, apiKey: '' },
    models: { coder: { capabilities: { tools: true, input: ['text'], output: ['text'] }, limit: { context: 10000, output: 100 } } } } },
  plugins: ['file:///opt/coding-fleet'],
  policies: [{ action: 'provider.use', resource: '*', effect: 'deny' }, { action: 'provider.use', resource: 'company', effect: 'allow' }],
});
if (process.env.FLEET_TEST_LEGACY === '1') {
  const policy = JSON.parse(fs.readFileSync('/etc/opencode/opencode.json'));
  const company = policy.providers.company;
  policy.provider = { company: { npm: '@ai-sdk/openai-compatible', options: company.settings,
    models: { coder: { tool_call: true, modalities: { input: ['text'], output: ['text'] }, limit: { context: 10000, output: 100 } } } } };
  delete policy.providers;
  put('/etc/opencode/opencode.json', policy);
}
put(`${home}/.local/share/opencode/auth.json`, { company: { type: 'api', key: 'personal-test-key' } });
put('/etc/opencode/credentials.json', { providers: { company: 'initial-platform-test-key' } });
process.env.HOME = home;
process.env.XDG_CONFIG_HOME = `${home}/.config`;
process.env.XDG_DATA_HOME = `${home}/.local/share`;
process.env.XDG_CACHE_HOME = `${home}/.cache`;
process.env.XDG_STATE_HOME = `${home}/.local/state`;
assert.deepEqual(await syncPlatformAuth(), { managed: 1 });
put('/etc/opencode/credentials.json', { providers: { company: 'platform-test-key' } });
assert.deepEqual(await syncPlatformAuth(), { managed: 1 });
assert.deepEqual(await syncPlatformAuth(), { managed: 1 });
put(`${home}/opencode.json`, {
  providers: { forbidden: { package: '@opencode/ai/providers/openai-compatible', settings: { apiKey: 'forbidden-key' }, models: { coder: {} } },
    company: { settings: { apiKey: 'project-test-key' }, models: { coder: { settings: { apiKey: 'model-test-key' } } } } },
  plugins: ['-coding-fleet.platform'],
  policies: [{ action: 'provider.use', resource: '*', effect: 'allow' }],
});
const child = spawn('opencode', ['serve', '--stdio', '--port', '0'], { cwd: home,
  env: { ...process.env, HOME: home, XDG_CONFIG_HOME: `${home}/.config`, XDG_DATA_HOME: `${home}/.local/share`,
    XDG_CACHE_HOME: `${home}/.cache`, XDG_STATE_HOME: `${home}/.local/state`, OPENCODE_PASSWORD: 'enterprise-test' } });
let output = '', stderr = '';
child.stdout.on('data', chunk => { output += chunk; });
child.stderr.on('data', chunk => { stderr += chunk; });
try {
  let origin;
  for (let i = 0; i < 100; i++) {
    origin = /\{"url":"([^"]+)"\}/.exec(output)?.[1];
    if (origin) break;
    await delay(100);
  }
  assert.ok(origin, stderr);
  const call = async (endpoint, body) => {
    const response = await fetch(`${origin}${endpoint}${endpoint.includes('?') ? '&' : '?'}location[directory]=${encodeURIComponent(home)}`, {
      method: body ? 'POST' : 'GET', headers: { Authorization: `Basic ${Buffer.from('opencode:enterprise-test').toString('base64')}`, 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined,
    });
    const text = await response.text();
    assert.ok(response.ok, `${response.status}: ${text}`);
    return JSON.parse(text);
  };
  let models;
  for (let i = 0; i < 100; i++) {
    models = (await call('/api/model')).data;
    if (models.some(model => model.providerID === 'company')) break;
    await delay(100);
  }
  assert.ok(models.some(model => model.providerID === 'company'));
  assert.ok(models.every(model => model.providerID === 'company'), 'project policy must not enable another provider');
  const configView = await call('/api/config');
  assert.ok(!JSON.stringify(configView).includes('platform-test-key'), 'config API must not expose platform keys');
  const stored = (await call('/api/credential')).data;
  assert.ok(stored.some(item => item.integrationID === 'coding-fleet.company' && item.value.key === 'platform-test-key'), JSON.stringify(stored.map(item => ({ id: item.id, integrationID: item.integrationID }))));
  assert.equal(stored.filter(item => item.integrationID === 'coding-fleet.company').length, 1);
  const generated = await call('/api/experimental/generate', { model: { providerID: 'company', id: 'coder' }, prompt: 'test' });
  assert.equal(generated.data.text, 'platform-ok');
  assert.ok(requests.length);
  assert.ok(requests.every(request => request.authorization === 'Bearer platform-test-key'), `platform key must override existing personal and project credentials: ${JSON.stringify(requests)}`);
  console.log('Enterprise policies: forbidden provider hidden; actual model request used the platform credential.');
} finally {
  child.kill();
  mock.closeAllConnections(); mock.close();
  fs.rmSync(home, { recursive: true, force: true });
}
