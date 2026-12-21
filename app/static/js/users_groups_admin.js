(() => {
    const dialog = document.querySelector('#account-editor');
    const frame = dialog.querySelector('iframe');
    const title = document.querySelector('#account-editor-title');
    const save = document.querySelector('#account-editor-save');
    const activeStatus = document.querySelector('#account-active-status');
    const scrollKey = 'users-groups-editor-scroll';
    let editorLink;
    let savedPosition;
    let submitter;

    function accountDialogUrl(url) {
        url.searchParams.set('_popup', '1');
        url.searchParams.set('_account_dialog', '1');
        return url.href;
    }

    if (history.state?.[scrollKey]) {
        const { [scrollKey]: position, ...state } = history.state;
        history.replaceState(state, '');
        window.addEventListener('load', () => window.scrollTo(position.x, position.y), { once: true });
    }

    const editorLinks = [
        '#groups-table a',
        '.account-section-heading .object-tools a.addlink',
        '#result_list .field-username a',
        '#result_list .field-email a',
    ].join(', ');

    document.addEventListener('click', (event) => {
        const link = event.target.closest(editorLinks);
        if (!link || event.defaultPrevented || event.button !== 0 ||
            event.ctrlKey || event.metaKey || event.shiftKey || event.altKey ||
            typeof dialog.showModal !== 'function') {
            return;
        }
        const url = new URL(link.href);
        if (url.origin !== location.origin) {
            return;
        }
        event.preventDefault();
        editorLink = link;
        savedPosition = { x: window.scrollX, y: window.scrollY };
        save.disabled = true;
        title.textContent = link.textContent.trim() || 'Edit user';
        frame.src = accountDialogUrl(url);
        dialog.showModal();
    });

    frame.addEventListener('load', () => {
        const page = frame.contentDocument;
        submitter = null;
        save.disabled = true;
        if (!dialog.open || !page) {
            return;
        }
        if (page.querySelector('#account-dialog-saved')) {
            history.replaceState({ ...history.state, [scrollKey]: savedPosition }, '');
            dialog.close();
            location.reload();
            return;
        }
        submitter = page.querySelector('.submit-row input[name="_save"]');
        if (submitter?.form) {
            submitter.form.action = accountDialogUrl(new URL(submitter.form.action));
            save.disabled = false;
            submitter.form.addEventListener('submit', () => { save.disabled = true; });
        }
        page.addEventListener('keydown', (event) => {
            if (event.key === 'Escape') {
                dialog.close();
            }
        });
        const passwordLink = page.querySelector('.field-password a');
        if (passwordLink) {
            passwordLink.target = '_blank';
            passwordLink.rel = 'noopener';
        }
    });

    save.addEventListener('click', () => {
        submitter?.form?.requestSubmit(submitter);
    });

    dialog.addEventListener('close', () => {
        if (dialog.open) {
            return;
        }
        frame.src = 'about:blank';
        editorLink?.focus({ preventScroll: true });
        if (savedPosition) {
            window.scrollTo(savedPosition.x, savedPosition.y);
        }
    });

    const token = document.querySelector('#changelist-form [name=csrfmiddlewaretoken]')?.value;
    for (const checkbox of document.querySelectorAll('[data-account-active]')) {
        if (!token || checkbox.dataset.userId === activeStatus.dataset.currentUser) {
            continue;
        }
        checkbox.disabled = false;
        checkbox.addEventListener('change', async () => {
            const requested = checkbox.checked;
            checkbox.disabled = true;
            activeStatus.textContent = '';
            try {
                const response = await fetch(checkbox.dataset.accountActive, {
                    method: 'POST',
                    headers: { 'X-CSRFToken': token },
                    body: new URLSearchParams({ active: requested ? '1' : '0' }),
                });
                const result = await response.json();
                if (!response.ok || typeof result.active !== 'boolean') {
                    throw new Error(result.error || 'Invalid response');
                }
                checkbox.checked = result.active;
            } catch {
                checkbox.checked = !requested;
                activeStatus.textContent = 'The account status could not be updated.';
            } finally {
                checkbox.disabled = false;
            }
        });
    }
})();
