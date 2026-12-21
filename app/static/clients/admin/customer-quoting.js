let updatingCustomerAccess = false;

document.addEventListener('change', async (event) => {
    const checkbox = event.target;
    const form = document.getElementById('customer-quoting-form');
    if (!form || !checkbox.matches('input[type="checkbox"][data-quoting-url]')) {
        return;
    }

    // This checkbox saves independently of Django's bulk action selection.
    event.stopPropagation();
    if (updatingCustomerAccess) {
        checkbox.checked = !checkbox.checked;
        return;
    }

    form.action = checkbox.dataset.quotingUrl;
    form.elements.enabled.value = checkbox.checked ? 'yes' : 'no';
    form.elements.list_query.value = window.location.search.slice(1);
    const dialog = document.getElementById('admin-notification-dialog');
    // Changing access can move a customer under this filter or sort. Let Django
    // render the new results before showing the notice, so Close only dismisses it.
    const resultsMayMove = new URLSearchParams(window.location.search).has('quoting') ||
        document.querySelector('th.column-freight_account.sorted');
    if (resultsMayMove || typeof dialog?.showModal !== 'function') {
        form.requestSubmit();
        return;
    }

    const previouslyChecked = !checkbox.checked;
    updatingCustomerAccess = true;
    checkbox.setAttribute('aria-busy', 'true');
    let notice;
    try {
        const response = await fetch(form.action, {method: 'POST', body: new FormData(form)});
        const page = new DOMParser().parseFromString(await response.text(), 'text/html');
        notice = page.querySelector('#admin-notifications .messagelist');
        if (!response.ok || !notice) {
            throw new Error('Missing customer access result');
        }

        const updatedList = page.getElementById('changelist-form');
        const row = checkbox.closest('tr');
        const updatedCheckbox = updatedList?.querySelector(
            `[data-quoting-url="${CSS.escape(checkbox.dataset.quotingUrl)}"]`
        );
        if (updatedCheckbox) {
            checkbox.checked = updatedCheckbox.checked;
            const updatedAccount = updatedCheckbox.closest('tr').querySelector('.field-freight_account');
            row.querySelector('.field-freight_account').replaceWith(updatedAccount);
        } else if (notice.querySelector('.error')) {
            checkbox.checked = previouslyChecked;
        }
    } catch (_) {
        checkbox.checked = previouslyChecked;
        notice = document.createElement('ul');
        notice.className = 'messagelist';
        const message = document.createElement('li');
        message.className = 'error';
        message.textContent = 'Could not confirm calculator access. Refresh Customers to check the current status.';
        notice.append(message);
    } finally {
        checkbox.removeAttribute('aria-busy');
        updatingCustomerAccess = false;
    }

    dialog.querySelector('.admin-notification-body').replaceChildren(notice);
    dialog.showModal();
}, true);
