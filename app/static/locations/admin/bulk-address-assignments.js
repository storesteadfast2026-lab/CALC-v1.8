(() => {
    const form = document.getElementById('address-assignments');
    const addresses = [...form.querySelectorAll('[data-address]')];
    const defaultButtons = [...form.querySelectorAll('[data-default]')];
    const assignmentState = JSON.parse(document.getElementById('address-assignment-state').textContent);
    const pending = new Map();
    const pendingDefaults = new Map();
    const storageKey = 'address-assignment-selection:' + location.pathname + ':' + form.dataset.user;

    const rows = [...form.querySelectorAll('[data-customer-row]')].map(row => ({
        element: row,
        checkbox: row.querySelector('input'),
        code: row.querySelector('[data-customer-code]').textContent,
        text: [...row.querySelectorAll('[data-customer-code], [data-customer-name]')]
            .map(cell => cell.textContent.toLowerCase()).join(' '),
    }));
    const search = document.getElementById('address-search');
    const selectAll = document.getElementById('address-select-all');
    const checkAll = document.getElementById('address-check-all');
    const clear = document.getElementById('address-clear');
    const save = document.getElementById('address-save');
    const selection = document.getElementById('address-selection');
    const empty = document.getElementById('address-empty');
    let lastClickedRow = null;

    function visibleRows() {
        const query = search.value.trim().toLowerCase();
        return rows.filter(row => row.text.includes(query));
    }

    function refresh() {
        const visible = visibleRows();
        const visibleSet = new Set(visible);
        rows.forEach(row => { row.element.hidden = !visibleSet.has(row); });
        const checked = rows.filter(row => row.checkbox.checked);
        const visibleChecked = visible.filter(row => row.checkbox.checked).length;
        selection.textContent = checked.length
            ? checked.length + ' selected · ' + checked.map(row => row.code).join(', ')
            : 'No customers selected';
        for (const row of rows) {
            row.element.classList.toggle('selected', row.checkbox.checked);
            if (!row.checkbox.checked) {
                pending.delete(row.checkbox.value);
                pendingDefaults.delete(row.checkbox.value);
            }
        }
        checkAll.checked = visible.length > 0 && visibleChecked === visible.length;
        checkAll.indeterminate = visibleChecked > 0 && !checkAll.checked;
        empty.hidden = visible.length > 0;
        checkAll.disabled = !visible.length;
        selectAll.disabled = !visible.length || checkAll.checked;
        clear.disabled = !checked.length;
        for (const address of addresses) {
            const id = Number(address.dataset.address);
            const assigned = checked.filter(row => {
                const customerId = row.checkbox.value;
                return pendingDefaults.get(customerId) === id ||
                    (pending.get(customerId)?.get(id) ?? hasAddress(customerId, id));
            }).length;
            address.checked = checked.length > 0 && assigned === checked.length;
            address.indeterminate = assigned > 0 && assigned < checked.length;
            address.disabled = !checked.length || address.hasAttribute('data-shared');
        }
        for (const button of defaultButtons) {
            const id = Number(button.dataset.default);
            const isDefault = checked.length > 0 && checked.every(row =>
                (pendingDefaults.get(row.checkbox.value) ?? assignmentState[row.checkbox.value].default) === id);
            button.textContent = isDefault ? 'Default' : 'Make default';
            button.disabled = !checked.length || isDefault;
        }
        save.disabled = !pending.size && !pendingDefaults.size;
        try {
            sessionStorage.setItem(storageKey, JSON.stringify(checked.map(row => row.checkbox.value)));
        } catch (_) { /* Storage can be unavailable. */ }
    }

    function hasAddress(customerId, addressId) {
        return assignmentState[customerId].address_ids.includes(addressId);
    }

    function selectAddress(customerId, addressId, assigned) {
        const changes = pending.get(customerId) || new Map();
        if (assigned === hasAddress(customerId, addressId)) changes.delete(addressId);
        else changes.set(addressId, assigned);
        if (changes.size) pending.set(customerId, changes);
        else pending.delete(customerId);
    }

    function selectVisible(checked) {
        visibleRows().forEach(row => { row.checkbox.checked = checked; });
        refresh();
    }

    search.addEventListener('input', refresh);
    for (const address of addresses) {
        address.addEventListener('change', () => {
            const id = Number(address.dataset.address);
            for (const row of rows.filter(row => row.checkbox.checked)) {
                const customerId = row.checkbox.value;
                if (!address.checked && pendingDefaults.get(customerId) === id) pendingDefaults.delete(customerId);
                selectAddress(customerId, id, address.checked);
            }
            refresh();
        });
    }
    for (const button of defaultButtons) {
        button.addEventListener('click', () => {
            const id = Number(button.dataset.default);
            for (const row of rows.filter(row => row.checkbox.checked)) {
                const customerId = row.checkbox.value;
                if (assignmentState[customerId].default === id) pendingDefaults.delete(customerId);
                else pendingDefaults.set(customerId, id);
                if (pending.get(customerId)?.get(id) === false) {
                    selectAddress(customerId, id, true);
                }
            }
            refresh();
        });
    }
    form.addEventListener('submit', event => {
        if (save.disabled || event.submitter !== save) {
            event.preventDefault();
            return;
        }
        const changes = [];
        for (const [customerId, items] of pending) {
            for (const [addressId, assigned] of items) {
                if (pendingDefaults.get(customerId) !== addressId) {
                    changes.push([Number(customerId), addressId, assigned ? 'add' : 'remove']);
                }
            }
        }
        for (const [customerId, addressId] of pendingDefaults) {
            changes.push([Number(customerId), addressId, 'default']);
        }
        form.elements.changes.value = JSON.stringify(changes);
    });
    for (const row of rows) {
        row.checkbox.addEventListener('click', event => {
            const visible = visibleRows();
            if (event.shiftKey && visible.includes(lastClickedRow)) {
                const start = visible.indexOf(lastClickedRow);
                const end = visible.indexOf(row);
                for (const item of visible.slice(Math.min(start, end), Math.max(start, end) + 1)) {
                    item.checkbox.checked = row.checkbox.checked;
                }
            }
            lastClickedRow = row;
        });
        row.checkbox.addEventListener('change', refresh);
    }
    checkAll.addEventListener('change', () => selectVisible(checkAll.checked));
    selectAll.addEventListener('click', () => selectVisible(true));
    clear.addEventListener('click', () => {
        rows.forEach(row => { row.checkbox.checked = false; });
        refresh();
    });

    try {
        const selected = new Set(JSON.parse(sessionStorage.getItem(storageKey)));
        rows.forEach(row => { row.checkbox.checked = selected.has(row.checkbox.value); });
    } catch (_) { /* Storage can be unavailable. */ }
    refresh();
})();
