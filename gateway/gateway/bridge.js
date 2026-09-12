(() => {
  'use strict';
  if (window.top !== window.self || window.__codingFleetBridge) return;
  window.__codingFleetBridge = true;
  const authURL = new URL('/_platform/api/session', window.location.origin).href;
  const loginURL = new URL('/_platform/login', window.location.origin).href;
  const platformFetch = window.fetch.bind(window);
  let boundAccount = localStorage.getItem('coding-fleet-account');
  async function clearPrivateState(accountId) {
    localStorage.clear();
    sessionStorage.clear();
    if ('caches' in window) {
      const names = await caches.keys().catch(() => []);
      await Promise.all(names.map(name => caches.delete(name).catch(() => false)));
    }
    if ('indexedDB' in window && typeof indexedDB.databases === 'function') {
      const databases = await indexedDB.databases().catch(() => []);
      await Promise.all(databases.filter(item => item.name).map(item => new Promise(resolve => {
        const request = indexedDB.deleteDatabase(item.name);
        request.onsuccess = request.onerror = request.onblocked = resolve;
      })));
    }
    if ('serviceWorker' in navigator) {
      const registrations = await navigator.serviceWorker.getRegistrations().catch(() => []);
      await Promise.all(registrations.map(item => item.unregister().catch(() => false)));
    }
    if (accountId) localStorage.setItem('coding-fleet-account', accountId);
    boundAccount = accountId;
  }
  async function checkSession() {
    try {
      const response = await platformFetch(authURL, {
        credentials: 'same-origin', cache: 'no-store', redirect: 'error',
        signal: AbortSignal.timeout(4000)
      });
      if (response.status === 401) {
        await clearPrivateState(null);
        window.location.replace(loginURL);
        return;
      }
      if (response.ok) {
        const state = await response.json();
        if (typeof state.account_id === 'string' && state.account_id !== boundAccount) {
          await clearPrivateState(state.account_id);
          window.location.reload();
          return;
        }
      }
    } catch (_) {
      // Network and server failures do not establish that the session expired.
    }
    window.setTimeout(checkSession, 5000);
  }
  checkSession();
  if ('BroadcastChannel' in window) {
    const channel = new BroadcastChannel('coding-fleet-auth');
    channel.onmessage = async event => {
      const accountId = event.data && event.data.account_id;
      if (accountId !== boundAccount) {
        await clearPrivateState(typeof accountId === 'string' ? accountId : null);
        if (accountId) window.location.reload(); else window.location.replace(loginURL);
      }
    };
  }
  function addManagementLink() {
    if (!document.body) return;
    const management = document.createElement('a');
    management.href = '/_platform/';
    management.textContent = '开发机管理';
    management.setAttribute('aria-label', '打开开发机管理页面');
    document.body.appendChild(management);
  }
  if (document.body) {
    addManagementLink();
  } else {
    document.addEventListener('DOMContentLoaded', addManagementLink, {once: true});
  }
})();
