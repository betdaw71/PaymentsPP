"""Локальные KZT pay-in маршруты.

pandapay шлёт трансгран как C2C — до поиска солюшна читаем это как C2CKZT
и оставляем его на текущем каскаде C2CKZT.
Локальные card/phone каскады определяются самим payment system:
  C2C KZT   -> local card
  PHONEKZT  -> local phone
  C2CKZT    -> transgran
Whitelist мерчантов не нужен; отдельный remap оставляем только для pandapay.
"""
from django.conf import settings


def payin_c2c_kzt_as_c2ckzt_usernames() -> set[str]:
    raw = getattr(settings, "PAYIN_C2C_KZT_AS_C2CKZT_MERCHANTS", "pandapay") or ""
    return {p.strip().lower() for p in str(raw).split(",") if p.strip()}


def _merchant_username(merchant) -> str:
    user = getattr(merchant, "user", None)
    return (getattr(user, "username", None) or "").strip().lower()


def merchant_sends_c2c_kzt_as_transgran(merchant) -> bool:
    name = _merchant_username(merchant)
    return bool(name) and name in payin_c2c_kzt_as_c2ckzt_usernames()


def is_c2c_kzt_payment_system(payment_system) -> bool:
    if payment_system is None:
        return False
    name = (getattr(payment_system, "name", None) or "").strip().upper()
    c2c = (getattr(settings, "C2C_NAME", None) or "C2C").strip().upper()
    if name != c2c:
        return False
    currency = getattr(payment_system, "currency", None)
    symbol = (getattr(currency, "symbol", None) or "").strip().upper()
    return symbol == "KZT"


def is_local_kzt_payment_system(payment_system) -> bool:
    if payment_system is None:
        return False
    name = (getattr(payment_system, "name", None) or "").strip().upper()
    phone_name = (getattr(settings, "PHONE_KZT_PS_NAME", None) or "PHONEKZT").strip().upper()
    return bool(is_c2c_kzt_payment_system(payment_system) or name == phone_name)


def local_kzt_cascade_for(merchant, payment_system) -> dict[str, int] | None:
    """Локальный KZT card/phone определяется payment system, не merchant username."""
    if merchant is None or not is_local_kzt_payment_system(payment_system):
        return None
    if merchant_sends_c2c_kzt_as_transgran(merchant):
        return None
    from payments.astrum_client import astrum_local_trader_username
    from payments.nexus_client import nexus_local_trader_username
    from payments.patriotpay_client import patriotpay_local_trader_username
    from payments.prochub_client import prochub_trader_username

    # Patriot local (8.5%) самый дорогой — по умолчанию последний. Nexus local (8%) перед ним.
    return {
        astrum_local_trader_username(): 1,
        prochub_trader_username(): 2,
        nexus_local_trader_username(): 3,
        patriotpay_local_trader_username(): 4,
    }


def local_kzt_provider_groups(payment_system):
    """Группы Astrum, Prochub, Nexus local и Patriot local ровно на PS заявки."""
    from basics.models import PaymentDetailsGroup
    from payments.astrum_client import astrum_local_trader_username
    from payments.nexus_client import nexus_local_trader_username
    from payments.patriotpay_client import patriotpay_local_trader_username
    from payments.prochub_client import prochub_local_trader_username, prochub_trader_username

    names = [
        astrum_local_trader_username(),
        prochub_trader_username(),
        nexus_local_trader_username(),
        patriotpay_local_trader_username(),
        prochub_local_trader_username(),
    ]
    qs = PaymentDetailsGroup.objects.filter(
        trader__user__username__in=[name for name in names if name],
        status=1,
        in_active=True,
        work_type="by_card",
        trader__blocked=False,
    )
    ps_id = getattr(payment_system, "id", None)
    if ps_id:
        qs = qs.filter(payment_system_id=ps_id)
    return qs


def remap_payin_payment_system_id(data: dict, merchant) -> dict:
    """pandapay + C2C + KZT → C2CKZT той же валюты. Остальное без изменений."""
    if not isinstance(data, dict) or not merchant_sends_c2c_kzt_as_transgran(merchant):
        return data
    ps_id = data.get("payment_system")
    if not ps_id:
        return data
    from basics.models import PaymentSystem

    ps = (
        PaymentSystem.objects.select_related("currency")
        .filter(id=ps_id)
        .first()
    )
    if ps is None or not is_c2c_kzt_payment_system(ps):
        return data
    target_name = (getattr(settings, "C2CKZT_NAME", None) or "C2CKZT").strip()
    target = (
        PaymentSystem.objects.filter(name__iexact=target_name, currency_id=ps.currency_id)
        .order_by("id")
        .first()
    )
    if target is None or target.id == ps.id:
        return data
    data = dict(data)
    data["payment_system"] = target.id
    return data
