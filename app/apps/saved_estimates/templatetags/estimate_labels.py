from django import template

from ..services.presentation import named_results


register = template.Library()
register.filter('named_results', named_results)
