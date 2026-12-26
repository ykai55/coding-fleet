import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { isDeepStrictEqual as equal } from 'node:util';
import { object, check, safeID, readJSON, validateConfig, validateRelease, validateSkill, sanitizeProviderApiKeys, fileBytes, atomic, write, link, stringify, tree, syncDir, directory } from './lib.mjs';

export const plugin = 'file:///opt/coding-fleet';
function changes(before, after, keys = []) {
  if (equal(before, after)) return [];
  if (!object(before) || !object(after)) return [{ path: keys, mode: after === undefined ? 'remove' : 'set', ...(after === undefined ? {} : { value: after }) }];
  return [...new Set([...Object.keys(before), ...Object.keys(after)])].flatMap(key => changes(before[key], after[key], [...keys, key]));
}
function patch(config, operation) {
  let obj = config;
  for (const key of operation.path.slice(0, -1)) obj = obj[key] = object(obj[key]) ? obj[key] : {};
  if (operation.mode === 'remove') delete obj[operation.path.at(-1)];
  else obj[operation.path.at(-1)] = structuredClone(operation.value);
}
export function validateChoices(choices) {
  check(choices.version === 1 && Array.isArray(choices.config) && object(choices.rules) && object(choices.skills), 'Invalid choices shape');
  const paths = new Set();
  for (const entry of choices.config) {
    check(Array.isArray(entry.path) && entry.path.length && entry.path.every(x => typeof x === 'string' && !['__proto__', 'constructor', 'prototype'].includes(x)), 'Invalid choice path');
    check(['follow', 'set', 'remove'].includes(entry.mode) && (entry.mode !== 'set' || 'value' in entry), 'Invalid config choice');
    const key = JSON.stringify(entry.path);
    check(!paths.has(key), 'Duplicate config choice path'); paths.add(key);
  }
  for (const [id, entry] of Object.entries(choices.rules)) {
    safeID(id); check(['follow', 'disabled', 'replace'].includes(entry.mode), 'Invalid rule choice');
    if (entry.mode === 'replace') check(typeof entry.body === 'string', 'Replacement body required');
  }
  for (const [name, entry] of Object.entries(choices.skills)) {
    safeID(name); check(['follow', 'disabled', 'replace'].includes(entry.mode), 'Invalid skill choice');
    if (entry.mode === 'replace') validateSkill(name, entry.files);
  }
}
export const emptyChoices = () => ({ version: 1, config: [], rules: {}, skills: {} });

export function validateChoiceCandidate(choices, config, defaults = {}) {
  validateChoices(choices);
  const candidate = structuredClone(config);
  for (const entry of choices.config) {
    if (entry.mode !== 'follow') patch(candidate, entry);
    else {
      let value = defaults;
      for (const key of entry.path) value = object(value) ? value[key] : undefined;
      patch(candidate, { path: entry.path, mode: value === undefined ? 'remove' : 'set', value });
    }
  }
  validateConfig(candidate);
}

// Entry-point recovery preserves original bytes and publishes a new validated
// generation. Strict apply remains useful for validation and fault-injection.
export function start(home = process.env.HOME, releases = '/platform/releases') {
  const root = path.join(home, '.config/coding-fleet');
  const events = [];
  const recover = (kind, files, fallback) => {
    const id = crypto.randomUUID();
    const backup = path.join(root, 'recovery', id);
    directory(backup);
    for (let i = 0; i < files.length; i++) {
      if (!fs.existsSync(files[i]) || !fs.statSync(files[i]).isFile()) continue;
      write(path.join(backup, `${i}-${path.basename(files[i])}`), fs.readFileSync(files[i]));
    }
    syncDir(path.dirname(backup));
    events.push({ kind, backup, time: new Date().toISOString() });
    atomic(path.join(root, 'recovery.json'), stringify({ warning: true, events, message: 'Invalid input backed up; validated configuration restored. Use fleet-config status and the terminal to repair.' }));
    console.warn(`[coding-fleet recovery] ${kind}; original files preserved in ${backup}`);
    if (kind === 'choices') atomic(path.join(root, 'choices.json'), stringify(fallback));
  };
  const state = apply(home, releases, undefined, recover);
  if (events.length) atomic(path.join(root, 'recovery.json'), stringify({ warning: true, applied_release: state.release, events, message: 'Recovered configuration is active. Original inputs remain in recovery backups.' }));
  return state;
}

export function apply(home = process.env.HOME, releases = '/platform/releases', failpoint, recover) {
  const root = path.join(home, '.config/coding-fleet');
  const configDir = path.join(home, '.config/opencode');
  directory(root); directory(configDir);
  directory(path.join(root, 'generations')); directory(path.join(root, 'imports'));
  const current = path.join(root, 'current');
  const currentStat = fs.lstatSync(current, { throwIfNoEntry: false });
  if (currentStat) {
    check(currentStat.isSymbolicLink() && /^generations\/[a-f0-9-]{36}$/.test(fs.readlinkSync(current)), 'Invalid generation pointer');
    check(fs.existsSync(path.join(current, 'state.json')), 'Incomplete active generation');
    directory(path.resolve(root, fs.readlinkSync(current)));
  }
  const stateAlias = path.join(root, 'state.json');
  const aliasStat = fs.lstatSync(stateAlias, { throwIfNoEntry: false });
  if (aliasStat) check(aliasStat.isSymbolicLink() && fs.readlinkSync(stateAlias) === 'current/state.json', 'Unexpected state file; explicit migration required');
  const canonical = path.join(configDir, 'opencode.json');
  const canonicalTarget = '../coding-fleet/current/opencode.json';
  const journal = path.join(root, 'migration.json');
  // A crash between renaming an imported file and installing its symlink is
  // recovered before any input is inspected. The old bytes are never deleted.
  if (fs.existsSync(journal)) {
    const pending = readJSON(journal);
    check(path.dirname(pending.source) === configDir && path.dirname(pending.backup) === path.join(root, 'imports'), 'Invalid migration journal');
    if (fs.existsSync(pending.backup)) {
      const committed = fs.existsSync(current) && fs.readlinkSync(current) === `generations/${pending.generation}`;
      if (committed) {
        if (!fs.existsSync(canonical)) link(canonical, canonicalTarget);
      } else {
        if (fs.lstatSync(canonical, { throwIfNoEntry: false })?.isSymbolicLink() && fs.readlinkSync(canonical) === canonicalTarget) fs.unlinkSync(canonical);
        check(!fs.existsSync(pending.source), 'Migration source changed during recovery');
        fs.renameSync(pending.backup, pending.source);
      }
    }
    fs.unlinkSync(journal); syncDir(root);
  }
  const candidates = ['config', 'config.json', 'opencode.json', 'opencode.jsonc'].map(f => path.join(configDir, f))
    .filter(f => fs.existsSync(f));
  check(candidates.length <= 1, 'Multiple global configs: consolidate config.json/opencode.json/opencode.jsonc manually; files preserved');
  check(!candidates[0]?.endsWith('/config'), 'Legacy TOML config needs explicit migration to one JSON/JSONC file');
  const source = candidates[0];
  if (source && fs.lstatSync(source).isSymbolicLink()) check(source === canonical && fs.readlinkSync(source) === canonicalTarget, 'Unexpected global config symlink');
  const previous = fs.existsSync(path.join(current, 'state.json')) ? readJSON(path.join(current, 'state.json')) : undefined;
  if (previous) {
    check(previous.version === 1, 'Unsupported state version');
    // The history can contain successive operations on the same path.
    for (const entry of previous.overrides) validateChoices({ version: 1, config: [entry], rules: {}, skills: {} });
    validateChoices({ version: 1, config: [], rules: previous.rules, skills: previous.skills });
    for (const id of Object.keys(previous.ruleBodies)) safeID(id);
    for (const name of Object.keys(previous.skillFiles)) safeID(name);
  }
  const choicesFile = path.join(root, 'choices.json');
  let user;
  try { user = source ? readJSON(source) : {}; validateConfig(user); }
  catch (error) {
    if (!recover) throw error;
    recover('personal-config', source ? [source] : [], previous?.config ?? {});
    user = structuredClone(previous?.config ?? {});
  }
  let choices;
  try {
    choices = fs.existsSync(choicesFile) ? readJSON(choicesFile) : emptyChoices();
    validateChoiceCandidate(choices, user);
  } catch (error) {
    if (!recover) throw error;
    choices = previous?.choices ?? emptyChoices();
    recover('choices', [choicesFile], choices);
  }
  const rulePath = id => path.join(current, 'rules', `${id}.md`);
  const strip = value => {
    const copy = structuredClone(value);
    if (copy.plugin) { copy.plugin = copy.plugin.filter(x => x !== plugin && x !== 'file:///opt/coding-fleet/skills-plugin.mjs'); if (!copy.plugin.length) delete copy.plugin; }
    if (copy.plugins) { copy.plugins = copy.plugins.filter(x => x !== plugin); if (!copy.plugins.length) delete copy.plugins; }
    if (copy.instructions) {
      copy.instructions = copy.instructions.filter(x => !x.startsWith(path.join(current, 'rules') + '/'));
      if (!copy.instructions.length) delete copy.instructions;
    }
    return copy;
  };
  let overrides = previous?.overrides ?? [];
  const rules = previous?.rules ?? {};
  const skills = previous?.skills ?? {};
  if (previous) {
    overrides.push(...changes(strip(previous.config), strip(user)));
    for (const [id, body] of Object.entries(previous.ruleBodies)) {
      const file = rulePath(id);
      if (!(user.instructions ?? []).includes(file) || !fs.existsSync(file)) rules[id] = { mode: 'disabled' };
      else if (fs.readFileSync(file, 'utf8') !== body) rules[id] = { mode: 'replace', body: fs.readFileSync(file, 'utf8') };
    }
    for (const [name, files] of Object.entries(previous.skillFiles)) {
      try {
        const edited = tree(path.join(current, 'skills', name));
        if (!edited['SKILL.md']) skills[name] = { mode: 'disabled' };
        else if (!equal(edited, files)) { validateSkill(name, edited); skills[name] = { mode: 'replace', files: edited }; }
      } catch (error) {
        if (!recover) throw error;
        recover('personal-managed-skill', [path.join(current, 'skills', name, 'SKILL.md')], null);
        skills[name] = { mode: 'replace', files };
      }
    }
  } else {
    overrides = changes({}, strip(user));
  }
  // Choices are requests, acknowledged in the committed state. Reapplying an
  // old 'follow' request must not erase a subsequent ordinary UI edit.
  for (const entry of choices.config) {
    const before = previous?.choices?.config?.find(x => equal(x.path, entry.path));
    if (!equal(before, entry)) overrides.push(entry);
  }
  for (const [id, entry] of Object.entries(choices.rules)) if (!equal(previous?.choices?.rules?.[id], entry)) rules[id] = entry;
  for (const [name, entry] of Object.entries(choices.skills)) if (!equal(previous?.choices?.skills?.[name], entry)) skills[name] = entry;
  let release = { id: null, config: {}, rules: {}, skills: {} };
  const marker = path.join(releases, 'current');
  let releaseFile;
  try { if (fs.existsSync(marker)) {
    const id = safeID(fs.readFileSync(marker, 'utf8').trim());
    const file = path.join(releases, id, 'release.json');
    releaseFile = file;
    check(fs.statSync(file).size <= 32 * 1024 * 1024, 'Release exceeds 32 MiB');
    release = JSON.parse(fs.readFileSync(file, 'utf8'));
    validateRelease(release, id);
  } } catch (error) {
    if (!recover) throw error;
    recover('public-release', [marker, ...(releaseFile ? [releaseFile] : [])], null);
    if (previous) {
      release = readJSON(path.join(current, 'release.json'));
      if (release.id !== null) validateRelease(release, release.id);
    }
    else release = { id: null, config: {}, rules: {}, skills: {} };
  }
  release.config = sanitizeProviderApiKeys(release.config);
  const config = structuredClone(release.config);
  for (const entry of overrides) {
    if (entry.mode !== 'follow') patch(config, entry);
    else {
      let value = release.config;
      for (const key of entry.path) value = object(value) ? value[key] : undefined;
      patch(config, { path: entry.path, mode: value === undefined ? 'remove' : 'set', value });
    }
  }
  config.$schema ??= 'https://opencode.ai/config.json';
  const pluginField = config.plugins ? 'plugins' : 'plugin';
  config[pluginField] = [...new Set([...(config[pluginField] ?? []), plugin])];
  const ruleBodies = {};
  for (const id of new Set([...Object.keys(release.rules), ...Object.keys(rules)])) {
    if (rules[id]?.mode === 'disabled') continue;
    const body = rules[id]?.mode === 'replace' ? rules[id].body : release.rules[id];
    if (body !== undefined) ruleBodies[id] = body;
  }
  config.instructions = [...new Set([...(config.instructions ?? []), ...Object.keys(ruleBodies).map(rulePath)])];
  const skillFiles = {};
  for (const name of new Set([...Object.keys(release.skills), ...Object.keys(skills)])) {
    if (skills[name]?.mode === 'disabled') continue;
    const files = skills[name]?.mode === 'replace' ? skills[name].files : release.skills[name];
    if (files) { validateSkill(name, files); skillFiles[name] = files; }
  }
  validateConfig(config);
  const id = crypto.randomUUID();
  const generation = path.join(root, 'generations', id);
  fs.mkdirSync(path.join(generation, 'skills'), { recursive: true, mode: 0o700 });
  fs.mkdirSync(path.join(generation, 'rules'), { mode: 0o700 });
  write(path.join(generation, 'release.json'), stringify(release));
  write(path.join(generation, 'opencode.json'), stringify(config));
  for (const [name, files] of Object.entries(skillFiles)) for (const [file, body] of Object.entries(files)) {
    write(path.join(generation, 'skills', name, file), fileBytes(body), object(body) && body.mode === 493 ? 0o755 : 0o644);
  }
  for (const [name, body] of Object.entries(ruleBodies)) write(path.join(generation, 'rules', name + '.md'), body);
  const state = { version: 1, generation: id, previous: previous?.generation ?? null, release: release.id, applied_release: release.id, overrides, rules, skills, choices, config, ruleBodies, skillFiles };
  write(path.join(generation, 'state.json'), stringify(state));
  // fsync every directory, including newly created intermediate supporting-file
  // directories, before publishing their parent generation pointer.
  function syncGeneration(dir) {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) if (entry.isDirectory()) syncGeneration(path.join(dir, entry.name));
    syncDir(dir);
  }
  syncGeneration(generation); syncDir(path.dirname(generation));
  if (failpoint === 'before-commit') throw new Error('Injected pre-commit failure');
  // Preserve exact import/UI atomic-replacement bytes before restoring the
  // canonical symlink. Startup runs before application writers exist.
  if (source && !fs.lstatSync(source).isSymbolicLink()) {
    const backup = path.join(root, 'imports', `${id}-${path.basename(source)}`);
    fs.mkdirSync(path.dirname(backup), { recursive: true, mode: 0o700 });
    atomic(journal, stringify({ source, backup, generation: id }));
    fs.renameSync(source, backup); syncDir(configDir); syncDir(path.dirname(backup));
    if (failpoint === 'after-import') throw new Error('Injected migration interruption');
  }
  if (!fs.existsSync(canonical)) link(canonical, canonicalTarget);
  const stateLink = path.join(root, 'state.json');
  if (!fs.existsSync(stateLink)) link(stateLink, 'current/state.json');
  // One rename publishes config, state, rules and all skill supporting files.
  link(current, `generations/${id}`);
  if (fs.existsSync(journal)) { fs.unlinkSync(journal); syncDir(root); }
  if (!fs.existsSync(choicesFile)) atomic(choicesFile, stringify(choices));
  return state;
}

export function rollback(home = process.env.HOME) {
  const root = path.join(home, '.config/coding-fleet');
  const state = readJSON(path.join(root, 'state.json'));
  check(state.previous, 'No previous generation');
  safeID(state.previous);
  check(fs.existsSync(path.join(root, 'generations', state.previous, 'state.json')), 'Previous generation missing');
  link(path.join(root, 'current'), `generations/${state.previous}`);
}
