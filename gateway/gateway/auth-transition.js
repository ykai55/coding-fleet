(() => {
  'use strict';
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
    if ('BroadcastChannel' in window) {
      const channel = new BroadcastChannel('coding-fleet-auth');
      channel.postMessage({account_id: accountId});
      channel.close();
    }
  }
  window.codingFleetAuthTransition = clearPrivateState;
})();
