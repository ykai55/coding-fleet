import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { parse } from 'jsonc-parser';
import YAML from 'yaml';
import Ajv from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';

export const object = x => x !== null && typeof x === 'object' && !Array.isArray(x);
export function check(value, message) { if (!value) throw new Error(message); }
export function safeID(id) { check(typeof id === 'string' && /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$/.test(id), 'Invalid identifier'); return id; }
export function safePath(file) {
  check(typeof file === 'string' && file === file.normalize('NFC') && Buffer.byteLength(file) <= 1024 && !file.includes('\\') &&
    !/^[a-zA-Z]:\//.test(file) && file.split('/').every(x => x && x !== '.' && x !== '..' && ![...x].some(c => c.codePointAt(0) < 32 || c.codePointAt(0) === 127)), 'Unsafe relative path');
  return file;
}
export function safeObject(value) {
  if (!value || typeof value !== 'object') return;
  for (const [key, child] of Object.entries(value)) {
    check(!['__proto__', 'constructor', 'prototype'].includes(key), 'Unsafe object key');
    safeObject(child);
  }
}
export function jsonc(text) {
  const errors = [];
  const result = parse(text, errors, { allowTrailingComma: true });
  check(errors.length === 0 && object(result), 'Invalid JSON/JSONC object');
  safeObject(result);
  return result;
}
export const readJSON = file => jsonc(fs.readFileSync(file, 'utf8'));
export function skillName(text) {
  const match = /^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/.exec(text);
  check(match, 'SKILL.md requires YAML frontmatter');
  const data = YAML.parse(match[1], { uniqueKeys: true, maxAliasCount: 0 });
  check(object(data) && typeof data.name === 'string' && (data.description === undefined || typeof data.description === 'string'), 'Invalid skill frontmatter');
  return safeID(data.name);
}
export function fileBytes(body) {
  if (typeof body === 'string') return Buffer.from(body);
  check(object(body) && typeof body.base64 === 'string' && [undefined, 420, 493].includes(body.mode), 'Invalid skill file');
  const bytes = Buffer.from(body.base64, 'base64');
  check(bytes.toString('base64') === body.base64, 'Invalid skill file');
  return bytes;
}
export function validateSkill(name, files, strictModes = false) {
  check(typeof name === 'string' && name.length <= 64 && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(name), 'Invalid skill name');
  check(object(files) && files['SKILL.md'] !== undefined && Object.keys(files).length <= 512, 'Skill requires SKILL.md');
  let total = 0;
  for (const [file, body] of Object.entries(files)) {
    safePath(file);
    if (strictModes && object(body)) check([420, 493].includes(body.mode), 'Extended skill files require mode');
    const bytes = fileBytes(body); check(bytes.length <= 4 * 1024 * 1024, 'Skill file exceeds 4 MiB'); total += bytes.length;
    check(file === 'SKILL.md' || path.basename(file) !== 'SKILL.md', 'Nested skill definitions are not supported');
    const parts = file.split('/'); check(!parts.slice(1).some((_, i) => Object.hasOwn(files, parts.slice(0, i + 1).join('/'))), 'Skill file/directory conflict');
  }
  check(total <= 16 * 1024 * 1024, 'Skill exceeds 16 MiB');
  let skillText;
  try { skillText = new TextDecoder('utf-8', { fatal: true }).decode(fileBytes(files['SKILL.md'])); }
  catch { throw new Error('SKILL.md must be UTF-8 text'); }
  check(skillName(skillText) === name, 'Skill name must match release key');
  return total;
}
const ajv = new Ajv({ strict: false, allErrors: true });
addFormats(ajv);
// The editor schema's live model enum is completion metadata. Native OpenCode
// accepts custom provider/model strings, including env substitutions.
ajv.addSchema({ $defs: { Model: { type: 'string' } } }, 'https://models.dev/model-schema.json');
const validate = ajv.compile(JSON.parse(fs.readFileSync(new URL('./config.schema.json', import.meta.url))));
export function validateConfig(config) {
  safeObject(config);
  check(validate(config), `Invalid OpenCode configuration: ${ajv.errorsText(validate.errors)}`);
}
export function sanitizeProviderApiKeys(config) {
  const result = structuredClone(config);
  for (const [field, settings] of [['provider', 'options'], ['providers', 'settings']]) {
    if (!object(result[field])) continue;
    for (const provider of Object.values(result[field])) {
      if (!object(provider) || !object(provider[settings]) || !Object.hasOwn(provider[settings], 'apiKey')) continue;
      const value = provider[settings].apiKey;
      if (typeof value === 'string' && /^\{(?:env|file):[^{}]+\}$/.test(value)) continue;
      delete provider[settings].apiKey;
    }
  }
  return result;
}
export function validateRelease(release, id) {
  check(object(release) && release.id === id, 'Release id mismatch');
  safeObject(release);
  validateConfig(release.config);
  check(object(release.rules) && object(release.skills), 'Release rules/skills must be objects');
  for (const [name, body] of Object.entries(release.rules)) {
    safeID(name); check(typeof body === 'string' && Buffer.byteLength(body) <= 1024 * 1024, 'Invalid rule body');
  }
  check(Object.keys(release.skills).length <= 128, 'Too many skills');
  let total = 0;
  for (const [name, files] of Object.entries(release.skills)) total += validateSkill(name, files, true);
  check(total <= 24 * 1024 * 1024, 'Decoded skills exceed 24 MiB');
}
export function directory(dir) {
  const parent = path.dirname(dir);
  if (parent !== dir) directory(parent);
  const stat = fs.lstatSync(dir, { throwIfNoEntry: false });
  if (stat) check(stat.isDirectory() && !stat.isSymbolicLink(), `Expected real directory: ${dir}`);
  else fs.mkdirSync(dir, { mode: 0o700 });
}
export function syncDir(dir) { const fd = fs.openSync(dir, 'r'); try { fs.fsyncSync(fd); } finally { fs.closeSync(fd); } }
export function write(file, text, mode = 0o600) {
  fs.mkdirSync(path.dirname(file), { recursive: true, mode: mode === 0o600 ? 0o700 : 0o755 });
  const fd = fs.openSync(file, 'wx', mode);
  try { fs.fchmodSync(fd, mode); fs.writeFileSync(fd, text); fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
  syncDir(path.dirname(file));
}
export function atomic(file, text) {
  const tmp = `${file}.${crypto.randomUUID()}.tmp`;
  write(tmp, text); fs.renameSync(tmp, file); syncDir(path.dirname(file));
}
export function link(file, target) {
  const tmp = `${file}.${crypto.randomUUID()}.tmp`;
  fs.symlinkSync(target, tmp); fs.renameSync(tmp, file); syncDir(path.dirname(file));
}
export const stringify = value => JSON.stringify(value, null, 2) + '\n';
export function tree(dir) {
  const result = {};
  function walk(root, prefix = '') {
    for (const entry of fs.readdirSync(root, { withFileTypes: true })) {
      const key = prefix + entry.name;
      check(!entry.isSymbolicLink(), 'Symlink in managed skill tree');
      if (entry.isDirectory()) walk(path.join(root, entry.name), key + '/');
      else {
        check(entry.isFile(), 'Non-regular skill file');
        const bytes = fs.readFileSync(path.join(root, entry.name));
        const text = bytes.toString('utf8');
         const mode = fs.statSync(path.join(root, entry.name)).mode & 0o111 ? 493 : 420;
         result[key] = Buffer.from(text).equals(bytes) && mode === 420 ? text : { base64: bytes.toString('base64'), mode };
      }
    }
  }
  if (fs.existsSync(dir)) walk(dir);
  return result;
}
