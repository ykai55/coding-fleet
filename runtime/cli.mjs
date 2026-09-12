import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { apply, start, rollback, validateChoiceCandidate, emptyChoices } from './adapter.mjs';
import { readJSON, atomic, stringify, check, safeID } from './lib.mjs';
import { mergeAuthDefaults } from './auth-defaults.mjs';

const [command = 'help', scope, key, mode, value] = process.argv.slice(2);
const root = path.join(process.env.HOME, '.config/coding-fleet');
try {
  if (command === 'apply') console.log(JSON.stringify({ applied_release: apply().release }));
  else if (command === 'start') {
    const state = start();
    const credentials = mergeAuthDefaults();
    console.log(JSON.stringify({ applied_release: state.release, credentials }));
  }
  else if (command === 'rollback') rollback();
  else if (command === 'status') console.log(stringify({ ...readJSON(path.join(root, 'state.json')), recovery: fs.existsSync(path.join(root, 'recovery.json')) ? readJSON(path.join(root, 'recovery.json')) : null }));
  else if (command === 'credentials-status') console.log(fs.existsSync(path.join(root, 'platform-auth.json')) ? fs.readFileSync(path.join(root, 'platform-auth.json'), 'utf8') : stringify({ version: 1, revision: null, providers: {} }));
  else if (command === 'choose') {
    const file = path.join(root, 'choices.json');
    const choices = fs.existsSync(file) ? readJSON(file) : emptyChoices();
    if (scope === 'config') {
      const keys = JSON.parse(key);
      choices.config = choices.config.filter(x => JSON.stringify(x.path) !== JSON.stringify(keys));
      choices.config.push({ path: keys, mode, request: crypto.randomUUID(), ...(mode === 'set' ? { value: JSON.parse(value) } : {}) });
    } else {
      check(['rules', 'skills'].includes(scope), 'Scope must be config/rules/skills');
      safeID(key);
      choices[scope][key] = { mode, request: crypto.randomUUID(), ...(mode === 'replace' ? scope === 'rules' ? { body: fs.readFileSync(value, 'utf8') } : { files: readJSON(value) } : {}) };
    }
    const configFile = path.join(process.env.HOME, '.config/opencode/opencode.json');
    const defaultsFile = path.join(root, 'current/release.json');
    validateChoiceCandidate(choices, fs.existsSync(configFile) ? readJSON(configFile) : {}, fs.existsSync(defaultsFile) ? readJSON(defaultsFile).config : {});
    atomic(file, stringify(choices));
    console.log('Choice saved; takes effect at next container start.');
  } else console.log(`fleet-config status
fleet-config choose config '["model"]' follow|remove
fleet-config choose config '["model"]' set '"provider/model"'
fleet-config choose rules RULE_ID follow|disabled
fleet-config choose rules RULE_ID replace /path/to/body.md
fleet-config choose skills SKILL_NAME follow|disabled
fleet-config choose skills SKILL_NAME replace /path/to/files.json
Choices: ~/.config/coding-fleet/choices.json; changes apply next container start.
Maintenance only (stop app first): fleet-config apply | rollback`);
} catch (error) { console.error(`fleet-config: ${error.message}`); process.exitCode = 1; }
