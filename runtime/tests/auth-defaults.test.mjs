import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { mergeAuthDefaults } from '../auth-defaults.mjs';

function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'fleet-auth-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const home = path.join(root, 'home'), defaults = path.join(root, 'defaults');
  const authFile = path.join(home, '.local/share/opencode/auth.json');
  const put = (file, value) => { fs.mkdirSync(path.dirname(file), { recursive: true }); fs.writeFileSync(file, JSON.stringify(value)); };
  const publish = (revision, providers) => put(path.join(defaults, 'defaults.json'), { revision, providers });
  const auth = () => JSON.parse(fs.readFileSync(authFile));
  const state = () => JSON.parse(fs.readFileSync(path.join(home, '.config/coding-fleet/platform-auth.json')));
  return { home, defaults, authFile, put, publish, auth, state, merge: () => mergeAuthDefaults(home, defaults) };
}

test('platform API defaults rotate/remove only owned entries and state contains no secrets', t => {
  const f = fixture(t); f.publish(1, { openai: { type: 'api', key: 'platform-one' } }); f.merge();
  assert.equal(f.auth().openai.key, 'platform-one');
  assert.ok(!JSON.stringify(f.state()).includes('platform-one'));
  f.publish(2, { openai: { type: 'api', key: 'platform-two' } }); f.merge();
  assert.equal(f.auth().openai.key, 'platform-two');
  f.publish(3, {}); f.merge(); assert.equal(f.auth().openai, undefined);
});

test('existing personal API and OAuth win; edits and deletions opt out of rotations', t => {
  const f = fixture(t);
  f.put(f.authFile, { openai: { type: 'api', key: 'personal' }, github: { type: 'oauth', refresh: 'r', access: 'a', expires: 1 } });
  f.publish(1, { openai: { type: 'api', key: 'platform' }, github: { type: 'api', key: 'wrong' }, fresh: { type: 'api', key: 'first' } }); f.merge();
  assert.equal(f.auth().openai.key, 'personal'); assert.equal(f.auth().github.type, 'oauth');
  const edited = f.auth(); edited.fresh = { type: 'api', key: 'user-change' }; f.put(f.authFile, edited);
  f.publish(2, { fresh: { type: 'api', key: 'rotated' } }); f.merge();
  assert.equal(f.auth().fresh.key, 'user-change'); assert.equal(f.auth().openai.key, 'personal');
  const deleted = f.auth(); delete deleted.fresh; f.put(f.authFile, deleted);
  f.publish(3, { fresh: { type: 'api', key: 'again' } }); f.merge();
  assert.equal(f.auth().fresh, undefined); assert.equal(f.state().providers.fresh.status, 'optout');
});

test('missing/invalid defaults and invalid personal auth boot without destructive writes', t => {
  const f = fixture(t); assert.equal(f.merge().available, false);
  fs.mkdirSync(path.dirname(f.authFile), { recursive: true }); fs.writeFileSync(f.authFile, '{broken-secret');
  f.publish(1, { openai: { type: 'api', key: 'platform' } });
  assert.equal(f.merge().warning, true); assert.equal(fs.readFileSync(f.authFile, 'utf8'), '{broken-secret');
});

test('interrupted auth transaction rolls back exact prior files before a missing-mount boot', t => {
  const f = fixture(t); f.publish(1, { openai: { type: 'api', key: 'first' } }); f.merge();
  const beforeAuth = fs.readFileSync(f.authFile);
  const beforeState = fs.readFileSync(path.join(f.home, '.config/coding-fleet/platform-auth.json'));
  f.publish(2, { openai: { type: 'api', key: 'second' } });
  assert.throws(() => mergeAuthDefaults(f.home, f.defaults, 'after-auth'), /Injected/);
  fs.unlinkSync(path.join(f.defaults, 'defaults.json'));
  assert.equal(f.merge().available, false);
  assert.deepEqual(fs.readFileSync(f.authFile), beforeAuth);
  assert.deepEqual(fs.readFileSync(path.join(f.home, '.config/coding-fleet/platform-auth.json')), beforeState);
});

test('real OpenCode auth list consumes merged native auth without exposing key', { timeout: 45000 }, t => {
  const f = fixture(t); f.publish(1, { fixture: { type: 'api', key: 'not-a-real-key' } }); f.merge();
  const result = spawnSync('opencode', ['auth', 'list'], { env: { ...process.env, HOME: f.home }, encoding: 'utf8', timeout: 30000 });
  assert.equal(result.status, 0, result.stderr); assert.match(result.stdout, /fixture/); assert.doesNotMatch(result.stdout + result.stderr, /not-a-real-key/);
});
