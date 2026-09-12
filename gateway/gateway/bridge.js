(() => {
  'use strict';
  if (window.top !== window.self || window.__codingFleetBridge) return;
  window.__codingFleetBridge = true;

  const meURL = new URL('/_platform/api/me', window.location.origin).href;
  const logoutURL = new URL('/_platform/logout', window.location.origin).href;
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

  async function fetchMe() {
    return platformFetch(meURL, {
      credentials: 'same-origin', cache: 'no-store', redirect: 'error',
      signal: AbortSignal.timeout(4000)
    });
  }

  async function checkSession() {
    try {
      const response = await fetchMe();
      if (response.status === 401) {
        await clearPrivateState(null);
        window.location.replace(loginURL);
        return;
      }
      if (response.ok) {
        const state = await response.json();
        if (typeof state.id === 'string' && state.id !== boundAccount) {
          await clearPrivateState(state.id);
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

  function addToolbar() {
    if (!document.body || document.getElementById('coding-fleet-toolbar')) return;
    const toolbar = document.createElement('nav');
    toolbar.id = 'coding-fleet-toolbar';
    toolbar.setAttribute('aria-label', '开发平台快捷操作');

    const handle = document.createElement('button');
    handle.id = 'coding-fleet-handle';
    handle.type = 'button';
    handle.setAttribute('aria-label', '展开平台操作');
    handle.setAttribute('aria-expanded', 'false');
    handle.setAttribute('aria-controls', 'coding-fleet-actions');

    const actions = document.createElement('div');
    actions.id = 'coding-fleet-actions';
    let expanded = false;
    let drag = null;
    let suppressClick = false;
    actions.inert = true;
    toolbar.setAttribute('data-expanded', 'false');
    handle.title = '点击展开或收起，拖动调整上下位置';

    function setExpanded(value) {
      expanded = value;
      actions.inert = !expanded;
      toolbar.setAttribute('data-expanded', String(expanded));
      handle.setAttribute('aria-expanded', String(expanded));
      handle.setAttribute('aria-label', expanded ? '收起平台操作' : '展开平台操作');
    }

    handle.addEventListener('click', event => {
      if (suppressClick && event.detail !== 0) {
        suppressClick = false;
        return;
      }
      setExpanded(!expanded);
    });
    toolbar.addEventListener('focusout', event => {
      if (!drag && !toolbar.contains(event.relatedTarget)) setExpanded(false);
    });
    toolbar.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        handle.focus();
        setExpanded(false);
        event.preventDefault();
      }
    });
    document.addEventListener('pointerdown', event => {
      if (!toolbar.contains(event.target)) setExpanded(false);
    });

    let position = .5;
    try {
      const stored = localStorage.getItem('coding-fleet-toolbar-position');
      const value = stored === null ? NaN : Number(stored);
      if (Number.isFinite(value) && value >= 0 && value <= 1) position = value;
    } catch (_) {}

    function placeToolbar(center = position * window.innerHeight) {
      const margin = toolbar.getBoundingClientRect().height / 2 + 12;
      const y = window.innerHeight < margin * 2 ? window.innerHeight / 2
        : Math.max(margin, Math.min(window.innerHeight - margin, center));
      toolbar.style.top = `${y}px`;
      return y;
    }

    handle.addEventListener('pointerdown', event => {
      if (!event.isPrimary || event.button !== 0 || drag) return;
      const bounds = toolbar.getBoundingClientRect();
      drag = {id: event.pointerId, startY: event.clientY, center: bounds.top + bounds.height / 2, moved: false};
      suppressClick = false;
      handle.setPointerCapture(event.pointerId);
      event.preventDefault();
    });
    handle.addEventListener('pointermove', event => {
      if (!drag || event.pointerId !== drag.id) return;
      const delta = event.clientY - drag.startY;
      if (!drag.moved && Math.abs(delta) < 6) return;
      drag.moved = true;
      suppressClick = true;
      toolbar.setAttribute('data-dragging', 'true');
      position = placeToolbar(drag.center + delta) / window.innerHeight;
    });
    function finishDrag(event) {
      if (!drag || event.pointerId !== drag.id) return;
      if (drag.moved) {
        try { localStorage.setItem('coding-fleet-toolbar-position', String(position)); } catch (_) {}
      }
      drag = null;
      toolbar.setAttribute('data-dragging', 'false');
      if (handle.hasPointerCapture(event.pointerId)) handle.releasePointerCapture(event.pointerId);
    }
    handle.addEventListener('pointerup', finishDrag);
    handle.addEventListener('pointercancel', finishDrag);
    handle.addEventListener('lostpointercapture', finishDrag);
    window.addEventListener('resize', () => placeToolbar());

    const management = document.createElement('a');
    management.href = '/_platform/';
    management.textContent = '管理后台';
    management.setAttribute('aria-label', '打开管理后台');

    const logout = document.createElement('button');
    logout.type = 'button';
    logout.textContent = '退出登录';
    logout.setAttribute('aria-label', '退出开发平台登录');
    logout.addEventListener('click', async () => {
      logout.disabled = true;
      logout.textContent = '正在退出';
      try {
        const me = await fetchMe();
        if (me.status === 401) {
          await clearPrivateState(null);
          window.location.replace(loginURL);
          return;
        }
        if (!me.ok) throw new Error('session unavailable');
        const state = await me.json();
        if (typeof state.csrf !== 'string' || !state.csrf) throw new Error('csrf unavailable');
        const response = await platformFetch(logoutURL, {
          method: 'POST', credentials: 'same-origin', cache: 'no-store', redirect: 'error',
          headers: {'X-CSRF-Token': state.csrf}, signal: AbortSignal.timeout(4000)
        });
        if (!response.ok) throw new Error('logout failed');
        const result = await response.json();
        await clearPrivateState(null);
        window.location.replace(new URL(result.redirect || '/_platform/login', window.location.origin).href);
      } catch (_) {
        logout.disabled = false;
        logout.textContent = '退出登录';
      }
    });

    actions.appendChild(management);
    actions.appendChild(logout);
    toolbar.appendChild(actions);
    toolbar.appendChild(handle);
    document.body.appendChild(toolbar);
    placeToolbar();
  }

  if (document.body) addToolbar();
  else document.addEventListener('DOMContentLoaded', addToolbar, {once: true});
})();
