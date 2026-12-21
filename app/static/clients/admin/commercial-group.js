(() => {
    'use strict';

    function setupForm(form) {
        const searchPanel = form.querySelector('[data-group-search]');
        const search = searchPanel.querySelector('input');
        const noMatches = searchPanel.querySelector('[data-group-search-status]');
        const existingGroup = form.elements.commercial_customer;
        const [placeholder, ...groups] = existingGroup.options;
        const create = form.querySelector('[data-new-group]');
        const {new_code: code, new_name: name, confirm_moves: confirm} = form.elements;
        const confirmation = form.querySelector('[data-group-confirm]');
        const moveList = form.querySelector('[data-group-moves]');
        const destination = form.querySelector('[data-group-destination]');
        const alreadyLinked = form.querySelector('[data-group-already-linked]');
        const save = form.querySelector('[type="submit"]');
        const customers = [...form.querySelectorAll('[data-customer-code]')];

        function updateReview(resetConfirmation = true) {
            const creating = create.open;
            search.disabled = existingGroup.disabled = creating;
            code.disabled = name.disabled = !creating;

            const target = creating
                ? code.value.trim() && name.value.trim() && code.value.trim() + ' \u00b7 ' + name.value.trim()
                : existingGroup.value && existingGroup.selectedOptions[0].textContent;
            const moving = target ? customers.filter(row => row.dataset.currentGroup
                && (creating || row.dataset.currentGroup !== existingGroup.value)) : [];

            if (confirmation) {
                if (resetConfirmation) confirm.checked = false;
                confirmation.hidden = confirm.disabled = !moving.length;
                destination.textContent = 'Move these customers to ' + (target || '') + '?';
                destination.hidden = !moving.length;
                moveList.replaceChildren(...moving.map(row => {
                    const item = document.createElement('li');
                    item.textContent = row.dataset.customerCode + ' from ' + row.cells[1].textContent.trim();
                    return item;
                }));
                moveList.hidden = !moving.length;
            }
            const unchanged = target && !creating
                && customers.every(row => row.dataset.currentGroup === existingGroup.value);
            alreadyLinked.hidden = !unchanged;
            save.disabled = !target || Boolean(unchanged) || (moving.length > 0 && !confirm.checked);
        }

        searchPanel.hidden = false;
        search.addEventListener('input', () => {
            const query = search.value.trim().toLocaleLowerCase();
            const selected = existingGroup.value;
            const matches = groups.filter(group => group.textContent.toLocaleLowerCase().includes(query));
            existingGroup.replaceChildren(placeholder, ...matches);
            existingGroup.value = matches.some(group => group.value === selected) ? selected : '';
            noMatches.hidden = matches.length > 0 || !query;
            if (selected !== existingGroup.value) updateReview();
        });
        existingGroup.addEventListener('change', () => updateReview());
        create.addEventListener('toggle', () => {
            updateReview();
            if (create.open) code.focus();
        });
        code.addEventListener('input', () => updateReview());
        name.addEventListener('input', () => updateReview());
        confirm?.addEventListener('change', () => updateReview(false));
        updateReview(false);
        return create.open ? code : search;
    }

    const standaloneForm = document.querySelector('[data-commercial-group-form]');
    if (standaloneForm) setupForm(standaloneForm);

    const dialog = document.getElementById('commercial-group-dialog');
    const list = document.getElementById('changelist-form');
    if (!list || typeof dialog?.showModal !== 'function') return;

    const body = document.getElementById('commercial-group-body');
    const status = document.getElementById('commercial-group-status');
    const cancel = document.getElementById('commercial-group-close');
    let pending = false;

    async function load(url, data) {
        pending = true;
        status.textContent = 'Working\u2026';
        status.focus();
        body.inert = true;
        try {
            const response = await fetch(url, {
                method: 'POST',
                body: data,
                headers: {'X-Commercial-Group-Dialog': '1'},
            });
            if (response.headers.get('X-Commercial-Group-Dialog') === '1') {
                body.innerHTML = await response.text();
                body.inert = false;
                status.textContent = '';
                cancel.hidden = true;
                const form = body.querySelector('[data-commercial-group-form]');
                const firstField = setupForm(form);
                const error = form.querySelector('.errornote, .errorlist');
                if (error) error.tabIndex = -1;
                (error || firstField).focus();
            } else if (response.headers.get('Content-Type')?.startsWith('application/json')) {
                const result = await response.json();
                if (result.redirect) {
                    window.location.assign(result.redirect);
                } else {
                    status.textContent = result.error;
                }
            } else {
                status.textContent = 'Could not open or save the commercial group. Try again.';
            }
        } catch (_) {
            status.textContent = 'Could not open or save the commercial group. Try again.';
        } finally {
            pending = false;
            body.inert = false;
        }
    }

    list.addEventListener('submit', event => {
        if (event.submitter?.name !== 'open_commercial_association') return;
        event.preventDefault();
        body.replaceChildren();
        cancel.hidden = false;
        dialog.showModal();
        const selected = [...list.querySelectorAll('input.action-select:checked')];
        if (!selected.length) {
            status.textContent = 'Select at least one customer on this page.';
            status.focus();
            return;
        }
        const data = new FormData();
        data.append('csrfmiddlewaretoken', list.elements.csrfmiddlewaretoken.value);
        data.append('open_commercial_association', '1');
        selected.forEach(row => data.append(row.name, row.value));
        load(list.action, data);
    });

    dialog.addEventListener('submit', event => {
        event.preventDefault();
        if (!pending) load(event.target.action, new FormData(event.target));
    });
    dialog.addEventListener('click', event => {
        if (pending) return;
        if (event.target === cancel || event.target.closest('[data-group-cancel]')) {
            event.preventDefault();
            dialog.close();
        }
    });
    dialog.addEventListener('cancel', event => {
        if (pending) event.preventDefault();
    });
})();
