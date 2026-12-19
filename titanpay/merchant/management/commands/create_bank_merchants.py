from decimal import Decimal

from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from rest_framework.authtoken.models import Token

from basics.models import Balance, Currency, Language, PaymentSystem, TrafficType
from basics.utils import generate_address
from merchant.management.commands.create_merchant import generate_password
from merchant.models import Merchant, MerchantSolution
from payments.gazprom_checkout import is_gazprom_payment_system
from payments.models import APIKeys
from trade.models import Address

TRAFFIC_NAME = "Standard"
LIMITS = {
    "min_limit_in": Decimal("1000"),
    "max_limit_in": Decimal("500000"),
    "min_limit_out": Decimal("1000"),
    "max_limit_out": Decimal("500000"),
}

# username -> bank key -> pay-in and pay-out percent
MERCHANTS = (
    (
        "brabus",
        {"psb": Decimal("7.5"), "uralsib": Decimal("7.5"), "gazprom": Decimal("7.5")},
    ),
    (
        "Onyxpay",
        {"psb": Decimal("8.3"), "uralsib": Decimal("8.3"), "gazprom": Decimal("8.3")},
    ),
    (
        "payscrow",
        {"psb": Decimal("7"), "uralsib": Decimal("7.5"), "gazprom": Decimal("7.5")},
    ),
)

BANK_LABELS = {
    "psb": "PSB",
    "uralsib": "Uralsib",
    "gazprom": "Gazprom",
}

EXACT_NAMES = {
    "psb": {"psb", "промсвязьбанк", "промсвязь"},
    "uralsib": {"uralsib", "уралсиб"},
    "gazprom": {"gazprom", "gazprombank", "gpb", "газпром", "газпромбанк"},
}


def _norm(name):
    return (name or "").strip().lower().replace(" ", "").replace("-", "").replace("_", "")


def resolve_payment_system(bank_key, systems):
    exact = EXACT_NAMES[bank_key]
    matches = [ps for ps in systems if _norm(ps.name) in exact]
    if not matches and bank_key == "gazprom":
        matches = [ps for ps in systems if is_gazprom_payment_system(ps.name)]
    if not matches and bank_key == "uralsib":
        matches = [
            ps
            for ps in systems
            if "uralsib" in _norm(ps.name) or "уралсиб" in _norm(ps.name)
        ]
    if not matches and bank_key == "psb":
        matches = [ps for ps in systems if _norm(ps.name) == "psb" or _norm(ps.name).startswith("psb")]

    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        preferred = {
            "psb": "psb",
            "uralsib": "uralsib",
            "gazprom": "gazprombank",
        }[bank_key]
        preferred_matches = [ps for ps in matches if _norm(ps.name) == preferred]
        if len(preferred_matches) == 1:
            return preferred_matches[0]
        names = ", ".join(sorted(ps.name for ps in matches))
        raise CommandError(f"Several payment systems match {BANK_LABELS[bank_key]}: {names}")

    available = ", ".join(sorted(ps.name for ps in systems)) or "(none)"
    raise CommandError(
        f"Payment system for {BANK_LABELS[bank_key]} was not found among RUB methods: {available}"
    )


CREATE_NAMES = {
    "uralsib": "Uralsib",
    "gazprom": "Gazprombank",
}


def clone_payment_system(source, name):
    return PaymentSystem.objects.create(
        name=name,
        currency=source.currency,
        expired_time_in=source.expired_time_in,
        arbitrage_time_in=source.arbitrage_time_in,
        auto_close_amount=source.auto_close_amount,
        expired_time_out=source.expired_time_out,
        confirm_time_out=source.confirm_time_out,
        constrain_time_out=source.constrain_time_out,
        required_fields=source.required_fields or {},
        usdt_exchange_rate=source.usdt_exchange_rate,
        last_update=source.last_update,
        in_on=True,
        out_on=False,
        sbp_compatible=False,
    )


class Command(BaseCommand):
    help = (
        "Create brabus, Onyxpay and payscrow with PSB / Uralsib / Gazprom rates "
        "and print cabinet login, API token and private key once."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--check",
            action="store_true",
            help="Only resolve the three payment systems and print their names.",
        )

    def handle(self, *args, **options):
        currency = Currency.objects.filter(symbol="RUB").first()
        if currency is None:
            raise CommandError("Currency RUB not found")

        systems = list(PaymentSystem.objects.filter(currency=currency))
        psb = resolve_payment_system("psb", systems)
        resolved = {"psb": psb}
        missing = []
        for bank in ("uralsib", "gazprom"):
            try:
                resolved[bank] = resolve_payment_system(bank, systems)
            except CommandError:
                missing.append(bank)

        self.stdout.write("Payment systems:")
        self.stdout.write(f"  PSB -> {psb.name}")
        for bank in ("uralsib", "gazprom"):
            if bank in resolved:
                self.stdout.write(f"  {BANK_LABELS[bank]} -> {resolved[bank].name}")
            else:
                self.stdout.write(
                    f"  {BANK_LABELS[bank]} -> will create {CREATE_NAMES[bank]} from {psb.name}"
                )

        if options["check"]:
            return

        existing = [
            username
            for username, _rates in MERCHANTS
            if User.objects.filter(username=username).exists()
        ]
        if existing:
            raise CommandError(
                "These usernames already exist, nothing was created: " + ", ".join(existing)
            )

        for bank in missing:
            created = clone_payment_system(psb, CREATE_NAMES[bank])
            resolved[bank] = created
            self.stdout.write(f"Created payment system {created.name}")

        if len({ps.pk for ps in resolved.values()}) != 3:
            raise CommandError("PSB, Uralsib and Gazprom resolved to the same payment system")

        language = Language.objects.filter(name="English").first() or Language.objects.first()
        if language is None:
            raise CommandError("No language found. Run manage.py genbase first.")

        traffic, _created = TrafficType.objects.get_or_create(
            name=TRAFFIC_NAME,
            defaults={"risk_level": 0},
        )

        addresses = {}
        for username, _rates in MERCHANTS:
            addresses[username] = self._deposit_address(username)

        issued = []
        for username, rates in MERCHANTS:
            issued.append(
                self._create_merchant(
                    username=username,
                    rates=rates,
                    resolved=resolved,
                    language=language,
                    traffic=traffic,
                    address=addresses[username],
                )
            )

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Merchants created. Copy these credentials now."))
        for item in issued:
            self._print_credentials(item)

    def _deposit_address(self, username):
        try:
            address = generate_address()
        except Exception as exc:
            raise CommandError(
                f"Could not create a deposit address for {username} from the crypto service."
            ) from exc
        if not address:
            raise CommandError(f"Crypto service returned an empty deposit address for {username}")
        if len(address) > 42:
            raise CommandError(f"Deposit address for {username} must be at most 42 characters")
        return address

    def _create_merchant(self, username, rates, resolved, language, traffic, address):
        password = generate_password()
        try:
            validate_password(password)
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages)) from exc

        email = f"{username}@localhost"
        with transaction.atomic():
            user = User.objects.create(
                username=username,
                email=email,
                first_name=username,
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

            method_lines = []
            for bank, rate in rates.items():
                ps = resolved[bank]
                merchant.payment_systems.add(ps)
                for ftd in (False, True):
                    MerchantSolution.objects.create(
                        merchant=merchant,
                        payment_system=ps,
                        ftd=ftd,
                        status=1,
                        traffic=traffic,
                        mdr_in=rate,
                        mdr_out=rate,
                        autoclose_arbitrage=False,
                        **LIMITS,
                    )
                method_lines.append(f"{ps.name}: {rate}%")

            api_key = APIKeys.create(merchant=merchant)
            token = Token.objects.create(user=user)

        return {
            "username": username,
            "password": password,
            "email": email,
            "merchant_id": str(merchant.id),
            "token": token.key,
            "private_key": str(api_key.private_key),
            "methods": method_lines,
        }

    def _print_credentials(self, item):
        self.stdout.write("")
        self.stdout.write("=" * 48)
        self.stdout.write(item["username"])
        self.stdout.write("=" * 48)
        self.stdout.write("cabinet: https://avapay.cc")
        self.stdout.write(f"login: {item['username']}")
        self.stdout.write(f"password: {item['password']}")
        self.stdout.write(f"api token: {item['token']}")
        self.stdout.write(f"private key: {item['private_key']}")
        self.stdout.write(f"merchant id: {item['merchant_id']}")
        self.stdout.write("methods:")
        for line in item["methods"]:
            self.stdout.write(f"  {line}")
        self.stdout.write(
            f"limits: {LIMITS['min_limit_in']} – {LIMITS['max_limit_in']}"
        )
        self.stdout.write("Save the password and keys now. They are not stored in plain text.")
