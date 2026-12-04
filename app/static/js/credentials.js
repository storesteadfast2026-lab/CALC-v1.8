(() => {
  const normalize = field => {
    if (!field.matches('input[data-uppercase], input[name="username"]')) return;
    const start = field.selectionStart;
    const end = field.selectionEnd;
    field.value = field.value.toUpperCase();
    if (start !== null) field.setSelectionRange(start, end);
  };
  document.addEventListener('input', event => normalize(event.target));
  document.querySelectorAll('input[data-uppercase], input[name="username"]').forEach(normalize);
})();
