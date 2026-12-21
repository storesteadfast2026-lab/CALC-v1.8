(() => {
    'use strict';

    document.addEventListener('DOMContentLoaded', () => {
        const form = document.getElementById('customer-profile-form');
        if (!form) return;

        const list = document.getElementById('changelist-form');
        const rows = [...list.querySelectorAll('input.action-select')];
        const pageToggle = list.querySelector('#action-toggle');
        const page = JSON.parse(document.getElementById('customer-profile-page').textContent);
        const filtered = Object.entries(JSON.parse(document.getElementById('customer-profile-filtered').textContent));
        const all = document.getElementById('customer-profile-select-filtered');
        const clear = document.getElementById('customer-profile-clear');
        const status = document.getElementById('customer-profile-picked');
        const profiles = [...form.querySelectorAll('input[data-profile]')];
        const membership = JSON.parse(document.getElementById('customer-profile-membership').textContent);
        const assigned = new Map(profiles.map(profile => [
            profile.dataset.profile, new Set((membership[profile.dataset.profile] || []).map(String)),
        ]));
        const pending = new Map();
        const save = document.getElementById('customer-profile-save');
        const key = `customer-profile-selection:${location.pathname}:${form.dataset.user}`;
        let selected = new Map();
        let lastClickedRow = null;

        function restoreSelection() {
            try {
                const stored = JSON.parse(sessionStorage.getItem(key));
                selected = new Map(stored?.customers || []);
            } catch (_) { /* Storage can be unavailable. */ }
        }
        restoreSelection();

        function updateToolbar() {
            let checkedRows = 0;
            rows.forEach(row => {
                row.closest('tr').classList.toggle('selected', row.checked);
                if (row.checked) checkedRows += 1;
            });
            if (pageToggle) {
                pageToggle.checked = checkedRows === rows.length;
                pageToggle.indeterminate = checkedRows > 0 && checkedRows < rows.length;
            }
            const codes = [...selected.values()].sort();
            status.textContent = codes.length ? `${codes.length} selected · ${codes.join(', ')}` : 'No customers selected';
            all.disabled = !filtered.some(([id]) => !selected.has(id));
            clear.disabled = !codes.length && !checkedRows;
            for (const id of pending.keys()) {
                if (!selected.has(id)) pending.delete(id);
            }
            for (const checkbox of profiles) {
                const profileId = checkbox.dataset.profile;
                let count = 0;
                for (const id of selected.keys()) {
                    if (pending.get(id)?.get(profileId) ?? assigned.get(profileId).has(id)) count += 1;
                }
                checkbox.disabled = !selected.size;
                checkbox.checked = selected.size > 0 && count === selected.size;
                checkbox.indeterminate = count > 0 && count < selected.size;
            }
            save.disabled = !pending.size;
            try {
                sessionStorage.setItem(key, JSON.stringify({customers: [...selected]}));
            } catch (_) { /* Storage can be unavailable. */ }
        }

        function readPage() {
            rows.forEach(row => {
                if (!Object.hasOwn(page, row.value)) return;
                if (row.checked) selected.set(row.value, page[row.value]);
                else selected.delete(row.value);
            });
            updateToolbar();
        }

        function showSelection() {
            rows.forEach(row => {
                row.checked = selected.has(row.value);
            });
            updateToolbar();
        }

        pageToggle?.addEventListener('change', () => {
            rows.forEach(row => { row.checked = pageToggle.checked; });
            readPage();
        });
        list.addEventListener('change', event => {
            if (event.target.matches('input.action-select')) readPage();
        });
        list.addEventListener('click', event => {
            const row = event.target;
            if (!row.matches('input.action-select')) return;
            if (event.shiftKey && lastClickedRow) {
                const start = rows.indexOf(lastClickedRow);
                const end = rows.indexOf(row);
                rows.slice(Math.min(start, end), Math.max(start, end) + 1)
                    .forEach(item => { item.checked = row.checked; });
            }
            lastClickedRow = row;
        });
        all.addEventListener('click', () => {
            filtered.forEach(([id, code]) => selected.set(id, code));
            showSelection();
        });
        clear.addEventListener('click', () => {
            selected.clear();
            showSelection();
        });
        form.addEventListener('change', event => {
            const checkbox = event.target;
            const profileId = checkbox.dataset.profile;
            if (!assigned.has(profileId)) return;
            for (const customerId of selected.keys()) {
                const customerChanges = pending.get(customerId) || new Map();
                if (checkbox.checked === assigned.get(profileId).has(customerId)) {
                    customerChanges.delete(profileId);
                } else {
                    customerChanges.set(profileId, checkbox.checked);
                }
                if (customerChanges.size) pending.set(customerId, customerChanges);
                else pending.delete(customerId);
            }
            updateToolbar();
        });
        form.addEventListener('submit', event => {
            if (!pending.size || event.submitter !== save) {
                event.preventDefault();
                return;
            }
            form.querySelectorAll('input[name="customers"]').forEach(input => input.remove());
            selected.forEach((code, id) => {
                const input = document.createElement('input');
                input.type = 'hidden';
                input.name = 'customers';
                input.value = id;
                form.append(input);
            });
            const changes = [];
            for (const [customerId, customerChanges] of pending) {
                for (const [profileId, isAssigned] of customerChanges) {
                    changes.push([Number(customerId), Number(profileId), isAssigned]);
                }
            }
            form.elements.profile_changes.value = JSON.stringify(changes);
            updateToolbar();
        });
        window.addEventListener('pageshow', event => {
            if (event.persisted) {
                pending.clear();
                restoreSelection();
                showSelection();
            }
        });
        showSelection();
    });
})();
