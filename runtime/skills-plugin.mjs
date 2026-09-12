// OpenCode v1.18.30 InstanceBootstrap awaits Plugin.init before Skill discovery.
// Only public candidates are injected; native user discovery remains authoritative.
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { skillName } from './lib.mjs';
import { remoteSkills } from './remote-skills.mjs';

export default async function fleetSkills({ directory, worktree }) {
  return {
    async config(config) {
      const home = os.homedir();
      const active = path.join(home, '.config/coding-fleet/current');
      if (!fs.existsSync(path.join(active, 'state.json'))) return;
      const publicRoot = path.join(active, 'skills');
      const names = new Set();
      const visited = new Set();
      let warnings = 0;
      const warn = code => { if (warnings++ < 10) console.warn(`[coding-fleet skills] ${code}`); };
      function scan(root) {
        try {
          if (!fs.existsSync(root)) return;
          const real = fs.realpathSync(root);
          if (visited.has(real)) return;
          visited.add(real);
          for (const entry of fs.readdirSync(root, { withFileTypes: true })) {
            try {
              const file = path.join(root, entry.name);
              const stat = fs.statSync(file);
              if (stat.isDirectory()) scan(file);
              else if (entry.name === 'SKILL.md') names.add(skillName(fs.readFileSync(file, 'utf8')));
            } catch { warn('personal-entry-skipped'); }
          }
        } catch { warn('personal-directory-skipped'); }
      }
      const roots = new Set([home]);
      for (let dir = path.resolve(directory); ; dir = path.dirname(dir)) {
        roots.add(dir);
        if (dir === worktree || dir === path.dirname(dir)) break;
      }
      // Superset of native local discovery is deliberate: suppressing a public
      // candidate is preferable to racing a personal candidate in concurrent add().
      for (const root of roots) for (const dir of ['.opencode', '.claude', '.agents']) {
        for (const child of ['skill', 'skills']) scan(path.join(root, dir, child));
      }
      for (const child of ['skill', 'skills']) scan(path.join(home, '.config/opencode', child));
      const paths = (config.skills?.paths ?? []).filter(p => !p.startsWith(publicRoot + '/'));
      for (const item of paths) scan(path.resolve(directory, item.startsWith('~/') ? path.join(home, item.slice(2)) : item));
      const remote = await remoteSkills(config.skills?.urls ?? [], home, warn);
      for (const root of remote) scan(root);
      const selected = fs.readdirSync(publicRoot).sort()
        .filter(name => !names.has(name)).map(name => path.join(publicRoot, name));
      config.skills = { ...config.skills, urls: [], paths: [...paths, ...remote, ...selected] };
    },
  };
}
