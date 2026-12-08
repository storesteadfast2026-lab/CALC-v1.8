from django import forms
from django.utils.html import format_html


class UnitInputMixin:
    def __init__(self, unit, attrs=None):
        super().__init__(attrs=attrs)
        self.unit = unit

    def render(self, name, value, attrs=None, renderer=None):
        control = super().render(name, value, attrs, renderer)
        unit = format_html('<span class="numeric-unit-symbol">{}</span>', self.unit)
        leading, trailing = (unit, control) if self.unit == '$' else (control, unit)
        return format_html('<span class="numeric-unit-input">{}{}</span>', leading, trailing)


class NumericUnitInput(UnitInputMixin, forms.TextInput):
    def __init__(self, unit):
        super().__init__(unit, attrs={'inputmode': 'decimal'})


class NumericUnitNumberInput(UnitInputMixin, forms.NumberInput):
    pass


class UnitTextarea(UnitInputMixin, forms.Textarea):
    pass


class NumericUnitAdminMixin:
    numeric_units = {}

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        unit = self.numeric_units.get(db_field.name)
        if unit:
            kwargs.setdefault('widget', NumericUnitNumberInput(unit))
        return super().formfield_for_dbfield(db_field, request, **kwargs)
