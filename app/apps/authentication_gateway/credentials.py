"""Canonical credentials for web login and administration.

Existing password hashes stay unchanged until an administrator resets them.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.forms import AdminPasswordChangeForm, SetPasswordForm
from django.contrib.admin.forms import AdminPasswordChangeForm as OwnPasswordChangeForm
from django.core.exceptions import ValidationError


def uppercase_bound_data(args, kwargs, data_index=0):
    args = list(args)
    data = args[data_index] if len(args) > data_index else kwargs.get('data')
    if data is not None:
        data = data.copy()
        for name in ('username', 'password1', 'password2', 'new_password1', 'new_password2'):
            if name in data:
                data[name] = data[name].upper()
        if len(args) > data_index:
            args[data_index] = data
        else:
            kwargs['data'] = data
    return args, kwargs


class UppercaseCredentialsMixin:
    data_arg_index = 0

    def __init__(self, *args, **kwargs):
        args, kwargs = uppercase_bound_data(args, kwargs, self.data_arg_index)
        super().__init__(*args, **kwargs)
        for name in ('username', 'password1', 'password2', 'new_password1', 'new_password2'):
            if name in self.fields:
                self.fields[name].widget.attrs['data-uppercase'] = 'true'
                self.fields[name].help_text = str(self.fields[name].help_text or '') + ' Stored in uppercase.'

    def clean_username(self):
        username = get_user_model().normalize_username(self.cleaned_data['username']).upper()
        duplicates = get_user_model().objects.filter(username__iexact=username)
        if getattr(self.instance, 'pk', None):
            duplicates = duplicates.exclude(pk=self.instance.pk)
        # Python upper also handles Unicode expansions not covered by every DB's iexact.
        if duplicates.exists() or any(
            value.upper() == username for pk, value in
            get_user_model().objects.exclude(pk=getattr(self.instance, 'pk', None)).values_list('pk', 'username')
        ):
            raise ValidationError('A user with that username already exists.')
        return username


class UppercaseAdminPasswordChangeForm(UppercaseCredentialsMixin, AdminPasswordChangeForm):
    data_arg_index = 1


class UppercaseOwnPasswordChangeForm(UppercaseCredentialsMixin, OwnPasswordChangeForm):
    data_arg_index = 1

    def clean_old_password(self):
        password = self.cleaned_data['old_password']
        if self.user.check_password(password.upper()) or self.user.check_password(password):
            return password
        raise ValidationError(self.error_messages['password_incorrect'], code='password_incorrect')


class UppercaseSetPasswordForm(UppercaseCredentialsMixin, SetPasswordForm):
    data_arg_index = 1


class UppercaseModelBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get(get_user_model().USERNAME_FIELD)
        if username is None or password is None:
            return None
        canonical = get_user_model().normalize_username(username).upper()
        candidates = list(get_user_model().objects.filter(username__iexact=canonical)[:2])
        if not candidates:
            # Consistent Unicode matching, including pre-migration accounts.
            ids = [pk for pk, value in get_user_model().objects.values_list('pk', 'username')
                   if value.upper() == canonical]
            candidates = list(get_user_model().objects.filter(pk__in=ids)[:2])
        if len(candidates) != 1:
            get_user_model()().set_password(password)
            return None
        user = candidates[0]
        # Legacy keys require their exact original spelling until reset in Admin.
        matches = user.check_password(password.upper())
        if not matches and password != password.upper():
            matches = user.check_password(password)
        if matches and self.user_can_authenticate(user):
            return user
