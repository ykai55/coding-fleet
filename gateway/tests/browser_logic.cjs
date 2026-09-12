// Execute the shipped browser scripts against controlled DOM/fetch boundaries.
// No npm dependencies or host runtime required; see README for Docker command.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const bridgeSource = fs.readFileSync('gateway/bridge.js', 'utf8');
async function bridgeResult(outcome, bodyReady=true) {
  const calls = [], redirects = [], reloads = [], timers = [];
  const appended = [], events = {};
  const values = new Map([['coding-fleet-account', 'account-a'], ['private-secret', 'must-clear']]);
  const storage = {getItem:key => values.get(key) ?? null, setItem:(key,value) => values.set(key,value), clear:() => values.clear()};
  const window = {
    location: {origin: 'https://instance.example', replace: url => redirects.push(url), reload: () => reloads.push(true)},
    fetch: async (url, options) => { calls.push({url, options}); if (outcome instanceof Error) throw outcome;
      return {status: outcome.status, ok: outcome.status === 200, json: async () => ({account_id:outcome.account || 'account-a'})}; },
    setTimeout: (callback, delay) => timers.push({callback, delay}), caches: {}, indexedDB: {}, BroadcastChannel: class {close() {}}
  };
  window.top = window.self = window;
  const body = {appendChild: node => appended.push(node)};
  const document = {
    body: bodyReady ? body : null,
    createElement: () => ({setAttribute(name, value) {this[name] = value;}}),
    addEventListener: (name, callback, options) => { events[name] = {callback, options}; }
  };
  const context = vm.createContext({window, document, URL, AbortSignal, localStorage:storage,
    sessionStorage:{clear() {}}, caches:{keys:async()=>[],delete:async()=>true}, indexedDB:{}, navigator:{},
    BroadcastChannel:window.BroadcastChannel});
  vm.runInContext(bridgeSource, context);
  await new Promise(resolve => setImmediate(resolve));
  vm.runInContext(bridgeSource, context); // Duplicate injection cannot start another poller.
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, 'https://instance.example/_platform/api/session');
  assert.equal(calls[0].options.credentials, 'same-origin');
  assert.equal(calls[0].options.cache, 'no-store');
  assert.equal(calls[0].options.redirect, 'error');
  assert.equal(calls[0].options.headers, undefined);
  if (bodyReady) {
    assert.equal(appended[0].href, '/_platform/');
    assert.equal(appended[0].textContent, '开发机管理');
  } else {
    assert.equal(appended.length, 0);
    assert.equal(events.DOMContentLoaded.options.once, true);
    document.body = body;
    events.DOMContentLoaded.callback();
    assert.equal(appended[0].href, '/_platform/');
  }
  return {redirects, reloads, timers, appended, values};
}

async function main() {
  for (const outcome of [{status:200}, {status:403}, {status:500}, new Error('offline')]) {
    const {redirects, timers} = await bridgeResult(outcome);
    assert.deepEqual(redirects, []);
    assert.equal(timers[0].delay, 5000);
  }
  const expired = await bridgeResult({status:401});
  assert.deepEqual(expired.redirects, ['https://instance.example/_platform/login']);
  assert.equal(expired.timers.length, 0);
  assert.equal(expired.values.size, 0);
  const switched = await bridgeResult({status:200, account:'account-b'});
  assert.equal(switched.reloads.length, 1);
  assert.equal(switched.values.get('coding-fleet-account'), 'account-b');
  assert.equal(switched.values.has('private-secret'), false);
  const loading = await bridgeResult({status:200}, false);
  assert.equal(loading.timers[0].delay, 5000);
  assert.equal(loading.appended.length, 1);

  const fields = {
    cpu: {value: '3'}, memory_mb: {value: '4096'}, disk_gb: {value: '30'},
    replace_env: {checked: false}, env: {value: '{"KEY":"new-secret"}', disabled: true}
  };
  const form = {elements: fields, handlers: {}, matches: () => false, querySelectorAll: () => [],
    addEventListener(event, action) { this.handlers[event] = action; }};
  const checkbox = {...fields.replace_env, handlers: {}, matches: () => false, querySelectorAll: () => [],
    addEventListener(event, action) { this.handlers[event] = action; }};
  fields.replace_env = checkbox;
  const nodes = {
    'meta[name="csrf-token"]': {content: 'test-csrf'}, '#configure': form, '#replace-env': checkbox,
    '#selected-user': {value: 'a'.repeat(32), addEventListener() {}},
    '#selected-status': {}, '#selected-stats': {}, '#message': {}
  };
  const writes = [];
  const context = vm.createContext({
    document: {body: {dataset: {userId: '', admin: 'false'}}, querySelector: key => nodes[key] || null},
    fetch: async (path, options) => {
      if (options.method === 'PUT') writes.push(JSON.parse(options.body));
      return {ok: true, json: async () => path.endsWith('/stats') ? {disk_enforced: null} : {status: 'running', applied_release: null}};
    },
    location: {assign() { throw new Error('Unexpected navigation'); }}, localStorage:{getItem:()=>null},
    window:{codingFleetAuthTransition:async()=>{}}, setTimeout() {}, console
  });
  vm.runInContext(fs.readFileSync('gateway/ui.js', 'utf8'), context);
  const submit = () => form.handlers.submit({preventDefault() {}, target: form});
  await submit();
  assert.deepEqual(writes[0], {cpu: 3, memory_mb: 4096, disk_gb: 30});
  checkbox.checked = true;
  fields.env.value = '{"KEY":"new-secret"}';
  await checkbox.handlers.change({preventDefault() {}, target: checkbox});
  assert.equal(fields.env.disabled, false);
  await submit();
  assert.deepEqual(writes[1].env, {KEY: 'new-secret'});
  assert.equal(checkbox.checked, false);
  assert.equal(fields.env.disabled, true);
  checkbox.checked = true;
  fields.env.value = '{}';
  await submit();
  assert.deepEqual(writes[2].env, {});
  assert.match(vm.runInContext('describe({applied_release:null})', context), /公共版本：未知/);
  assert.match(vm.runInContext('describe({applied_release:""})', context), /公共版本：未采用/);
  assert.match(vm.runInContext('describe({applied_release:"v1"})', context), /公共版本：v1/);
  assert.match(vm.runInContext('describeStats({disk_enforced:null})', context), /磁盘硬配额：未知/);
  assert.match(vm.runInContext('describeStats({disk_enforced:false})', context), /磁盘硬配额：未强制执行/);

  const privateValues = new Map([['secret','old-account-data']]);
  const broadcasts = [], deletedCaches = [], deletedDatabases = [], unregistered = [];
  const transitionWindow = {BroadcastChannel:class {postMessage(value){broadcasts.push(value)} close(){}}, caches:{}, indexedDB:{}};
  const transitionContext = vm.createContext({window:transitionWindow,
    localStorage:{clear:()=>privateValues.clear(),setItem:(key,value)=>privateValues.set(key,value)},
    sessionStorage:{clear:()=>privateValues.delete('session')},
    caches:{keys:async()=>['old-cache'],delete:async name=>deletedCaches.push(name)},
    indexedDB:{databases:async()=>[{name:'old-db'}],deleteDatabase:name=>{deletedDatabases.push(name); const request={}; setImmediate(()=>request.onsuccess()); return request;}},
    navigator:{serviceWorker:{getRegistrations:async()=>[{unregister:async()=>unregistered.push(true)}]}},
    BroadcastChannel:transitionWindow.BroadcastChannel, Promise
  });
  vm.runInContext(fs.readFileSync('gateway/auth-transition.js','utf8'), transitionContext);
  await transitionWindow.codingFleetAuthTransition('account-b');
  assert.deepEqual([...privateValues], [['coding-fleet-account','account-b']]);
  assert.deepEqual(deletedCaches, ['old-cache']);
  assert.deepEqual(deletedDatabases, ['old-db']);
  assert.equal(unregistered.length, 1);
  assert.equal(broadcasts.length, 1);
  assert.equal(broadcasts[0].account_id, 'account-b');
  console.log('PASS: same-origin identity transition, private storage cleanup, bridge account reload, env and status display');
}
main().catch(error => { console.error(error); process.exitCode = 1; });
