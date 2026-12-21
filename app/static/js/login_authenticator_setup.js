(function () {
  const key = document.getElementById('authenticator-setup-key');
  const button = document.getElementById('copy-authenticator-setup-key');
  const status = document.getElementById('authenticator-copy-status');

  button.addEventListener('click', async () => {
    try {
      if (navigator.clipboard) {
        await navigator.clipboard.writeText(key.value);
        status.textContent = 'Setup key copied.';
        return;
      }
    } catch {
      // Try browser selection if clipboard access was denied.
    }

    key.focus();
    key.select();
    let copied = false;
    try {
      copied = document.execCommand('copy');
    } catch {
      // Leave the key selected for manual copying.
    }
    if (copied) {
      button.focus();
    }
    status.textContent = copied ? 'Setup key copied.' : 'Setup key selected. Copy it manually.';
  });

  button.hidden = false;
})();
