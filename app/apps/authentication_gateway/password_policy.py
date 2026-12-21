from unicodedata import category

from django.core.exceptions import ValidationError
from django.utils.translation import ngettext

from .models import LoginSecurityPolicy
from .services import (
    ADMINISTRATORS_GROUP,
    CUSTOMERS_GROUP,
    STEADFAST_USERS_GROUP,
    primary_access_group_for,
)


SUPER_USER_POLICY_GROUP = 'Super User'
PASSWORD_GROUPS = (
    ('steadfast', STEADFAST_USERS_GROUP),
    ('customers', CUSTOMERS_GROUP),
    ('administrators', ADMINISTRATORS_GROUP),
    ('superuser', SUPER_USER_POLICY_GROUP),
)
PASSWORD_REQUIREMENTS = (
    ('min_characters', 'Minimum characters'),
    ('min_digits', 'Minimum numbers'),
    ('min_symbols', 'Minimum symbols'),
)


def validate_group_password(password, group):
    if not group:
        return
    requirements = LoginSecurityPolicy.current().password_requirements.get(group, {})
    errors = []
    characters = requirements.get('min_characters', 0)
    digits = requirements.get('min_digits', 0)
    symbols = requirements.get('min_symbols', 0)
    if len(password) < characters:
        errors.append(ngettext('Use at least %d character.', 'Use at least %d characters.', characters) % characters)
    if sum(character.isdecimal() for character in password) < digits:
        errors.append(ngettext('Use at least %d number.', 'Use at least %d numbers.', digits) % digits)
    if sum(category(character)[0] in ('P', 'S') for character in password) < symbols:
        errors.append(ngettext('Use at least %d symbol.', 'Use at least %d symbols.', symbols) % symbols)
    if errors:
        raise ValidationError(errors)


class GroupPasswordValidator:
    def validate(self, password, user=None):
        if user is None:
            return
        if user.is_superuser:
            group = SUPER_USER_POLICY_GROUP
        elif hasattr(user, '_password_policy_group'):
            group = user._password_policy_group
        else:
            group = primary_access_group_for(user)
        validate_group_password(password, group)

    def get_help_text(self):
        return 'The password must meet the requirements for the user’s access group.'
