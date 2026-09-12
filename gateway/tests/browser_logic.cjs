// Execute the shipped bridge against controlled DOM/fetch boundaries.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

async function main() {
  const source = fs.readFileSync('gateway/bridge.js', 'utf8');
  const calls = [], redirects = [], timers = [], nodes = new Map();
  const values = new Map([['coding-fleet-account', 'account-a'], ['private-secret', 'must-clear']]);
  const storage = {getItem:key => values.get(key) ?? null, setItem:(key,value) => values.set(key,value), clear:() => values.clear()};
  const body = {children: [], appendChild(node) { this.children.push(node); }};
  const documentHandlers = {};
  const document = {
    body,
    getElementById: id => nodes.get(id) || null,
    createElement: tag => {
      const node = {tag, children: [], handlers: {}, style: {}, appendChild(child) { this.children.push(child); },
        getBoundingClientRect() { return {top: parseFloat(this.style.top || '400') - 50, height: 100}; },
        setPointerCapture(id) { this.capture = id; }, hasPointerCapture(id) { return this.capture === id; },
        releasePointerCapture() { this.capture = null; },
        setAttribute(name, value) { this[name] = value; }, addEventListener(name, handler) { this.handlers[name] = handler; },
        contains(target) { return this === target || this.children.some(child => child.contains(target)); },
        focus() { document.activeElement = this; }, matches() { return true; }};
      Object.defineProperty(node, 'id', {get() { return this._id; }, set(value) { this._id = value; nodes.set(value, this); }});
      return node;
    },
    addEventListener(name, handler) { documentHandlers[name] = handler; }
  };
  const responses = [
    {status: 200, ok: true, json: async () => ({id: 'account-a', csrf: 'initial-not-used'})},
    {status: 200, ok: true, json: async () => ({id: 'account-a', csrf: 'session-csrf'})},
    {status: 200, ok: true, json: async () => ({redirect: '/_platform/login'})}
  ];
  const windowHandlers = {};
  const window = {
    innerHeight: 800, addEventListener(name, handler) { windowHandlers[name] = handler; },
    location: {origin: 'https://instance.example', replace: url => redirects.push(url), reload() {}},
    fetch: async (url, options) => { calls.push({url, options}); return responses.shift(); },
    setTimeout: (callback, delay) => timers.push({callback, delay}),
    BroadcastChannel: class {close() {}}, caches: {}, indexedDB: {}
  };
  window.top = window.self = window;
  const context = vm.createContext({window, document, URL, AbortSignal, localStorage: storage,
    sessionStorage: {clear() {}}, caches: {keys: async()=>[], delete: async()=>true}, indexedDB: {}, navigator: {},
    BroadcastChannel: window.BroadcastChannel, Promise});
  vm.runInContext(source, context);
  await new Promise(resolve => setImmediate(resolve));

  assert.equal(calls[0].url, 'https://instance.example/_platform/api/me');
  assert.equal(calls[0].options.credentials, 'same-origin');
  assert.equal(timers[0].delay, 5000);
  assert.equal(body.children.length, 1);
  const toolbar = body.children[0];
  assert.equal(toolbar.id, 'coding-fleet-toolbar');
  assert.equal(toolbar['aria-label'], '开发平台快捷操作');
  const [actions, handle] = toolbar.children;
  assert.equal(actions.inert, true);
  assert.equal(handle['aria-expanded'], 'false');
  assert.equal(toolbar.handlers.pointerenter, undefined, 'hover must not expand the drawer');
  assert.equal(toolbar.handlers.focusin, undefined, 'focus alone must not expand the drawer');
  handle.handlers.click({detail: 1});
  assert.equal(actions.inert, false);
  assert.equal(handle['aria-expanded'], 'true');
  documentHandlers.pointerdown({target: body});
  assert.equal(actions.inert, true);
  handle.handlers.click({detail: 0});
  assert.equal(actions.inert, false);
  toolbar.handlers.keydown({key: 'Escape', preventDefault() {}});
  assert.equal(actions.inert, true);
  assert.equal(document.activeElement, handle);
  assert.equal(actions.children[0].textContent, '管理后台');
  assert.equal(actions.children[0].href, '/_platform/');
  assert.equal(actions.children[1].textContent, '退出登录');
  assert.equal(actions.children[1].type, 'button');

  assert.equal(toolbar.style.top, '400px');
  handle.handlers.pointerdown({isPrimary: true, button: 0, pointerId: 1, clientY: 400, preventDefault() {}});
  handle.handlers.pointermove({pointerId: 1, clientY: 403});
  assert.equal(toolbar.style.top, '400px', 'small touch jitter must not move the drawer');
  handle.handlers.pointermove({pointerId: 2, clientY: 700});
  assert.equal(toolbar.style.top, '400px', 'ignore unrelated pointers');
  handle.handlers.pointermove({pointerId: 1, clientY: 600});
  assert.equal(toolbar.style.top, '600px');
  handle.handlers.pointerup({pointerId: 1});
  assert.equal(values.get('coding-fleet-toolbar-position'), '0.75');
  handle.handlers.click({detail: 1});
  assert.equal(actions.inert, true, 'drag release must not toggle the drawer');
  window.innerHeight = 400;
  windowHandlers.resize();
  assert.equal(toolbar.style.top, '300px', 'retain relative position after resize');
  handle.handlers.pointerdown({isPrimary: true, button: 0, pointerId: 3, clientY: 300, preventDefault() {}});
  handle.handlers.pointermove({pointerId: 3, clientY: -1000});
  assert.equal(toolbar.style.top, '62px', 'keep the drawer inside the viewport');
  handle.handlers.pointercancel({pointerId: 3});
  assert.equal(toolbar['data-dragging'], 'false');
  assert.equal(handle.hasPointerCapture(3), false);

  await actions.children[1].handlers.click();
  assert.equal(calls[1].url, 'https://instance.example/_platform/api/me');
  assert.equal(calls[2].url, 'https://instance.example/_platform/logout');
  assert.equal(calls[2].options.method, 'POST');
  assert.equal(calls[2].options.headers['X-CSRF-Token'], 'session-csrf');
  assert.deepEqual(redirects, ['https://instance.example/_platform/login']);
  assert.equal(values.size, 0);

  vm.runInContext(source, context);
  assert.equal(body.children.length, 1, 'duplicate bridge injection must not duplicate toolbar');
  {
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
  }
  console.log('PASS: fixed accessible bridge toolbar, account bootstrap, CSRF logout and private-state cleanup');
}

main().catch(error => { console.error(error); process.exitCode = 1; });
