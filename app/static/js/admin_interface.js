/* Shared admin behaviour. Search uses the server's complete filtered dataset. */
(() => {
  'use strict';
  const read = id => {
    try { return JSON.parse(document.getElementById(id)?.textContent || 'null'); }
    catch (_) { return null; }
  };
  const settings = read('admin-interface-preferences');
  let snapshot = read('admin-autosave-snapshot');
  const carrierToken = document.querySelector('input[name="carrier_snapshot"]');
  const changeForm = carrierToken?.form || document.querySelector('#content-main form[method="post"][id$="_form"]');
  if (carrierToken) snapshot = carrierToken.value;
  const signature = form => JSON.stringify([...new FormData(form)].filter(([key]) =>
    !['csrfmiddlewaretoken', '_autosave_snapshot', 'carrier_snapshot'].includes(key)).map(([key, value]) =>
    [key, value instanceof File ? [value.name, value.size, value.lastModified] : value]));
  let baseline = changeForm ? signature(changeForm) : '';
  let saving = false;
  let blocked = false;

  const textField = 'input:not([type]), input[type="text"], input[type="search"], input[type="email"], input[type="url"], input[type="tel"], input[type="password"], input[type="number"]';
  // Enter advances through editable text fields without submitting the form.
  document.addEventListener('keydown', event => {
    const field = event.target;
    if (event.key === 'Enter' && !event.isComposing &&
        field.matches('input:not([type="submit"]):not([type="button"]):not([type="image"]), select') &&
        field.form?.method.toLowerCase() === 'post' && !document.body.classList.contains('login')) {
      event.preventDefault();
      if (settings?.enter_moves_to_next_field === false || !field.matches(textField) ||
          field.getAttribute('aria-expanded') === 'true') return;
      const fields = [...field.form.querySelectorAll(textField)].filter(input =>
        !input.matches(':disabled') && !input.readOnly && input.tabIndex >= 0 && input.getClientRects().length);
      const index = fields.indexOf(field);
      if (index >= 0) fields[index + 1]?.focus();
    }
  });

  // Search GET forms reload with the query and restore typing position.
  // POST review/edit forms and local autocomplete widgets are left to their own handlers.
  let searchTimer;
  document.addEventListener('input', event => {
    const field = event.target;
    const form = field.form;
    if (!form || form.method.toLowerCase() !== 'get' || !field.name ||
        !field.matches('input[type="search"], input[type="text"], input:not([type]), #searchbar, input[data-live-search]')) return;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      if (changeForm && signature(changeForm) !== baseline) return;
      const url = new URL(form.action || location.href);
      url.search = new URLSearchParams(new FormData(form)).toString();
      url.searchParams.delete('p');
      url.searchParams.delete('page');
      sessionStorage.setItem('admin-search-focus', JSON.stringify({path:url.pathname,
        name:field.name, start:field.selectionStart, end:field.selectionEnd}));
      location.replace(url);
    }, 400);
  });
  try {
    const saved = JSON.parse(sessionStorage.getItem('admin-search-focus') || 'null');
    sessionStorage.removeItem('admin-search-focus');
    if (saved?.path === location.pathname) {
      const field = [...document.querySelectorAll('input')].find(input => input.name === saved.name);
      field?.focus();
      field?.setSelectionRange(saved.start, saved.end);
    }
  } catch (_) { /* Focus restoration must never block a page. */ }

  const notifications = document.getElementById('admin-notifications');
  const notificationDialog = document.getElementById('admin-notification-dialog');
  const messages = notifications?.querySelector('.messagelist');
  const restoringPost = messages && document.documentElement.classList.contains('admin-post-return');
  try {
    if (messages && typeof notificationDialog?.showModal === 'function') {
      notificationDialog.querySelector('.admin-notification-body').append(messages);
      notificationDialog.showModal();
    }
    if (restoringPost) {
      document.dispatchEvent(new Event('admin:restore-post-position'));
    }
  } finally {
    document.documentElement.classList.remove('admin-post-return');
  }
  if (restoringPost && notificationDialog?.open) {
    notificationDialog.querySelector('button[autofocus]')?.focus({preventScroll: true});
  }

  if (!changeForm || !settings?.enabled || !snapshot) return;
  const status = document.createElement('p');
  status.className = 'admin-autosave-status';
  status.setAttribute('role', 'status');
  status.textContent = `Automatic save every ${settings.minutes} minutes. Save is also available.`;
  changeForm.append(status);
  changeForm.addEventListener('submit', () => { blocked = true; });
  setInterval(async () => {
    if (saving || blocked || document.hidden || signature(changeForm) === baseline) return;
    if ([...changeForm.querySelectorAll('input[type="file"]')].some(field => field.files.length) ||
        changeForm.querySelector('input[name$="-DELETE"]:checked, input[name^="new-service-"]')) {
      status.textContent = 'Files, deletions and new services require the Save button.';
      return;
    }
    if (!changeForm.reportValidity()) return;
    saving = true;
    const sentSignature = signature(changeForm);
    const data = new FormData(changeForm);
    data.set(carrierToken ? 'carrier_snapshot' : '_autosave_snapshot', snapshot);
    status.textContent = 'Saving…';
    try {
      const response = await fetch(changeForm.action || location.href, {
        method:'POST', credentials:'same-origin', body:data,
        headers:{'X-Admin-Autosave':'1', 'Accept':'application/json'},
      });
      const result = await response.json();
      if (!response.ok || !result.saved) {
        blocked = true;
        status.textContent = result.error || 'Not saved. Use Save to review the form.';
      } else {
        snapshot = result.snapshot;
        if (carrierToken) carrierToken.value = snapshot;
        baseline = sentSignature;
        status.textContent = `Automatically saved at ${new Date().toLocaleTimeString()}.`;
      }
    } catch (_) {
      status.textContent = 'Could not save. Your changes remain on this screen; use Save or retry.';
    } finally { saving = false; }
  }, Math.max(1, settings.minutes) * 60000);
})();
