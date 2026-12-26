import http from 'node:http';
import assert from 'node:assert/strict';

const agent = new http.Agent({ keepAlive: true, maxSockets: 1 });
const directory = encodeURIComponent(process.env.HOME);
let cookie;
let socketPort;
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

function request(method, route, { body, chunked = false, sse = false, reused = false, status = 200 } = {}) {
  return new Promise((resolve, reject) => {
    const headers = { ...(cookie ? { cookie } : {}), ...(sse ? { accept: 'text/event-stream' } : {}) };
    if (body !== undefined || chunked) headers['content-type'] = 'application/json';
    if (chunked) headers['transfer-encoding'] = 'chunked';
    else if (body !== undefined) headers['content-length'] = Buffer.byteLength(body);
    const req = http.request({ hostname: '127.0.0.1', port: 3000, path: route, method, headers, agent }, res => {
      let text = '';
      const finish = () => {
        try {
          assert.equal(res.statusCode, status, `${method} ${route}: status=${res.statusCode} body=${text.slice(0, 200)}`);
          if (reused) {
            assert.equal(req.reusedSocket, true, `${method} must reuse the keep-alive socket`);
            assert.equal(req.socket.localPort, socketPort);
          }
          if (chunked) {
            assert.match(req._header, /transfer-encoding: chunked/i);
            assert.doesNotMatch(req._header, /content-length:/i);
          }
          socketPort = req.socket.localPort;
          console.log(`${method} ${route.split('?')[0]} chunked=${chunked} reused=${req.reusedSocket} status=${res.statusCode}`);
          resolve({ text, headers: res.headers });
        } catch (error) { reject(error); }
      };
      let complete = false;
      res.on('data', bytes => {
        text += bytes;
        if (sse && text.includes('data:') && text.includes('\n\n') && !complete) {
          complete = true;
          assert.match(res.headers['content-type'], /text\/event-stream/);
          finish();
          res.destroy();
        }
      });
      res.on('end', () => { if (!complete) { complete = true; finish(); } });
      res.on('error', error => { if (!complete) reject(error); });
    });
    req.setTimeout(45000, () => req.destroy(new Error(`${method} request timed out`)));
    req.on('error', reject);
    if (chunked) {
      req.flushHeaders();
      const bytes = Buffer.from(body ?? '');
      const cut = Math.max(1, Math.floor(bytes.length / 2));
      if (bytes.length) req.write(bytes.subarray(0, cut));
      // Separate writes force a real unknown-length body, including UTF-8.
      setTimeout(() => req.end(bytes.subarray(cut)), 10);
    } else req.end(body);
  });
}

try {
  let ready = false;
  for (let i = 0; i < 90; i++) {
    try {
      const health = await (await fetch('http://127.0.0.1:3000/health')).json();
      if (health.isOpenCodeReady && health.openCodeRunning) { ready = true; break; }
    } catch {}
    await sleep(1000);
  }
  assert.ok(ready, 'Managed OpenCode must become ready');
  const auth = await request('POST', '/auth/session', { body: JSON.stringify({ password: process.env.OPENCHAMBER_UI_PASSWORD }) });
  cookie = auth.headers['set-cookie'].map(value => value.split(';')[0]).join('; ');
  for (let i = 0; i < 3; i++) {
    const created = await request('POST', '/api/session', { body: JSON.stringify({ title: `framing-${i}-测试`, location: { directory: process.env.HOME } }), chunked: true, reused: true });
    const session = JSON.parse(created.text).data;
    assert.ok(session.id);
    const fetched = await request('GET', `/api/session/${session.id}?directory=${directory}`, { reused: true });
    assert.equal(JSON.parse(fetched.text).data.title, `framing-${i}-测试`);
    await request('PATCH', `/api/session/${session.id}`, { body: JSON.stringify({ title: `updated-${i}-测试` }), chunked: true, reused: true, status: 204 });
    const updated = await request('GET', `/api/session/${session.id}`, { reused: true });
    assert.equal(JSON.parse(updated.text).data.title, `updated-${i}-测试`);
    await request('POST', `/api/session?directory=${directory}`, { body: '{}', chunked: true, reused: true });
    await request('POST', `/api/session?directory=${directory}`, { reused: true, status: 400 });
    await request('GET', `/api/session?directory=${directory}`, { reused: true });
  }
  await request('GET', `/api/event?directory=${directory}`, { sse: true, reused: true });
  // Closing the infinite SSE necessarily retires its connection; the next one
  // must remain usable as well. All preceding ordinary requests reused one TCP.
  await request('GET', '/api/config');
  console.log('AUTHENTICATED CHUNKED / KEEP-ALIVE / SSE REGRESSION PASSED');
} finally { agent.destroy(); }
