(() => {
  const form = document.querySelector('[data-profile-assignment]');
  if (!form) return;

  const search = form.querySelector('[data-assignment-search]');
  const carrierFilter = form.querySelector('[data-assignment-carrier]');
  const rows = [...form.querySelectorAll('[data-assignment-row]')];
  const choices = [...form.querySelectorAll('input[type="checkbox"]')];
  const selection = form.querySelector('[data-assignment-selection]');
  const selectFiltered = form.querySelector('[data-assignment-select-filtered]');
  const clear = form.querySelector('[data-assignment-clear]');
  const empty = form.querySelector('[data-assignment-empty]');
  const outsideFilter = form.querySelector('[data-assignment-outside-filter]');
  const normalize = (value) => value.trim().toLowerCase();
  let keepSelectedVisible = choices.some((choice) => choice.checked);
  let filteredChoices = [];

  function filterRows() {
    const query = normalize(search.value);
    const carrier = normalize(carrierFilter?.value ?? '');
    filteredChoices = [];
    let showingOutsideFilter = false;
    for (const row of rows) {
      const name = normalize(row.querySelector('[data-assignment-name]').textContent);
      const codes = normalize(row.querySelector('[data-assignment-codes]').textContent);
      const choice = row.querySelector('input[type="checkbox"]');
      const matches = name.includes(query) && codes.includes(carrier);
      const keepRow = keepSelectedVisible && choice?.checked;
      row.hidden = !matches && !keepRow;
      if (matches && choice) filteredChoices.push(choice);
      if (!matches && keepRow) showingOutsideFilter = true;
    }
    outsideFilter.hidden = !showingOutsideFilter;
    empty.hidden = !rows.length || rows.some((row) => !row.hidden);
    updateSelection();
  }

  function updateSelection() {
    const selected = choices.filter((choice) => choice.checked);
    selection.textContent = selected.length
      ? `${selected.length} selected · ${selected.map((choice) => choice.dataset.selectionLabel).join(', ')}`
      : 'No rows selected';
    clear.hidden = !selected.length;
    selectFiltered.disabled = filteredChoices.every((choice) => choice.checked);
  }

  function applyFilters() {
    keepSelectedVisible = false;
    filterRows();
  }

  search.addEventListener('input', applyFilters);
  carrierFilter?.addEventListener('input', applyFilters);
  form.addEventListener('change', filterRows);
  selectFiltered.addEventListener('click', () => {
    for (const choice of filteredChoices) choice.checked = true;
    updateSelection();
  });
  clear.addEventListener('click', () => {
    for (const choice of choices) choice.checked = false;
    filterRows();
    search.focus();
  });
  selectFiltered.hidden = false;
  selection.hidden = false;
  filterRows();
})();
