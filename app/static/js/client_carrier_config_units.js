document.addEventListener('DOMContentLoaded', () => {
  const service = document.getElementById('id_carrier_service');
  const conversionUnit = document.querySelector('.field-cubic_conversion .numeric-unit-symbol');
  if (!service || !conversionUnit) return;

  function updateConversionUnit() {
    conversionUnit.textContent = service.selectedOptions[0]?.dataset.conversionUnit ?? '';
  }

  service.addEventListener('change', updateConversionUnit);
  updateConversionUnit();
});
