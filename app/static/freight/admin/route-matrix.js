document.addEventListener('click', (event) => {
    const button = event.target.closest('.route-matrix-toggle');
    if (!button) {
        return;
    }

    const detail = document.getElementById(button.getAttribute('aria-controls'));
    if (detail) {
        const expanded = detail.hidden;
        detail.hidden = !expanded;
        button.setAttribute('aria-expanded', String(expanded));
    }
});
