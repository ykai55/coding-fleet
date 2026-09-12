import fs from 'node:fs';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';

// OpenChamber 111c4bf9d18618944fb17ac4a90c30ea4bdb31f7:
// packages/web/server/lib/opencode/proxy.js, replayParsedBody.
const upstreamHash = '392f690f1f9c4ccfd41399f36467ed41098cf934775b60e09a5bd190fbe22dd2';
const before = `  const replayParsedBody = (proxyReq, req) => {
    const body = serializeParsedBody(req, proxyReq);
    if (!body) return;
    proxyReq.setHeader('content-length', String(body.length));
    proxyReq.write(body);
  };`;
const after = before.replace("    proxyReq.setHeader('content-length'", "    proxyReq.removeHeader('transfer-encoding');\n    proxyReq.setHeader('content-length'");
const hash = text => crypto.createHash('sha256').update(text).digest('hex');

export function patchProxy(source) {
  // Permit a cache image with this exact patch already applied; reject drift.
  if (source.split(after).length === 2 && hash(source.replace(after, before)) === upstreamHash) return source;
  if (hash(source) !== upstreamHash || source.split(before).length !== 2) {
    throw new Error('Pinned OpenChamber proxy.js differs from expected source; framing patch refused');
  }
  return source.replace(before, after);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const file = '/opt/openchamber/packages/web/server/lib/opencode/proxy.js';
  const source = fs.readFileSync(file, 'utf8');
  const patched = patchProxy(source);
  if (patched !== source) fs.writeFileSync(file, patched);
  console.log(`OpenChamber replayParsedBody framing patch verified: sha256=${hash(patched)}`);
}
