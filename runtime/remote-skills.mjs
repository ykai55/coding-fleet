// OpenCode v1.18.30 discovery protocol: GET <base>/index.json containing
// {skills:[{name, files:["SKILL.md", ...], version?}]}; files under <base>/<name>/.
// Isolate caches by source URL and immutable version; never mutate native cache.
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { safeID, safePath, skillName, write, directory, link } from './lib.mjs';

export async function remoteSkills(urls, home, warn) {
  const deadline = AbortSignal.timeout(20000);
  const result = [];
  async function fetchBytes(url, limit) {
    const response = await fetch(url, { signal: AbortSignal.any([deadline, AbortSignal.timeout(5000)]) });
    if (!response.ok) throw new Error('HTTP failure');
    const chunks = []; let size = 0;
    for await (const chunk of response.body) {
      size += chunk.length;
      if (size > limit) throw new Error('Size limit');
      chunks.push(chunk);
    }
    return Buffer.concat(chunks);
  }
  for (const source of urls.slice(0, 16)) {
    try {
      const base = new URL(source.endsWith('/') ? source : source + '/');
      if (!['http:', 'https:'].includes(base.protocol) || base.username || base.password) throw new Error('Invalid source');
      const index = JSON.parse(await fetchBytes(new URL('index.json', base), 1024 * 1024));
      if (!Array.isArray(index.skills) || index.skills.length > 128) throw new Error('Invalid index');
      for (const entry of index.skills) {
        let previous;
        try {
          safeID(entry.name);
          if (!Array.isArray(entry.files) || !entry.files.includes('SKILL.md') || entry.files.length > 128 ||
            (entry.version !== undefined && typeof entry.version !== 'string')) throw new Error('Invalid entry');
          entry.files.forEach(safePath);
          const sourceKey = crypto.createHash('sha256').update(base.href).digest('hex');
          const versionKey = crypto.createHash('sha256').update(entry.version ?? 'unversioned').digest('hex');
          const root = path.join(home, '.cache/coding-fleet/remote-skills', sourceKey, entry.name, versionKey);
          directory(root);
          const active = path.join(path.dirname(root), 'current');
          if (fs.existsSync(active)) {
            const target = fs.readlinkSync(active);
            if (/^[a-f0-9]{64}$/.test(target)) previous = path.join(path.dirname(root), target);
          }
          // Same version/unversioned files are cached, as in upstream download().
          for (let i = 0; i < entry.files.length; i += 8) {
            await Promise.all(entry.files.slice(i, i + 8).map(async file => {
              const dest = path.join(root, file);
              directory(path.dirname(dest));
              if (fs.existsSync(dest)) return;
              const bytes = await fetchBytes(new URL(file, new URL(`${entry.name}/`, base)), 2 * 1024 * 1024);
              const tmp = `${dest}.${crypto.randomUUID()}.tmp`;
              write(tmp, bytes); fs.renameSync(tmp, dest);
            }));
          }
          skillName(fs.readFileSync(path.join(root, 'SKILL.md'), 'utf8'));
          link(active, versionKey);
          result.push(root);
        } catch {
          warn('remote-entry-skipped');
          if (previous && fs.existsSync(path.join(previous, 'SKILL.md'))) result.push(previous);
        }
      }
    } catch { warn('remote-index-unavailable'); }
    if (deadline.aborted) break;
  }
  return result;
}
