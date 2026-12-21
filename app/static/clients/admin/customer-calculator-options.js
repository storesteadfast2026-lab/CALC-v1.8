'use strict';

const calculatorOptions = document.querySelector('[data-calculator-options]');
if (calculatorOptions) {
    const mode = calculatorOptions.querySelector('[name="use_general_defaults"]');
    const general = calculatorOptions.querySelector('[data-general-options]');
    const custom = calculatorOptions.querySelector('[data-custom-options]');

    function showSelectedOptions() {
        const useGeneral = mode.value === 'True';
        general.hidden = !useGeneral;
        custom.hidden = useGeneral;
        for (const field of custom.querySelectorAll('input, textarea')) {
            field.disabled = useGeneral;
        }
    }

    mode.addEventListener('change', showSelectedOptions);
    showSelectedOptions();
}
