/* Keep same-page admin submissions at the point where they were made. */
(() => {
  'use strict';
  const key = 'admin-post-position';
  let position;
  try {
    position = JSON.parse(sessionStorage.getItem(key) || 'null');
    sessionStorage.removeItem(key);
  } catch (_) { /* Storage can be unavailable. */ }

  if (position?.path === location.pathname && Date.now() - position.time < 120000 &&
      performance.getEntriesByType('navigation')[0]?.type === 'navigate') {
    document.documentElement.classList.add('admin-post-return');
    // Reveal the page if the shared script is unavailable.
    document.addEventListener('DOMContentLoaded', () => {
      document.documentElement.classList.remove('admin-post-return');
    }, {once: true});
    document.addEventListener('admin:restore-post-position', () => {
      window.scrollTo({left: position.x, top: position.y, behavior: 'instant'});
    }, {once: true});
  }

  document.addEventListener('submit', event => {
    const form = event.target;
    const button = event.submitter;
    const method = button?.getAttribute('formmethod') || form.method;
    const target = button?.getAttribute('formtarget') || form.target;
    if (event.defaultPrevented || method.toLowerCase() !== 'post' || (target && target !== '_self') ||
        !form.closest('#content') || document.body.matches('.popup, .login')) return;
    try {
      sessionStorage.setItem(key, JSON.stringify({
        path: location.pathname, time: Date.now(), x: window.scrollX, y: window.scrollY,
      }));
    } catch (_) { /* The form still submits normally. */ }
  });
  // A page restored from the back/forward cache does not run this script again.
  window.addEventListener('pageshow', event => {
    if (event.persisted) {
      try { sessionStorage.removeItem(key); }
      catch (_) { /* Storage can be unavailable. */ }
    }
  });
})();
