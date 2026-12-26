import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { spawn } from 'node:child_process';
import { setTimeout as delay } from 'node:timers/promises';
import http from 'node:http';
import { apply } from '../adapter.mjs';

test('V2 native skill catalog preserves local and remote personal collisions', { timeout: 240000 }, async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'fleet-v2-skills-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const home = path.join(root, 'home'), releases = path.join(root, 'releases');
  const put = (file, text) => { fs.mkdirSync(path.dirname(file), { recursive: true }); fs.writeFileSync(file, text); };
  const skill = (name, body) => `---\nname: ${name}\ndescription: test\n---\n${body}\n`;
  put(path.join(releases, 'v1/release.json'), JSON.stringify({ id: 'v1', config: {}, rules: {}, skills: {
    shared: { 'SKILL.md': skill('shared', 'PUBLIC') }, other: { 'SKILL.md': skill('other', 'OTHER_PUBLIC') },
  } }));
  put(path.join(releases, 'current'), 'v1');
  apply(home, releases);
  const env = { ...process.env, HOME: home, XDG_CONFIG_HOME: `${home}/.config`, XDG_DATA_HOME: `${home}/.local/share`, XDG_CACHE_HOME: `${home}/.cache`, XDG_STATE_HOME: `${home}/.local/state`, OPENCODE_DISABLE_MODELS_FETCH: 'true' };
  delete env.OPENCODE_CONFIG_DIR; delete env.OPENCODE_CONFIG_CONTENT;
  env.OPENCODE_PASSWORD = 'disposable-skill-test';
  const child = spawn('opencode', ['serve', '--stdio', '--port', '0'], { env, cwd: root });
  t.after(() => child.kill());
  let output = '';
  child.stdout.on('data', chunk => { output += chunk; });
  child.stderr.on('data', () => {});
  let origin;
  for (let i = 0; i < 100; i++) {
    origin = /\{"url":"([^"]+)"\}/.exec(output)?.[1];
    if (origin) break;
    await delay(100);
  }
  assert.ok(origin, output);
  async function list(directory) {
    fs.mkdirSync(directory, { recursive: true });
    let skills;
    for (let i = 0; i < 100; i++) {
      const response = await fetch(`${origin}/api/skill?location[directory]=${encodeURIComponent(directory)}`, {
        headers: { Authorization: `Basic ${Buffer.from('opencode:disposable-skill-test').toString('base64')}` },
      });
      assert.equal(response.status, 200);
      skills = (await response.json()).data;
      if (skills.some(skill => skill.id === 'other')) return skills;
      await delay(100);
    }
    return skills;
  }
  const initial = await list(path.join(root, 'plain'));
  assert.match(initial.find(x => x.id === 'shared')?.content ?? '', /PUBLIC/, JSON.stringify(initial.map(skill => skill.id)));
  for (const source of ['.opencode/skills', '.agents/skills']) {
    const directory = path.join(root, source.split('/')[0].slice(1));
    put(path.join(directory, source, 'unrelated-dir/SKILL.md'), skill('shared', 'PERSONAL'));
    const found = await list(directory);
    assert.equal(found.filter(x => x.name === 'shared').length, 1);
    assert.match(found.find(x => x.name === 'shared').content, /PERSONAL/);
    assert.match(found.find(x => x.id === 'other').content, /OTHER_PUBLIC/);
  }
  const explicit = path.join(root, 'explicit');
  put(path.join(explicit, 'personal/unrelated/SKILL.md'), skill('shared', 'PERSONAL_PATH'));
  put(path.join(explicit, 'opencode.json'), JSON.stringify({ skills: ['./personal'] }));
  assert.match((await list(explicit)).find(x => x.name === 'shared').content, /PERSONAL_PATH/);
  const server = http.createServer((req, res) => {
    if (req.url === '/index.json') res.end(JSON.stringify({ skills: [{ name: 'shared', files: ['SKILL.md'] }] }));
    else if (req.url === '/shared/SKILL.md') res.end(skill('shared', 'PERSONAL_REMOTE'));
    else { res.statusCode = 404; res.end(); }
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => server.close());
  const remote = path.join(root, 'remote');
  put(path.join(remote, 'opencode.json'), JSON.stringify({ skills: [`http://127.0.0.1:${server.address().port}`] }));
  assert.match((await list(remote)).find(x => x.id === 'shared').content, /PERSONAL_REMOTE/);
});
