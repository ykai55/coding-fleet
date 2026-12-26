// Regenerate using @opencode/schema@2.3.2 and effect@4.1.0.
import fs from 'node:fs';
import { pathToFileURL } from 'node:url';

const modules = process.argv[2];
const { Config } = await import(pathToFileURL(`${modules}/@opencode/schema/dist/config.js`));
const { Schema } = await import(pathToFileURL(`${modules}/effect/dist/index.js`));
const legacy = JSON.parse(fs.readFileSync(new URL('./config.schema.json', import.meta.url)));
const document = Schema.toJsonSchemaDocument(Config.Info);
const native = document.schema.$ref
  ? document.definitions[document.schema.$ref.split('/').at(-1)] : document.schema;
const definitions = JSON.parse(JSON.stringify(document.definitions).replaceAll('#/$defs/', '#/$defs/v2.'));
for (const [name, definition] of Object.entries(definitions)) legacy.$defs[`v2.${name}`] = definition;
const properties = legacy.$defs.Config.properties;
for (const [name, definition] of Object.entries(native.properties)) {
  const value = JSON.parse(JSON.stringify(definition).replaceAll('#/$defs/', '#/$defs/v2.'));
  if (JSON.stringify(properties[name]) === JSON.stringify(value)
      || JSON.stringify(properties[name]?.anyOf?.[1]) === JSON.stringify(value)) continue;
  properties[name] = properties[name] ? { anyOf: [properties[name], value] } : value;
}
fs.writeFileSync(new URL('./config.schema.json', import.meta.url), JSON.stringify(legacy, null, 2) + '\n');
