import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { apply, start, rollback } from '../adapter.mjs';
import fleetSkills from '../platform-plugin.js';

function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'fleet-adapter-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const home = path.join(root, 'home'), releases = path.join(root, 'releases');
  const put = (file, text) => { fs.mkdirSync(path.dirname(file), { recursive: true }); fs.writeFileSync(file, text); };
  const skill = body => ({ 'SKILL.md': `---\nname: shared\ndescription: fixture\n---\n${body}`, 'scripts/a.sh': 'support' });
  const publish = (id, extra = {}) => {
    put(path.join(releases, id, 'release.json'), JSON.stringify({ id, config: { model: `fake/${id}`, small_model: `fake/${id}`, agent: { retired: { prompt: id } } }, rules: { disabled: id, replaced: id, follow: id }, skills: { shared: skill(id) }, ...extra }));
    put(path.join(releases, 'current'), id + '\n');
  };
  const configFile = path.join(home, '.config/opencode/opencode.json');
  const config = () => JSON.parse(fs.readFileSync(configFile));
  return { root, home, releases, put, publish, config, configFile, skill, run: fail => apply(home, releases, fail) };
}

test('startup-only v2, edits, deletions, support files, removal/re-add, restore and rollback', t => {
  const f = fixture(t); f.publish('v1'); f.run();
  const active = path.join(f.home, '.config/coding-fleet/current');
  const before = f.config(); before.model = 'personal/model'; delete before.agent.retired;
  before.instructions = before.instructions.filter(x => !x.endsWith('/disabled.md'));
  f.put(f.configFile, JSON.stringify(before));
  f.put(path.join(active, 'rules/replaced.md'), 'PERSONAL_RULE');
  f.put(path.join(active, 'skills/shared/scripts/local.txt'), 'UNKNOWN_SUPPORT');
  f.put(path.join(active, 'skills/shared/scripts/binary.dat'), Buffer.from([255, 0, 128]));
  f.put(path.join(f.home, '.config/opencode/skills/shared/SKILL.md'), f.skill('PERSONAL_SKILL')['SKILL.md']);
  f.publish('v2'); assert.equal(f.config().small_model, 'fake/v1');
  let state = f.run();
  assert.equal(f.config().model, 'personal/model'); assert.equal(f.config().small_model, 'fake/v2');
  assert.equal(f.config().agent.retired, undefined);
  assert.equal(state.ruleBodies.disabled, undefined); assert.equal(state.ruleBodies.replaced, 'PERSONAL_RULE'); assert.equal(state.ruleBodies.follow, 'v2');
  assert.equal(state.skillFiles.shared['scripts/local.txt'], 'UNKNOWN_SUPPORT');
  assert.deepEqual(fs.readFileSync(path.join(active, 'skills/shared/scripts/binary.dat')), Buffer.from([255, 0, 128]));
  f.publish('gone', { rules: {}, skills: {} }); f.run();
  f.publish('v3'); state = f.run();
  assert.equal(state.ruleBodies.disabled, undefined); assert.equal(state.ruleBodies.replaced, 'PERSONAL_RULE');
  assert.equal(state.skillFiles.shared['scripts/local.txt'], 'UNKNOWN_SUPPORT');
  f.put(path.join(f.home, '.config/coding-fleet/choices.json'), JSON.stringify({ version: 1, config: [{ path: ['model'], mode: 'follow' }], rules: { disabled: { mode: 'follow' }, replaced: { mode: 'follow' } }, skills: { shared: { mode: 'follow' } } }));
  state = f.run(); assert.equal(f.config().model, 'fake/v3'); assert.equal(state.ruleBodies.replaced, 'v3'); assert.equal(state.ruleBodies.disabled, 'v3');
  assert.equal(state.skillFiles.shared['scripts/local.txt'], undefined);
  // Explicit follow leaves every old generation and personal native tree intact.
  assert.match(fs.readFileSync(path.join(f.home, '.config/opencode/skills/shared/SKILL.md'), 'utf8'), /PERSONAL_SKILL/);
  rollback(f.home); assert.equal(f.config().model, 'personal/model');
});

test('restore-follow permits later UI overrides and repeated CLI follow is explicit', t => {
  const f = fixture(t); f.publish('v1'); f.run();
  const choose = () => {
    const result = spawnSync('node', ['/opt/coding-fleet/cli.mjs', 'choose', 'config', '["model"]', 'follow'], { env: { ...process.env, HOME: f.home }, encoding: 'utf8' });
    assert.equal(result.status, 0, result.stderr);
  };
  choose(); f.run();
  f.put(f.configFile, JSON.stringify({ ...f.config(), model: 'user/after-follow' }));
  f.publish('v2'); f.run(); assert.equal(f.config().model, 'user/after-follow');
  choose(); f.run(); assert.equal(f.config().model, 'fake/v2');
});

test('failed schema, frontmatter, traversal and precommit leave active state intact', t => {
  const f = fixture(t); f.publish('v1'); f.run();
  const bytes = fs.readFileSync(f.configFile, 'utf8');
  const state = fs.readFileSync(path.join(f.home, '.config/coding-fleet/state.json'), 'utf8');
  for (const extra of [{ config: { model: 42 } }, { skills: { shared: { 'SKILL.md': 'no frontmatter' } } }, { skills: { shared: { ...f.skill('x'), '../escape': 'bad' } } }]) {
    f.publish('bad', extra); assert.throws(() => f.run()); assert.equal(fs.readFileSync(f.configFile, 'utf8'), bytes);
  }
  f.publish('v2'); assert.throws(() => f.run('before-commit'), /Injected/);
  assert.equal(fs.readFileSync(path.join(f.home, '.config/coding-fleet/state.json'), 'utf8'), state);
  assert.equal(fs.readFileSync(f.configFile, 'utf8'), bytes);
});

test('JSONC migration preserves exact import and detects multiple globals', t => {
  const f = fixture(t);
  const source = path.join(f.home, '.config/opencode/config.json');
  const text = '{ // comment\n "model":"personal/existing",\n}';
  f.put(source, text); f.publish('v1'); f.run();
  assert.equal(f.config().model, 'personal/existing'); assert.ok(fs.lstatSync(f.configFile).isSymbolicLink());
  const imports = path.join(f.home, '.config/coding-fleet/imports');
  assert.equal(fs.readFileSync(path.join(imports, fs.readdirSync(imports)[0]), 'utf8'), text);
  f.put(path.join(f.home, '.config/opencode/opencode.jsonc'), '{}');
  assert.throws(() => f.run(), /Multiple global/);
  assert.equal(f.config().model, 'personal/existing');
});

test('missing marker boots; deleted public skills stay disabled after removal/re-add', t => {
  const f = fixture(t); assert.equal(f.run().release, null);
  f.publish('v1'); f.run();
  fs.unlinkSync(path.join(f.home, '.config/coding-fleet/current/skills/shared/SKILL.md'));
  f.publish('v2'); assert.equal(f.run().skillFiles.shared, undefined);
  f.publish('gone', { skills: {} }); f.run(); f.publish('v3'); assert.equal(f.run().skillFiles.shared, undefined);
});

test('interrupted migration recovers personal edits and nested follow preserves siblings', t => {
  const f = fixture(t); f.publish('v1'); f.run();
  // Web editors may replace the config symlink via atomic save.
  fs.unlinkSync(f.configFile);
  f.put(f.configFile, JSON.stringify({ provider: { custom: { name: 'personal', options: { baseURL: 'http://127.0.0.1:9' } } } }));
  f.publish('v2'); assert.throws(() => f.run('after-import'), /interruption/);
  f.run(); assert.equal(f.config().provider.custom.name, 'personal');
  f.put(path.join(f.home, '.config/coding-fleet/choices.json'), JSON.stringify({ version: 1, config: [{ path: ['provider', 'custom', 'name'], mode: 'follow' }], rules: {}, skills: {} }));
  f.run(); assert.equal(f.config().provider.custom.name, undefined);
  assert.equal(f.config().provider.custom.options.baseURL, 'http://127.0.0.1:9');
});

test('managed directory symlinks and malformed personal JSONC fail without writes', t => {
  const f = fixture(t); f.publish('v1'); f.run();
  const original = fs.readFileSync(f.configFile, 'utf8');
  f.put(f.configFile, '{ invalid'); assert.throws(() => f.run(), /Invalid JSON/);
  assert.equal(fs.readFileSync(f.configFile, 'utf8'), '{ invalid');
  f.put(f.configFile, original);
  const imports = path.join(f.home, '.config/coding-fleet/imports');
  fs.rmdirSync(imports); fs.symlinkSync(f.root, imports);
  assert.throws(() => f.run(), /Expected real directory/);
});

test('native V2 configuration survives generation and retains the fleet plugin', t => {
  const f = fixture(t);
  f.publish('v2-native', { config: {
    providers: { company: { package: '@opencode/ai/providers/openai-compatible', settings: { baseURL: 'https://example.invalid/v1', apiKey: 'native-secret' }, models: { coder: { capabilities: { tools: true } } } } },
    agents: { review: { system: 'Review carefully.' } },
    plugins: [], skills: ['./personal-skills'],
    policies: [{ action: 'provider.use', resource: 'company', effect: 'allow' }],
  } });
  f.run();
  assert.equal(f.config().providers.company.settings.apiKey, undefined);
  assert.equal(f.config().providers.company.settings.baseURL, 'https://example.invalid/v1');
  assert.equal(f.config().agents.review.system, 'Review carefully.');
  assert.deepEqual(f.config().skills, ['./personal-skills']);
  assert.ok(f.config().plugins.includes('file:///opt/coding-fleet'));
});

test('CLI explicit pin-to-current and provider/MCP/command edits survive v2', t => {
  const f = fixture(t);
  const config = version => ({ model: `fake/${version}`, provider: { team: { name: version, options: { baseURL: 'http://127.0.0.1:9' } } }, mcp: { test: { type: 'remote', url: `http://127.0.0.1:9/${version}`, enabled: false } }, command: { sample: { template: version }, removed: { template: version } } });
  f.publish('v1', { config: config('v1') }); f.run();
  const before = f.config(); before.provider.team.name = 'personal'; before.command.sample.template = 'MY_PROMPT'; delete before.command.removed;
  before.provider.mine = { name: 'mine' }; before.instructions.push('/personal/rule.md');
  f.put(f.configFile, JSON.stringify(before));
  const result = spawnSync('node', ['/opt/coding-fleet/cli.mjs', 'choose', 'config', '["model"]', 'set', '"fake/v1"'], { env: { ...process.env, HOME: f.home }, encoding: 'utf8' });
  assert.equal(result.status, 0, result.stderr);
  f.publish('v2', { config: config('v2') }); f.run();
  const after = f.config(); assert.equal(after.model, 'fake/v1'); assert.equal(after.provider.team.name, 'personal');
  assert.equal(after.provider.mine.name, 'mine'); assert.equal(after.mcp.test.url, 'http://127.0.0.1:9/v2');
  assert.equal(after.command.sample.template, 'MY_PROMPT'); assert.equal(after.command.removed, undefined);
  assert.ok(after.instructions.includes('/personal/rule.md'));
});

test('native skill catalog wins and missing public skills are added', async t => {
  const f = fixture(t); f.publish('v1'); f.run();
  const before = process.env.HOME; process.env.HOME = f.home;
  try {
    let transform;
    const cleanup = await fleetSkills.setup({
      plugin: { async list() { return { data: [{ id: 'opencode.config.skill', state: { status: 'active' } }] }; } },
      event: { async *subscribe() {} },
      skill: { transform(callback) { transform = callback; return { async dispose() {} }; } },
    });
    const added = [];
    transform({ get() {}, list() { return []; }, add(skill) { added.push(skill); } });
    assert.equal(added.length, 1);
    assert.match(added[0].path, /skills\/shared\/SKILL.md$/);
    transform({ get() {}, list() { return [{ id: 'renamed', name: 'shared', content: 'PERSONAL' }]; }, add() { assert.fail('must preserve native skill'); } });
    await cleanup();
  } finally { process.env.HOME = before; }
});

test('choose rejects invalid typed config before writing; startup recovers corrupt inputs with exact backups', t => {
  const f = fixture(t); f.publish('v1'); f.run();
  const choicesFile = path.join(f.home, '.config/coding-fleet/choices.json');
  const original = fs.readFileSync(choicesFile);
  const result = spawnSync('node', ['/opt/coding-fleet/cli.mjs', 'choose', 'config', '["model"]', 'set', '42'], { env: { ...process.env, HOME: f.home }, encoding: 'utf8' });
  assert.equal(result.status, 1); assert.deepEqual(fs.readFileSync(choicesFile), original);
  const broken = '{ "model": 42, "secret": "do-not-log"';
  f.put(f.configFile, broken); f.put(choicesFile, '{broken choice');
  const state = start(f.home, f.releases);
  assert.equal(state.config.model, 'fake/v1');
  const summary = JSON.parse(fs.readFileSync(path.join(f.home, '.config/coding-fleet/recovery.json')));
  assert.equal(summary.warning, true); assert.ok(!JSON.stringify(summary).includes('do-not-log'));
  for (const event of summary.events) {
    const backups = fs.readdirSync(event.backup).map(file => fs.readFileSync(path.join(event.backup, file), 'utf8'));
    assert.ok(backups.includes(event.kind === 'personal-config' ? broken : '{broken choice'));
  }
  f.publish('bad', { config: { model: 42 } });
  assert.equal(start(f.home, f.releases).release, 'v1');
  assert.equal(f.config().model, 'fake/v1');
});

test('first boot invalid config and public release recover minimal configuration, keeping personal support files', t => {
  const f = fixture(t); f.put(f.configFile, '{invalid-first-home');
  f.put(path.join(f.home, '.config/opencode/skills/personal/support.bin'), Buffer.from([255, 128]));
  f.publish('bad', { config: { model: 42 } });
  const state = start(f.home, f.releases);
  assert.equal(state.release, null); assert.equal(state.config.model, undefined);
  assert.deepEqual(fs.readFileSync(path.join(f.home, '.config/opencode/skills/personal/support.bin')), Buffer.from([255, 128]));
  assert.ok(fs.existsSync(path.join(f.home, '.config/coding-fleet/recovery.json')));
});

test('public binary files and executable modes survive generation and personal replay', t => {
  const f = fixture(t);
  const skill = { 'SKILL.md': '---\nname: shared\ndescription: modes\n---\n',
    'scripts/run.sh': { base64: Buffer.from('#!/bin/sh\n').toString('base64'), mode: 493 },
    'fixtures/data.bin': { base64: Buffer.from([0, 255, 128]).toString('base64'), mode: 420 } };
  const previousUmask = process.umask(0o077);
  try { f.publish('v1', { skills: { shared: skill } }); f.run(); }
  finally { process.umask(previousUmask); }
  const active = path.join(f.home, '.config/coding-fleet/current/skills/shared');
  assert.equal(fs.statSync(path.join(active, 'scripts/run.sh')).mode & 0o777, 0o755);
  assert.equal(fs.statSync(path.join(active, 'fixtures/data.bin')).mode & 0o777, 0o644);
  assert.equal(fs.statSync(path.join(active, 'SKILL.md')).mode & 0o777, 0o644);
  assert.equal(fs.statSync(path.join(active, 'scripts/run.sh')).mode & 0o7000, 0);
  assert.deepEqual(fs.readFileSync(path.join(active, 'fixtures/data.bin')), Buffer.from([0, 255, 128]));
  fs.chmodSync(path.join(active, 'fixtures/data.bin'), 0o755);
  f.publish('v2', { skills: { shared: skill } });
  const state = f.run();
  assert.equal(state.skillFiles.shared['fixtures/data.bin'].mode, 493);
  assert.equal(fs.statSync(path.join(active, 'fixtures/data.bin')).mode & 0o777, 0o755);
});

test('legacy literal provider API key is absent from materialized release/state while references survive', t => {
  const f = fixture(t);
  f.publish('legacy', { config: { provider: {
    raw: { options: { apiKey: 'legacy-secret', baseURL: 'http://127.0.0.1:9' } },
    envref: { options: { apiKey: '{env:TEAM_KEY}' } },
    fileref: { options: { apiKey: '{file:/home/openchamber/key}' } }
  } } });
  f.run();
  const config = f.config();
  assert.equal(config.provider.raw.options.apiKey, undefined);
  assert.equal(config.provider.envref.options.apiKey, '{env:TEAM_KEY}');
  assert.equal(config.provider.fileref.options.apiKey, '{file:/home/openchamber/key}');
  const managed = path.join(f.home, '.config/coding-fleet/current');
  assert.doesNotMatch(fs.readFileSync(path.join(managed, 'release.json'), 'utf8'), /legacy-secret/);
  assert.doesNotMatch(fs.readFileSync(path.join(managed, 'state.json'), 'utf8'), /legacy-secret/);
});
