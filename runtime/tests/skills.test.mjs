import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { spawnSync, execFile } from 'node:child_process';
import { promisify } from 'node:util';
import http from 'node:http';
import { apply } from '../adapter.mjs';

test('actual pinned debug skill: hook executes before discovery for distinct projects and native skill sources', { timeout: 180000 }, t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'fleet-real-skills-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const home = path.join(root, 'home'), releases = path.join(root, 'releases');
  const put = (file, text) => { fs.mkdirSync(path.dirname(file), { recursive: true }); fs.writeFileSync(file, text); };
  const skill = (name, body) => `---\nname: ${name}\ndescription: test\n---\n${body}\n`;
  put(path.join(releases, 'v1/release.json'), JSON.stringify({ id: 'v1', config: { model: 'fake/custom', small_model: 'fake/small' }, rules: {}, skills: { shared: { 'SKILL.md': skill('shared', 'PUBLIC') }, other: { 'SKILL.md': skill('other', 'OTHER_PUBLIC') } } }));
  put(path.join(releases, 'current'), 'v1');
  apply(home, releases);
  const env = { ...process.env, HOME: home, XDG_CONFIG_HOME: path.join(home, '.config'), XDG_DATA_HOME: path.join(home, '.local/share'), XDG_CACHE_HOME: path.join(home, '.cache'), XDG_STATE_HOME: path.join(home, '.local/state'), OPENCODE_DISABLE_MODELS_FETCH: 'true', OPENCODE_DISABLE_AUTOUPDATE: 'true', OPENCODE_DISABLE_DEFAULT_PLUGINS: 'true' };
  delete env.OPENCODE_CONFIG_DIR; delete env.OPENCODE_CONFIG_CONTENT;
  function debug(dir) {
    fs.mkdirSync(dir, { recursive: true });
    const result = spawnSync('opencode', ['debug', 'skill'], { cwd: dir, env, encoding: 'utf8', timeout: 45000 });
    assert.equal(result.status, 0, `cwd=${dir} error=${result.error} stderr=${result.stderr}`);
    console.log(`debug skill cwd=${dir} exit=${result.status}`);
    return JSON.parse(result.stdout);
  }
  const plain = path.join(root, 'plain');
  assert.match(debug(plain).find(x => x.name === 'shared')?.content ?? '', /PUBLIC/);
  const actualConfig = spawnSync('opencode', ['debug', 'config'], { cwd: plain, env, encoding: 'utf8', timeout: 45000 });
  assert.equal(actualConfig.status, 0, actualConfig.stderr);
  assert.equal(JSON.parse(actualConfig.stdout).model, 'fake/custom');
  assert.equal(JSON.parse(actualConfig.stdout).small_model, 'fake/small');
  for (const source of ['.opencode/skills', '.agents/skills', '.claude/skills']) {
    const project = path.join(root, source.split('/')[0].slice(1));
    put(path.join(project, source, 'unrelated-dir/SKILL.md'), skill('shared', `USER_${source}`));
    const found = debug(project);
    assert.equal(found.filter(x => x.name === 'shared').length, 1);
    assert.match(found.find(x => x.name === 'shared').content, /USER_/);
    assert.match(found.find(x => x.name === 'other').content, /OTHER_PUBLIC/);
  }
  const explicit = path.join(root, 'explicit');
  put(path.join(explicit, 'personal/unrelated/SKILL.md'), skill('shared', 'USER_PATH'));
  put(path.join(explicit, 'opencode.json'), JSON.stringify({ skills: { paths: ['./personal'] } }));
  assert.match(debug(explicit).find(x => x.name === 'shared').content, /USER_PATH/);
  put(path.join(home, '.config/opencode/skills/renamed/SKILL.md'), skill('shared', 'GLOBAL_USER'));
  assert.match(debug(plain).find(x => x.name === 'shared').content, /GLOBAL_USER/);
});

test('real remote index discovery preserves distinct public skills, remote collision wins, malformed personal entries are skipped', { timeout: 180000 }, async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'fleet-remote-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const home = path.join(root, 'home'), releases = path.join(root, 'releases');
  const put = (file, text) => { fs.mkdirSync(path.dirname(file), { recursive: true }); fs.writeFileSync(file, text); };
  const skill = (name, body) => `---\nname: ${name}\ndescription: test\n---\n${body}`;
  put(path.join(releases, 'v1/release.json'), JSON.stringify({ id: 'v1', config: {}, rules: {}, skills: { review: { 'SKILL.md': skill('review', 'PUBLIC_REVIEW') } } }));
  put(path.join(releases, 'current'), 'v1'); apply(home, releases);
  let remoteName = 'distinct'; let remoteVersion = '1'; let failSupport = false; let requests = [];
  const server = http.createServer((req, res) => {
    requests.push(req.url);
    if (req.url === '/index.json') res.end(JSON.stringify({ skills: [{ name: remoteName, version: remoteVersion, files: ['SKILL.md', 'scripts/helper.txt'] }] }));
    else if (req.url.endsWith('/SKILL.md')) res.end(skill(remoteName, `REMOTE_USER_${remoteVersion}`));
    else if (req.url.endsWith('/scripts/helper.txt')) { res.statusCode = failSupport ? 503 : 200; res.end('supporting content'); }
    else { res.statusCode = 404; res.end(); }
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => server.close());
  const env = { ...process.env, HOME: home, XDG_CONFIG_HOME: `${home}/.config`, XDG_DATA_HOME: `${home}/.local/share`, XDG_CACHE_HOME: `${home}/.cache`, XDG_STATE_HOME: `${home}/.local/state`, OPENCODE_DISABLE_MODELS_FETCH: 'true', OPENCODE_DISABLE_DEFAULT_PLUGINS: 'true' };
  delete env.OPENCODE_CONFIG_DIR; delete env.OPENCODE_CONFIG_CONTENT;
  const project = path.join(root, 'project');
  put(path.join(project, 'opencode.json'), JSON.stringify({ skills: { urls: [`http://127.0.0.1:${server.address().port}`] } }));
  async function debug() {
    const result = await promisify(execFile)('opencode', ['debug', 'skill'], { cwd: project, env, timeout: 45000 });
    console.log(`remote debug skill cwd=${project} exit=0 name=${remoteName}`);
    return JSON.parse(result.stdout);
  }
  let list = await debug();
  assert.match(list.find(x => x.name === 'review').content, /PUBLIC_REVIEW/);
  assert.match(list.find(x => x.name === 'distinct').content, /REMOTE_USER/);
  assert.equal(requests.filter(x => x === '/index.json').length, 1, 'native discovery must not redownload the index');
  remoteName = 'review'; requests = [];
  list = await debug();
  assert.equal(list.filter(x => x.name === 'review').length, 1);
  assert.match(list.find(x => x.name === 'review').content, /REMOTE_USER/);
  assert.equal(requests.filter(x => x === '/index.json').length, 1);
  remoteVersion = '2'; failSupport = true;
  list = await debug();
  assert.match(list.find(x => x.name === 'review').content, /REMOTE_USER_1/);
  failSupport = false;
  list = await debug();
  assert.match(list.find(x => x.name === 'review').content, /REMOTE_USER_2/);
  const malformed = path.join(project, '.agents/skills/broken/SKILL.md');
  put(malformed, '---\nname: [\n---\nCORRUPT_PERSONAL');
  fs.symlinkSync('/nonexistent-fleet-target', path.join(project, '.agents/skills/dangling'));
  put(path.join(project, 'opencode.json'), JSON.stringify({ skills: { urls: ['http://127.0.0.1:9/unavailable'] } }));
  list = await debug();
  assert.match(list.find(x => x.name === 'review').content, /PUBLIC_REVIEW/);
  assert.match(fs.readFileSync(malformed, 'utf8'), /CORRUPT_PERSONAL/);
  assert.ok(fs.lstatSync(path.join(project, '.agents/skills/dangling')).isSymbolicLink());
});
