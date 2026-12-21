(() => {
    const form = document.getElementById('commercial-workspace-form');
    const state = JSON.parse(document.getElementById('commercial-workspace-state').textContent);
    const customers = new Map(state.customers.map(customer => [customer.id, customer]));
    const storageKey = `commercial-group:${location.pathname}:${form.dataset.user}`;
    const inputs = [...document.querySelectorAll('[data-commercial-customer]')];
    const all = document.getElementById('commercial-workspace-all');
    const count = document.getElementById('commercial-workspace-count');
    const clear = document.getElementById('commercial-workspace-clear');
    const review = document.getElementById('commercial-workspace-review');
    const selection = document.getElementById('commercial-workspace-selection');
    const save = document.getElementById('commercial-workspace-save');
    const confirm = document.getElementById('commercial-workspace-confirm');
    const confirmInput = document.getElementById('id_confirm_moves');
    const group = document.getElementById('id_commercial_customer');
    const groups = new Map(state.groups.map(item => [item.id, item]));
    const search = document.getElementById('commercial-workspace-group-search');
    const status = document.getElementById('commercial-workspace-search-status');
    const results = document.getElementById('commercial-workspace-results');
    const destination = document.getElementById('commercial-workspace-destination');
    const destinationName = document.getElementById('commercial-workspace-destination-name');
    const showCreate = document.getElementById('commercial-workspace-show-create');
    const createPanel = document.getElementById('commercial-workspace-new-group');
    const createName = document.getElementById('commercial-workspace-create-name');
    const createButton = createPanel?.querySelector('button[type="submit"]');

    let stored = [];
    try {
        stored = JSON.parse(sessionStorage.getItem(storageKey) || '[]');
    } catch (_) {
        // Selection is still available on the current page.
    }
    const previous = state.submitted ? state.selectedIds : stored;
    const selected = new Set(Array.isArray(previous) ? previous.filter(id => customers.has(id)) : []);

    function updateConfirmation() {
        const moving = [...selected].some(id => {
            const current = customers.get(id).groupId;
            return current && group.value && current !== group.value;
        });
        confirm.hidden = !moving;
        confirmInput.required = moving;
        if (!moving) confirmInput.checked = false;
    }

    function groupLabel(item) {
        return `${item.code} — ${item.name}`;
    }

    function chooseGroup(item) {
        group.value = item?.id || '';
        confirmInput.checked = false;
        renderDestination();
    }

    function renderDestination() {
        const item = groups.get(group.value);
        destination.hidden = !item;
        destinationName.textContent = item ? groupLabel(item) : '';
        save.disabled = !item || selected.size === 0;
        updateConfirmation();
    }

    function resultRow(label, detail, item) {
        const row = document.createElement('li');
        const title = document.createElement('strong');
        const description = document.createElement('span');
        const actions = document.createElement('div');
        title.textContent = label;
        description.textContent = detail;
        actions.className = 'commercial-workspace-result-actions';
        row.append(title, description, actions);
        if (item) {
            const use = document.createElement('button');
            use.type = 'button';
            use.className = 'button';
            use.textContent = 'Use group';
            use.addEventListener('click', () => chooseGroup(item));
            actions.append(use);
        }
        const edit = document.createElement(item?.editUrl ? 'a' : 'button');
        edit.textContent = 'Edit group';
        if (item?.editUrl) {
            edit.href = item.editUrl;
        } else {
            edit.type = 'button';
            edit.className = 'button';
            edit.disabled = true;
        }
        actions.append(edit);
        return row;
    }

    function renderSearch() {
        const query = search.value.trim().toLocaleLowerCase();
        const terms = query.split(/\s+/);
        const matches = item => terms.every(term => `${item.code} ${item.name}`.toLocaleLowerCase().includes(term));
        const rows = [];
        if (query) {
            for (const item of groups.values()) {
                if (matches(item)) rows.push(resultRow(groupLabel(item), 'Commercial group', item));
            }
            for (const customer of customers.values()) {
                if (!matches(customer)) continue;
                const item = groups.get(customer.groupId);
                rows.push(resultRow(`${customer.code} · ${customer.name}`,
                    item ? `Current group: ${groupLabel(item)}` : 'No commercial group', item));
            }
        }
        results.replaceChildren(...rows);
        results.hidden = !rows.length;
        status.textContent = query ? (rows.length ? `${rows.length} results` : 'No customers or groups found.') : '';
        if (showCreate) showCreate.hidden = !query || Boolean(rows.length) || !createPanel.hidden;
    }

    function setCreationVisible(visible) {
        if (!createPanel) return;
        createPanel.hidden = !visible;
        createName.disabled = !visible;
        createButton.disabled = !visible;
    }

    function render() {
        try {
            sessionStorage.setItem(storageKey, JSON.stringify([...selected]));
        } catch (_) {
            // Selection is still available on the current page.
        }
        for (const input of inputs) {
            input.checked = selected.has(input.dataset.commercialCustomer);
        }
        const filteredCount = state.filteredIds.filter(id => selected.has(id)).length;
        all.disabled = state.filteredIds.length === 0;
        all.checked = !all.disabled && filteredCount === state.filteredIds.length;
        all.indeterminate = filteredCount > 0 && !all.checked;
        count.textContent = selected.size ?
            `${selected.size} selected${filteredCount < selected.size ? ` · ${selected.size - filteredCount} outside current filters` : ''}` :
            'No customers selected';
        clear.disabled = review.hidden = selected.size === 0;
        review.tBodies[0].replaceChildren();
        for (const customer of customers.values()) {
            if (!selected.has(customer.id)) continue;
            const row = review.tBodies[0].insertRow();
            row.insertCell().textContent = `${customer.code} · ${customer.name}`;
            row.insertCell().textContent = customer.group;
        }
        confirmInput.checked = false;
        renderDestination();
    }

    for (const input of inputs) {
        input.addEventListener('change', () => {
            const id = input.dataset.commercialCustomer;
            if (input.checked) selected.add(id);
            else selected.delete(id);
            render();
        });
    }
    all.addEventListener('change', () => {
        for (const id of state.filteredIds) {
            if (all.checked) selected.add(id);
            else selected.delete(id);
        }
        render();
    });
    clear.addEventListener('click', () => {
        selected.clear();
        render();
    });
    document.getElementById('commercial-workspace-clear-group').addEventListener('click', () => chooseGroup(null));
    search.addEventListener('input', () => {
        setCreationVisible(false);
        renderSearch();
    });
    search.addEventListener('keydown', event => {
        if (event.key === 'Enter') event.preventDefault();
    });
    showCreate?.addEventListener('click', () => {
        createName.value = search.value.trim();
        setCreationVisible(true);
        showCreate.hidden = true;
        createName.focus();
    });
    document.getElementById('commercial-workspace-cancel-create')?.addEventListener('click', () => {
        setCreationVisible(false);
        renderSearch();
        search.focus();
    });
    createName?.addEventListener('keydown', event => {
        if (event.key !== 'Enter') return;
        event.preventDefault();
        form.requestSubmit(createButton);
    });
    form.addEventListener('submit', event => {
        if (createButton && event.submitter === createButton) {
            if (!createName.value.trim()) {
                event.preventDefault();
                createName.setCustomValidity('Enter a group name.');
                createName.reportValidity();
                createName.setCustomValidity('');
                return;
            }
        } else if (!selected.size || !groups.has(group.value)) {
            event.preventDefault();
            return;
        }
        selection.replaceChildren(...[...selected].map(id => {
            const input = document.createElement('input');
            input.type = 'hidden';
            input.name = form.dataset.selectionName;
            input.value = id;
            return input;
        }));
    });

    if (createPanel) setCreationVisible(!createPanel.hidden);
    const createdId = /^#commercial-group-(\d+)$/.exec(location.hash)?.[1];
    if (createdId && groups.has(createdId)) {
        chooseGroup(groups.get(createdId));
        history.replaceState(history.state, '', location.pathname + location.search);
    }
    render();
})();
