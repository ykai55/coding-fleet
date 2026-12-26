import fs from 'node:fs';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';

// OpenChamber 2.8.0 fixes dual framing, but still drops parsed {} sent chunked.
// The server source is TypeScript since 2.7.3; patch it before the build.
const upstreamHash = '240ea26298da26081542fd11f15c6fa4222d1c0bdb3f9459358990552b4e2926';
const hash = text => crypto.createHash('sha256').update(text).digest('hex');
const before = "    if (!hasParsedBodyValue(req.body) && originalContentLength <= 0) return null;";
const after = "    if (!hasParsedBodyValue(req.body) && originalContentLength <= 0 && !req.headers?.['transfer-encoding']) return null;";

export function patchProxy(source) {
  if (source.includes(after) && hash(source.replace(after, before)) === upstreamHash) return source;
  if (hash(source) !== upstreamHash) {
    throw new Error('Pinned OpenChamber proxy source differs from expected source; framing verification refused');
  }
  return source.replace(before, after);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const file = process.argv[2];
  if (!file) {
    console.error('Usage: patch-openchamber.mjs <path to packages/web/server/lib/opencode/proxy.ts>');
    process.exit(2);
  }
  const source = fs.readFileSync(file, 'utf8');
  const patched = patchProxy(source);
  if (patched !== source) fs.writeFileSync(file, patched);
  console.log(`OpenChamber framing patch verified: sha256=${hash(patched)}`);
}