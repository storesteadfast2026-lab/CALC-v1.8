document.addEventListener('DOMContentLoaded', () => {
  const group = document.getElementById('id_primary_access_group');
  const scope = document.getElementById('id_calculator_client_scope');
  const customer = document.getElementById('id_calculator_client');
  const superUser = document.getElementById('id_is_superuser');
  const clientsRow = group?.form.querySelector('.field-calculator_allowed_clients');
  if (!group || !scope || !customer || !clientsRow) return;

  const scopeRow = scope.closest('.form-row');
  const customerRow = customer.closest('.form-row');
  const canEditCustomer = !customer.disabled;

  function updateClientFields() {
    const showScope = !superUser?.checked && group.value === 'Steadfast Users';
    const showCustomer = !superUser?.checked && group.value === 'Customers';
    scopeRow.style.display = showScope ? '' : 'none';
    clientsRow.style.display = showScope && scope.value === 'SELECTED_CLIENTS' ? '' : 'none';
    customerRow.style.display = showCustomer ? '' : 'none';
    customer.disabled = !canEditCustomer || !showCustomer;
  }

  group.addEventListener('change', updateClientFields);
  scope.addEventListener('change', updateClientFields);
  superUser?.addEventListener('change', updateClientFields);
  updateClientFields();
});
