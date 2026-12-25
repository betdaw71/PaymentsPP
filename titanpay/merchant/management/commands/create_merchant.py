import secrets
import string

from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from basics.models import Balance, Language
from basics.utils import generate_address
from merchant.models import Merchant
from trade.models import Address


def generate_password(length=16):
    alphabet = string.ascii_letters + string.digits
    while True:
        password = ''.join(secrets.choice(alphabet) for _ in range(length))
        if (any(c.islower() for c in password)
                and any(c.isupper() for c in password)
                and any(c.isdigit() for c in password)):
            return password


class Command(BaseCommand):
    help = (
        'Create a merchant and print login credentials once. '
        'Example: python manage.py create_merchant --username xconnect'
    )

    def add_arguments(self, parser):
        parser.add_argument('--username', default='xconnect')
        parser.add_argument('--password', default='')
        parser.add_argument('--email', default='')
        parser.add_argument('--first-name', default='')
        parser.add_argument(
            '--address',
            default='',
            help='TRC-20 deposit address. If omitted, the crypto service creates one.',
        )
        parser.add_argument(
            '--reset-password',
            action='store_true',
            help='If the merchant already exists, set a new password and print it.',
        )

    def handle(self, *args, **options):
        username = options['username'].strip()
        if not username:
            raise CommandError('Username is required')

        email = options['email'].strip() or f'{username}@localhost'
        first_name = options['first_name'].strip() or username
        password = options['password'] or generate_password()

        try:
            validate_password(password)
        except ValidationError as exc:
            raise CommandError('; '.join(exc.messages)) from exc

        existing = User.objects.filter(username=username).first()
        if existing:
            if not hasattr(existing, 'merchant'):
                raise CommandError(f'User {username} exists and is not a merchant')
            if not options['reset_password']:
                raise CommandError(
                    f'Merchant {username} already exists. '
                    'Pass --reset-password to issue a new password.'
                )
            existing.set_password(password)
            existing.save(update_fields=['password'])
            self._print_credentials(username, password, existing.email, created=False)
            return

        address = options['address'].strip()
        if not address:
            try:
                address = generate_address()
            except Exception as exc:
                raise CommandError(
                    'Could not create a deposit address from the crypto service. '
                    'Pass --address with a TRC-20 address.'
                ) from exc
        if not address:
            raise CommandError('Crypto service returned an empty deposit address')
        if len(address) > 42:
            raise CommandError('Deposit address must be at most 42 characters')

        language = Language.objects.filter(name='English').first() or Language.objects.first()
        if language is None:
            raise CommandError('No language found. Run manage.py genbase first.')

        with transaction.atomic():
            user = User.objects.create(
                username=username,
                email=email,
                first_name=first_name,
                is_active=True,
            )
            user.set_password(password)
            user.save()
            balance = Balance.objects.create(type=0)
            frozen_balance = Balance.objects.create(type=1)
            merchant = Merchant.objects.create(
                user=user,
                language=language,
                balance=balance,
                frozen_balance=frozen_balance,
            )
            Address.objects.create(balance=merchant.balance, address_public=address)

        self._print_credentials(username, password, email, created=True)

    def _print_credentials(self, username, password, email, created):
        action = 'created' if created else 'password reset'
        self.stdout.write(self.style.SUCCESS(f'Merchant {action}'))
        self.stdout.write(f'username: {username}')
        self.stdout.write(f'password: {password}')
        self.stdout.write(f'email: {email}')
        self.stdout.write('Save the password now. It is not stored in plain text.')
