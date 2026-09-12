import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { atomic, check, object, readJSON, safeID, stringify, write, syncDir } from './lib.mjs';

const digest = value => crypto.createHash('sha256').update(JSON.stringify(value)).digest('hex');

export function mergeAuthDefaults(home = process.env.HOME, defaultsDir = '/platform/credentials', failpoint) {
  const dataDir = path.join(home, '.local/share/opencode');
  const fleetDir = path.join(home, '.config/coding-fleet');
  fs.mkdirSync(dataDir, { recursive: true, mode: 0o700 });
  fs.mkdirSync(fleetDir, { recursive: true, mode: 0o700 });
  const authFile = path.join(dataDir, 'auth.json');
  const stateFile = path.join(fleetDir, 'platform-auth.json');
  const journalFile = path.join(fleetDir, 'platform-auth-journal.json');

  if (fs.existsSync(journalFile)) {
    const journal = readJSON(journalFile);
    for (const item of journal.backups) {
      check([authFile, stateFile].includes(item.target) && path.dirname(item.backup) === fleetDir, 'Invalid auth recovery journal');
      if (!journal.committed) {
        if (item.existed) atomic(item.target, fs.readFileSync(item.backup));
        else if (fs.existsSync(item.target)) fs.unlinkSync(item.target);
      }
      if (fs.existsSync(item.backup)) fs.unlinkSync(item.backup);
    }
    fs.unlinkSync(journalFile); syncDir(fleetDir);
  }

  const defaultsFile = path.join(defaultsDir, 'defaults.json');
  if (!fs.existsSync(defaultsFile)) return { available: false, revision: null, managed: 0 };
  let defaults;
  try {
    check(fs.statSync(defaultsFile).isFile() && fs.statSync(defaultsFile).size <= 1024 * 1024, 'Invalid defaults file');
    defaults = readJSON(defaultsFile);
    check(Number.isSafeInteger(defaults.revision) && defaults.revision >= 0 && object(defaults.providers), 'Invalid defaults document');
    for (const [provider, auth] of Object.entries(defaults.providers)) {
      safeID(provider); check(object(auth) && auth.type === 'api' && typeof auth.key === 'string' && auth.key.length > 0 && auth.key.length <= 65536 && Object.keys(auth).length === 2, 'Invalid API default');
    }
  } catch {
    console.warn('[coding-fleet credentials] defaults unavailable or invalid; personal auth unchanged');
    return { available: false, revision: null, managed: 0, warning: true };
  }

  let auth = {};
  try { if (fs.existsSync(authFile)) auth = readJSON(authFile); check(object(auth), 'Invalid auth document'); }
  catch {
    console.warn('[coding-fleet credentials] personal auth is invalid; file preserved unchanged');
    return { available: true, revision: defaults.revision, managed: 0, warning: true };
  }
  let state = { version: 1, revision: null, providers: {} };
  try {
    if (fs.existsSync(stateFile)) state = readJSON(stateFile);
    check(state.version === 1 && object(state.providers), 'Invalid auth ownership state');
    for (const [provider, item] of Object.entries(state.providers)) {
      safeID(provider); check(object(item) && ['owned', 'personal', 'optout'].includes(item.status), 'Invalid auth ownership entry');
      check(item.status !== 'owned' || (typeof item.hash === 'string' && /^[a-f0-9]{64}$/.test(item.hash)), 'Invalid auth ownership hash');
    }
  }
  catch {
    console.warn('[coding-fleet credentials] ownership state is invalid; personal auth unchanged');
    return { available: true, revision: defaults.revision, managed: 0, warning: true };
  }

  const nextAuth = structuredClone(auth), nextState = structuredClone(state);
  for (const provider of new Set([...Object.keys(defaults.providers), ...Object.keys(state.providers)])) {
    const current = auth[provider], owned = state.providers[provider], desired = defaults.providers[provider];
    const stillOwned = owned?.status === 'owned' && current !== undefined && digest(current) === owned.hash;
    if (owned?.status === 'owned' && !stillOwned) nextState.providers[provider] = { status: 'optout' };
    if (!desired) {
      if (stillOwned) { delete nextAuth[provider]; delete nextState.providers[provider]; }
      continue;
    }
    if (stillOwned) {
      nextAuth[provider] = desired;
      nextState.providers[provider] = { status: 'owned', hash: digest(desired) };
    } else if (!owned && current === undefined) {
      nextAuth[provider] = desired;
      nextState.providers[provider] = { status: 'owned', hash: digest(desired) };
    } else if (!owned && current !== undefined) {
      nextState.providers[provider] = { status: 'personal' };
    }
  }
  nextState.revision = defaults.revision;
  if (JSON.stringify(nextAuth) !== JSON.stringify(auth) || JSON.stringify(nextState) !== JSON.stringify(state)) {
    const backups = [authFile, stateFile].map(target => {
      const backup = path.join(fleetDir, `.platform-auth-backup-${crypto.randomUUID()}`);
      const existed = fs.existsSync(target);
      if (existed) write(backup, fs.readFileSync(target));
      return { target, backup, existed };
    });
    atomic(journalFile, stringify({ version: 1, backups }));
    atomic(authFile, stringify(nextAuth));
    if (failpoint === 'after-auth') throw new Error('Injected auth transaction interruption');
    atomic(stateFile, stringify(nextState));
    atomic(journalFile, stringify({ version: 1, committed: true, backups }));
    for (const item of backups) if (item.existed) fs.unlinkSync(item.backup);
    fs.unlinkSync(journalFile); syncDir(fleetDir);
  }
  return { available: true, revision: defaults.revision,
    managed: Object.values(nextState.providers).filter(item => item.status === 'owned').length };
}
