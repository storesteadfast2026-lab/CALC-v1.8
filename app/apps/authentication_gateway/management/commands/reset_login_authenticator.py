from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from ...login_security import key_fingerprint
from ...models import LoginAuthenticator


class Command(BaseCommand):
    help = 'Reset a user’s two-step authenticator so they can enroll again after entering their password.'

    def add_arguments(self, parser):
        parser.add_argument('username')

    def handle(self, *args, **options):
        user = get_user_model().objects.filter(username=options['username']).first()
        if user is None or not LoginAuthenticator.objects.filter(user=user).update(
            nonce=uuid4(), key_fingerprint=key_fingerprint(settings.SECRET_KEY),
            last_step=-1, failed_attempts=0, blocked_until=None,
        ):
            raise CommandError('No authenticator was found for that username.')
        self.stdout.write(self.style.SUCCESS('Authenticator reset. The account can enroll at the next sign-in.'))

