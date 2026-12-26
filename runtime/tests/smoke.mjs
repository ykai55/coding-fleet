import fs from 'node:fs';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import path from 'node:path';
const [mode, release] = process.argv.slice(2);
const stateFile = path.join(process.env.HOME, '.config/coding-fleet/state.json');
const state = () => JSON.parse(fs.readFileSync(stateFile));
const configFile = path.join(process.env.HOME, '.config/opencode/opencode.json');
const delay = ms => new Promise(r => setTimeout(r, ms));
async function ready() {
  for (let i = 0; i < 90; i++) {
    try {
      const r = await fetch('http://127.0.0.1:3000/health'); const health = await r.json();
      if (r.ok && health.isOpenCodeReady && health.openCodeRunning) return health;
    } catch {}
    await delay(1000);
  }
  throw new Error('Managed OpenCode did not become ready within 90s');
}
if (mode === 'publish') {
  fs.mkdirSync(`/releases/${release}`, { recursive: true });
  fs.writeFileSync(`/releases/${release}/release.json`, JSON.stringify({ id: release, config: { model: release === 'bad' ? 42 : `fake/${release}`, small_model: `fake/${release}`, autoupdate: false }, rules: { team: release }, skills: { shared: { 'SKILL.md': `---\nname: shared\ndescription: fixture\n---\nPUBLIC_${release}` } } }));
  fs.writeFileSync('/releases/current.new', release + '\n'); fs.renameSync('/releases/current.new', '/releases/current');
} else if (mode === 'check') {
  const health = await ready();
  assert.equal(process.getuid(), 1000);
  const mounts = fs.readFileSync('/proc/mounts', 'utf8').split('\n').map(line => line.split(' '));
  assert.ok(mounts.find(row => row[1] === '/tmp')[3].split(',').includes('noexec'));
  assert.ok(!mounts.find(row => row[1] === '/run/opencode-tmp')[3].split(',').includes('noexec'));
  assert.equal(fs.statSync('/run/opencode-tmp').uid, 1000);
  assert.equal(state().release, release === 'none' ? null : release);
  const config = JSON.parse(fs.readFileSync(configFile));
  assert.equal(config.small_model, release === 'none' ? undefined : `fake/${release}`);
  if (release === 'v2') assert.equal(config.model, 'personal/kept');
  const auth = await fetch('http://127.0.0.1:3000/auth/session', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ password: process.env.OPENCHAMBER_UI_PASSWORD }) });
  assert.equal(auth.status, 200);
  const cookie = auth.headers.getSetCookie().map(x => x.split(';')[0]).join('; ');
  const enterprise = await fetch('http://127.0.0.1:3000/api/openchamber/enterprise-policy', { headers: { cookie } });
  assert.equal(enterprise.status, 200);
  assert.equal((await enterprise.json()).enterpriseMode, true);
  const connect = await fetch('http://127.0.0.1:3000/api/credential', { method: 'POST', headers: { cookie, 'content-type': 'application/json' }, body: '{}' });
  assert.equal(connect.status, 403);
  const html = await fetch('http://127.0.0.1:3000/', { headers: { cookie } });
  assert.equal(html.status, 200); assert.match(await html.text(), /<html/i);
  // Exercise per-project bootstrap in one long-lived managed server, including
  // OpenChamber's own OPENCODE_CONFIG_CONTENT plugin injection.
  for (const personal of release === 'none' ? [] : [false, true]) {
    const dir = path.join(process.env.HOME, 'workspaces', personal ? 'personal-project' : 'public-project');
    fs.mkdirSync(dir, { recursive: true });
    if (personal) {
      const skillDir = path.join(dir, '.agents/skills/different-folder');
      fs.mkdirSync(skillDir, { recursive: true });
      fs.writeFileSync(path.join(skillDir, 'SKILL.md'), '---\nname: shared\ndescription: test\n---\nPROJECT_USER');
    }
    let list = [];
    for (let i = 0; i < 100; i++) {
      const response = await fetch(`http://127.0.0.1:3000/api/skill?location[directory]=${encodeURIComponent(dir)}`, { headers: { cookie } });
      assert.equal(response.status, 200);
      list = (await response.json()).data;
      if (list.some(x => x.name === 'shared' && (personal ? x.content.includes('PROJECT_USER') : x.content.includes(`PUBLIC_${release}`)))) break;
      await delay(100);
    }
    assert.equal(list.filter(x => x.name === 'shared').length, 1);
    assert.match(list.find(x => x.name === 'shared').content, personal ? /PROJECT_USER/ : new RegExp(`PUBLIC_${release}`));
  }
  assert.match(spawnSync('opencode', ['--version'], { encoding: 'utf8' }).stdout.trim(), /(?:^|v)2\.3\.2$/);
  for (const pid of spawnSync('pgrep', ['-x', 'opencode'], { encoding: 'utf8' }).stdout.trim().split(/\s+/)) {
    assert.ok(!fs.readFileSync(`/proc/${pid}/environ`, 'utf8').split('\0').some(x => x.startsWith('OPENCODE_CONFIG_DIR=')));
  }
  assert.notEqual(spawnSync('sh', ['-c', 'command -v sudo || command -v docker']).status, 0);
  assert.throws(() => fs.writeFileSync('/opt/coding-fleet/no-write', 'x'));
  console.log(JSON.stringify({ release, generation: state().generation, uid: process.getuid(), health }));
} else if (mode === 'edit') {
  delete process.env.OPENCODE_CONFIG_DIR;
  const ui = await import('/opt/openchamber/packages/web/build/server/lib/opencode/config-files.js');
  const layers = ui.readConfigLayers();
  const target = ui.getJsonWriteTarget(layers, 'user');
  assert.equal(target.path, configFile);
  target.config.model = 'personal/kept';
  ui.writeConfig(target.config, target.path);
  assert.equal(ui.readConfigLayers().mergedConfig.model, 'personal/kept');
  const auth = await fetch('http://127.0.0.1:3000/auth/session', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ password: process.env.OPENCHAMBER_UI_PASSWORD }) });
  assert.equal(auth.status, 200);
  const cookie = auth.headers.getSetCookie().map(x => x.split(';')[0]).join('; ');
  let selected;
  for (let i = 0; i < 50; i++) {
    const response = await fetch(`http://127.0.0.1:3000/api/config?location[directory]=${encodeURIComponent(process.env.HOME)}`, { headers: { cookie } });
    assert.equal(response.status, 200);
    const documents = await response.json();
    selected = documents.find(entry => entry.type === 'document' && entry.path === configFile)?.info.model;
    if (selected?.providerID === 'personal' && selected?.model === 'kept') break;
    await delay(100);
  }
  assert.deepEqual(selected, { providerID: 'personal', model: 'kept' });
  const nativePids = spawnSync('pgrep', ['-x', 'opencode'], { encoding: 'utf8' }).stdout.trim().split(/\s+/);
  assert.ok(nativePids.some(pid => /r-xp[^\n]*\/run\/opencode-tmp\/\.bun-[^\n]*\.node/.test(fs.readFileSync(`/proc/${pid}/maps`, 'utf8'))), 'Bun must load its embedded native module from the executable tmpfs');
  console.log('native watcher hot-reloaded the saved configuration without restarting OpenCode');
} else if (mode === 'corrupt') {
  fs.mkdirSync(path.dirname(configFile), { recursive: true });
  fs.writeFileSync(configFile, '{malformed fake-private-marker');
  fs.mkdirSync(path.join(process.env.HOME, '.config/coding-fleet'), { recursive: true });
  fs.writeFileSync(path.join(process.env.HOME, '.config/coding-fleet/choices.json'), '{invalid-choice');
} else if (mode === 'recovery') {
  const report = JSON.parse(fs.readFileSync(path.join(process.env.HOME, '.config/coding-fleet/recovery.json')));
  assert.equal(report.warning, true); assert.ok(!JSON.stringify(report).includes('fake-private-marker'));
  assert.ok(report.events.some(x => x.kind === release));
  const status = spawnSync('fleet-config', ['status'], { encoding: 'utf8' });
  assert.equal(status.status, 0); assert.equal(JSON.parse(status.stdout).recovery.warning, true);
  console.log(`recovery ${release}: warning readable; web remains usable`);
} else if (mode === 'child') {
  await ready(); const before = state().generation;
  assert.equal(spawnSync('pkill', ['-TERM', '-x', 'opencode']).status, 0);
  await delay(20000); await ready();
  assert.equal(state().generation, before); assert.equal(state().release, 'v1');
  assert.equal(JSON.parse(fs.readFileSync(configFile)).small_model, 'fake/v1');
  console.log('managed child recovered; container-start generation and release unchanged');
} else throw new Error('Unknown smoke mode');
