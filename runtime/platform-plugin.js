import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import YAML from 'yaml';

// Apply platform defaults after the native V2 configuration plugins.
export default {
  id: 'coding-fleet.platform',
  async setup(ctx) {
    const root = path.join(os.homedir(), '.config/coding-fleet/current/skills');
    const skills = (fs.existsSync(root) ? fs.readdirSync(root) : []).sort().map(id => {
      const file = path.join(root, id, 'SKILL.md');
      const text = fs.readFileSync(file, 'utf8');
      const match = /^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/.exec(text);
      const metadata = YAML.parse(match[1]);
      return { id: metadata.name, name: metadata.name, description: metadata.description ?? '',
        path: file, content: text.slice(match[0].length) };
    });
    const abort = new AbortController();
    const policyFile = '/etc/opencode/opencode.json';
    const policy = fs.existsSync(policyFile) ? JSON.parse(fs.readFileSync(policyFile, 'utf8')) : {};
    const providers = new Set([...Object.keys(policy.provider ?? {}), ...Object.keys(policy.providers ?? {})]);
    if (providers.size) await ctx.provider.transform(editor => {
      for (const id of providers) editor.update(id, provider => {
        // Config's provider transform preserves integrationID. Register before
        // native configuration loads so the first request also uses platform auth.
        provider.integrationID = `coding-fleet.${id}`;
        provider.activation = 'enabled';
        provider.env = [];
      });
    });
    let registrations = [];
    let pending = Promise.resolve();
    const register = () => {
      pending = pending.then(async () => {
        const plugins = await ctx.plugin.list();
        if (!['opencode.config.skill', ...(providers.size ? ['opencode.config.provider'] : [])].every(id =>
          plugins.data.some(plugin => plugin.id === id && plugin.state.status === 'active'))) return;
        for (const registration of registrations) await registration.dispose();
        registrations = [];
        // Native config discovery registers asynchronously. Register after it so
        // its catalog, including directory-derived IDs, is visible on each replay.
        registrations.push(await ctx.skill.transform(editor => {
          for (const skill of skills) {
            if (!editor.get(skill.id) && !editor.list().some(personal => personal.name === skill.name)) editor.add(skill);
          }
        }));
        if (providers.size) {
          registrations.push(await ctx.model.transform(editor => {
            for (const id of providers) {
              const settings = editor.provider.get(id)?.provider.settings ?? {};
              for (const model of editor.list(id)) editor.update(id, model.id, draft => {
                draft.settings ??= {};
                for (const key of ['apiKey', 'authToken', 'accessToken']) {
                  if (settings[key] === undefined) delete draft.settings[key];
                  else draft.settings[key] = settings[key];
                }
              });
            }
          }));
        }
      });
      return pending;
    };
    const events = (async () => {
      for await (const event of ctx.event.subscribe({ signal: abort.signal })) {
        if (event.type === 'plugin.updated') await register();
      }
    })().catch(error => {
      if (!abort.signal.aborted) console.error('[coding-fleet] catalog registration failed', error.message);
    });
    await register();
    return async () => { abort.abort(); await events; await pending; };
  },
};
