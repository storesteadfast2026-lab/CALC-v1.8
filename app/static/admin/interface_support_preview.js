'use strict';

document.addEventListener('DOMContentLoaded', () => {
    const preview = document.querySelector('[data-support-message-preview]');
    if (!preview) {
        return;
    }

    const form = preview.closest('form');
    const defaults = JSON.parse(preview.dataset.supportMessagePreview);
    const fieldValue = (key) => form.elements.namedItem(key).value.trim();

    function showPreview() {
        const name = fieldValue('contact_name');
        const details = [fieldValue('contact_phone'), fieldValue('contact_email')]
            .filter(Boolean).join(' \u00b7 ');
        const rows = Object.entries(defaults).map(([key, [label, defaultText, defaultContact]]) => {
            let contact = name || defaultContact;
            if (details && key !== 'sku_search_label') {
                contact += ` (${details})`;
            }

            const title = document.createElement('strong');
            title.textContent = label;
            const message = document.createElement('span');
            const template = fieldValue(key) || defaultText;
            message.textContent = template.replaceAll('{contact}', () => contact);
            const row = document.createElement('p');
            row.append(title, document.createElement('br'), message);
            return row;
        });
        preview.replaceChildren(...rows);
    }

    const messageFields = Object.keys(defaults).map((key) => form.elements.namedItem(key));

    function fitMessageFields() {
        for (const field of messageFields) {
            field.style.height = '';
            const borderHeight = field.offsetHeight - field.clientHeight;
            field.style.height = `${field.scrollHeight + borderHeight}px`;
        }
    }

    form.addEventListener('input', () => {
        fitMessageFields();
        showPreview();
    });
    window.addEventListener('resize', fitMessageFields);
    fitMessageFields();
    showPreview();

    const testButton = form.querySelector('[data-ftp-test-url]');
    const testStatus = form.querySelector('[data-ftp-test-status]');
    if (!testButton || !testStatus) {
        return;
    }

    testButton.addEventListener('click', async () => {
        const recipient = form.elements.namedItem('ftp_report_recipient');
        if (!recipient.value.trim() || !recipient.checkValidity()) {
            testStatus.textContent = 'Enter a valid email recipient.';
            recipient.focus();
            return;
        }

        testButton.disabled = true;
        testStatus.textContent = 'Sending test email…';
        try {
            const response = await fetch(testButton.dataset.ftpTestUrl, {
                method: 'POST',
                body: new URLSearchParams({
                    csrfmiddlewaretoken: fieldValue('csrfmiddlewaretoken'),
                    ftp_report_recipient: recipient.value,
                    ftp_report_message: fieldValue('ftp_report_message'),
                }),
            });
            const result = await response.json();
            testStatus.textContent = result.message;
        } catch {
            testStatus.textContent = 'Could not send the test email.';
        } finally {
            testButton.disabled = false;
        }
    });
});
