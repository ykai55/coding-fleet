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
  check(typeof file === 'string' && file.length <= 1024 && file.split('/').every(x => /^[a-zA-Z0-9_.-]+$/.test(x) && x !== '.' && x !== '..'), 'Unsafe relative path');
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
export function validateSkill(name, files) {
  safeID(name);
  check(object(files) && typeof files['SKILL.md'] === 'string', 'Skill requires SKILL.md');
  for (const [file, body] of Object.entries(files)) {
    safePath(file);
    check((typeof body === 'string' && Buffer.byteLength(body) <= 1024 * 1024) ||
      (object(body) && typeof body.base64 === 'string' && Buffer.from(body.base64, 'base64').toString('base64') === body.base64 && body.base64.length <= 1400000), 'Invalid skill file');
    check(file === 'SKILL.md' || path.basename(file) !== 'SKILL.md', 'Nested skill definitions are not supported');
  }
  check(skillName(files['SKILL.md']) === name, 'Skill name must match release key');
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
export function validateRelease(release, id) {
  check(object(release) && release.id === id, 'Release id mismatch');
  safeObject(release);
  validateConfig(release.config);
  check(object(release.rules) && object(release.skills), 'Release rules/skills must be objects');
  for (const [name, body] of Object.entries(release.rules)) {
    safeID(name); check(typeof body === 'string' && Buffer.byteLength(body) <= 1024 * 1024, 'Invalid rule body');
  }
  for (const [name, files] of Object.entries(release.skills)) {
    validateSkill(name, files);
    check(Object.values(files).every(x => typeof x === 'string'), 'Release skill files must be strings');
  }
}
export function directory(dir) {
  const parent = path.dirname(dir);
  if (parent !== dir) directory(parent);
  const stat = fs.lstatSync(dir, { throwIfNoEntry: false });
  if (stat) check(stat.isDirectory() && !stat.isSymbolicLink(), `Expected real directory: ${dir}`);
  else fs.mkdirSync(dir, { mode: 0o700 });
}
export function syncDir(dir) { const fd = fs.openSync(dir, 'r'); try { fs.fsyncSync(fd); } finally { fs.closeSync(fd); } }
export function write(file, text) {
  fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
  const fd = fs.openSync(file, 'wx', 0o600);
  try { fs.writeFileSync(fd, text); fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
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
        result[key] = Buffer.from(text).equals(bytes) ? text : { base64: bytes.toString('base64') };
      }
    }
  }
  if (fs.existsSync(dir)) walk(dir);
  return result;
}
