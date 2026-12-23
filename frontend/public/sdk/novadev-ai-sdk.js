/**
 * NovaDev AI 中台零依赖跨平台嵌入 SDK（novadev-ai/v1）
 *
 * 任意 Vue / React / Angular / 原生 Web 平台 5 行代码接入，AI 中台页面统一维护在 NovaDev 一处：
 *
 *   <script src="https://novadev.internal/sdk/novadev-ai-sdk.js"></script>
 *   <script>
 *     const handle = window.NovaDevAI.mountEntityPanel('#ai-slot', {
 *       baseUrl: 'https://novadev.internal',
 *       getToken: async () => fetchEmbedTokenFromMyBackend(),
 *       entityType: 'defect',
 *       entityId: 'xxx',
 *       theme: 'dark',
 *       onDraftExecuted: (evt) => reloadDetail(),
 *       onNavigate: (path) => myRouter.push(path),
 *     });
 *   </script>
 */
(function (globalScope) {
  'use strict';

  var PROTOCOL = 'novadev-ai/v1';

  function resolveContainer(target) {
    if (typeof target === 'string') {
      var el = document.querySelector(target);
      if (!el) throw new Error('[NovaDevAI] Container not found: ' + target);
      return el;
    }
    if (target && target.nodeType === 1) return target;
    throw new Error('[NovaDevAI] Invalid container element');
  }

  function mount(mode, target, options) {
    var opts = options || {};
    var baseUrl = String(opts.baseUrl || '').replace(/\/+$/, '');
    if (!baseUrl) throw new Error('[NovaDevAI] options.baseUrl is required');

    var targetOrigin;
    try {
      targetOrigin = new URL(baseUrl).origin;
    } catch (e) {
      throw new Error('[NovaDevAI] Invalid options.baseUrl: ' + baseUrl);
    }

    var container = resolveContainer(target);
    var params = new URLSearchParams();
    params.set('host_origin', window.location.origin);
    if (opts.entityType) params.set('entity_type', String(opts.entityType));
    if (opts.entityId) params.set('entity_id', String(opts.entityId));
    if (opts.entityTitle) params.set('entity_title', String(opts.entityTitle));
    if (opts.projectId) params.set('project_id', String(opts.projectId));
    if (opts.theme) params.set('theme', String(opts.theme));

    var iframe = document.createElement('iframe');
    iframe.src = baseUrl + '/embed/ai/' + encodeURIComponent(mode) + '?' + params.toString();
    iframe.style.width = opts.width || '100%';
    iframe.style.height = opts.height || '100%';
    iframe.style.minHeight = opts.minHeight || '520px';
    iframe.style.border = '0';
    iframe.style.display = 'block';
    iframe.setAttribute('allow', 'clipboard-read; clipboard-write');

    container.innerHTML = '';
    container.appendChild(iframe);

    function post(type, payload) {
      if (!iframe.contentWindow) return;
      iframe.contentWindow.postMessage(
        { protocol: PROTOCOL, type: type, payload: payload || {} },
        targetOrigin
      );
    }

    function sendFreshToken() {
      if (typeof opts.getToken !== 'function') return;
      Promise.resolve(opts.getToken())
        .then(function (tok) {
          if (tok) post('auth_token', { token: String(tok) });
        })
        .catch(function (err) {
          if (typeof opts.onError === 'function') opts.onError(err);
        });
    }

    function onMessage(ev) {
      if (ev.origin !== targetOrigin) return;
      var data = ev.data;
      if (!data || typeof data !== 'object' || data.protocol !== PROTOCOL) return;
      if (ev.source !== iframe.contentWindow) return;

      if (data.type === 'ready') {
        sendFreshToken();
        if (Array.isArray(opts.quickPrompts)) {
          post('context_update', { quickPrompts: opts.quickPrompts });
        }
        if (typeof opts.onReady === 'function') opts.onReady(data.payload || {});
      } else if (data.type === 'token_expired') {
        sendFreshToken();
      } else if (data.type === 'draft_executed') {
        if (typeof opts.onDraftExecuted === 'function') opts.onDraftExecuted(data.payload || {});
      } else if (data.type === 'navigate') {
        if (typeof opts.onNavigate === 'function') opts.onNavigate(data.payload && data.payload.path);
      }
    }

    window.addEventListener('message', onMessage);

    return {
      iframe: iframe,
      updateContext: function (ctx) {
        post('context_update', ctx || {});
      },
      setTheme: function (theme) {
        post('theme_change', { theme: theme });
      },
      refreshToken: sendFreshToken,
      destroy: function () {
        window.removeEventListener('message', onMessage);
        if (iframe.parentNode) iframe.parentNode.removeChild(iframe);
      },
    };
  }

  var api = {
    protocol: PROTOCOL,
    mountEntityPanel: function (target, opts) { return mount('entity-panel', target, opts); },
    mountDrafts: function (target, opts) { return mount('drafts', target, opts); },
    mountClaude: function (target, opts) { return mount('claude', target, opts); },
    mountAssistant: function (target, opts) { return mount('assistant', target, opts); },
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  } else {
    globalScope.NovaDevAI = api;
  }
})(typeof window !== 'undefined' ? window : this);
