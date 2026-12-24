"""melbet_smart: проверка, что канал готов к прод-запуску. Только чтение.

Сверяет кабинет, ключи, whitelist, метод psb / RUB и реквизиты,
которые роутинг PSB может выдать на минимальную сумму решения.
Заявку не создаёт и ничего не пишет в базу.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_check_melbet_smart.py

Другая сумма проверки: MELBET_SMART_CHECK_AMOUNT=5000
"""
from __future__ import annotations

import os
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib.auth.models import User
from django.urls import resolve
from django.urls.exceptions import Resolver404

from basics.models import PaymentDetails, PaymentDetailsGroup, PaymentSystem
from basics.shell_apply_melbet_smart_whitelist import DEFAULT_IPS
from merchant.models import Merchant, MerchantSolution
from payments.cascade_board import slot_positions
from payments.deal_margin import margin_ok_for_group
from payments.integrations.melbet.mapping import resolve_method_entry
from payments.integrations.melbet.models import MelbetIntegrationConfig
from payments.moonx_test_requisites import moonx_test_detail_allowed
from payments.psb_payform import _detail_bank, psb_requisite
from payments.psp_payin import is_psp_trader, trader_covers_inflow
from trade.models import InOrder
from trade.routing.ps_names import routing_payment_systems
from trade.routing.routeutils import get_teams_for_payment_systems
from trade.routing.transgran_requisite import detail_matches_order_geo
from trade.utils import choose_trader_in

MERCHANT = (os.environ.get("MERCHANT") or "melbet_smart").strip() or "melbet_smart"
PLACEHOLDER_OWNERS = frozenset({"vasl bank recipient", "dushanbe city recipient"})
EXPECTED_METHODS = ("psb", "psb_rub", "default_rub")


def _mask(value: str | None) -> str:
    text = (value or "").strip()
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) < 4:
        return "—"
    return f"***{digits[-4:]}"


def _money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))


def _probe_amount(solution: MerchantSolution | None) -> Decimal:
    raw = (os.environ.get("MELBET_SMART_CHECK_AMOUNT") or "").strip()
    if raw:
        try:
            amount = Decimal(raw)
        except InvalidOperation as exc:
            raise SystemExit(f"ERROR: MELBET_SMART_CHECK_AMOUNT не число: {raw}") from exc
        if amount <= 0:
            raise SystemExit("ERROR: MELBET_SMART_CHECK_AMOUNT должен быть больше нуля")
        return amount.quantize(Decimal("0.01"))
    if solution is not None and solution.min_limit_in:
        return _money(solution.min_limit_in)
    return Decimal("1000.00")


class Report:
    def __init__(self) -> None:
        self.failed: list[str] = []
        self.warned: list[str] = []

    def ok(self, text: str) -> None:
        print(f"  OK   {text}")

    def fail(self, text: str) -> None:
        self.failed.append(text)
        print(f"  FAIL {text}")

    def warn(self, text: str) -> None:
        self.warned.append(text)
        print(f"  WARN {text}")


def _check_urls(report: Report) -> None:
    for path in (
        "/api/v1/integrations/melbet_smart/deposit/",
        "/api/v1/integrations/melbet_smart/transactions/00000000-0000-0000-0000-000000000001/",
    ):
        try:
            resolve(path)
        except Resolver404:
            report.fail(f"нет маршрута {path}")
            return
    report.ok("маршруты deposit и status на месте")


def _check_page(report: Report) -> None:
    host = (getattr(settings, "PAYMENT_PAGE_URL", None) or "").strip()
    if not host:
        report.fail("PAYMENT_PAGE_URL пустой: redirect_url формы ПСБ не соберётся")
        return
    report.ok(f"платёжная форма https://pay.{host}/<id>")


def _solution_for(merchant: Merchant, ps: PaymentSystem, *, ftd: bool) -> MerchantSolution | None:
    return (
        MerchantSolution.objects.filter(
            merchant=merchant,
            payment_system=ps,
            ftd=ftd,
            status=1,
        )
        .select_related("traffic")
        .first()
    )


def _cascade_allows(trader, merchant, payment_system) -> bool:
    found = slot_positions(payment_system, merchant)
    if found is None:
        return True
    traders, teams = found
    if trader.id in traders:
        return True
    team_id = getattr(trader, "team_id", None)
    return bool(team_id and team_id in teams and not is_psp_trader(trader))


def _detail_skip(detail: PaymentDetails) -> str | None:
    if detail.status != 1:
        return "реквизит выключен"
    if detail.sberpay_enabled or detail.sbp_enabled:
        return "реквизит помечен SberPay/SBP"
    phone = (detail.phone or "").strip()
    card = (detail.card_number or "").strip()
    if not phone and not card:
        return "нет телефона и карты"
    if not detail_matches_order_geo(detail, "", "PSB"):
        return "гео реквизита не Таджикистан"
    return None


def _diagnose(merchant, payment_system, solution, amount: Decimal) -> None:
    route_ps = routing_payment_systems(payment_system)
    teams = set(get_teams_for_payment_systems(route_ps).values_list("id", flat=True))
    groups = (
        PaymentDetailsGroup.objects.filter(payment_system__in=route_ps)
        .select_related("trader", "trader__user", "trader__team", "trader__balance_usdt", "payment_system")
        .order_by("trader__user__username")
    )
    if not groups:
        print("  нет групп PSB / Vasl Bank / Dushanbe City Bank")
        return
    usd_need = amount / payment_system.get_rate() if payment_system.get_rate() else amount
    for group in groups:
        trader = group.trader
        username = trader.user.username if trader and trader.user_id else "?"
        reasons: list[str] = []
        if group.work_type != "by_card":
            reasons.append(f"work_type={group.work_type}")
        if group.status != 1:
            reasons.append(f"группа status={group.status}")
        if not group.in_active:
            reasons.append("группа in_active=0")
        if trader is None or trader.blocked:
            reasons.append("трейдер заблокирован или не задан")
        elif not moonx_test_detail_allowed(username, merchant, payment_system):
            reasons.append("тестовый трейдер moonx_test этому мерчанту не выдаётся")
        elif not _cascade_allows(trader, merchant, payment_system):
            reasons.append("трейдера нет в каскаде PSB")
        if trader is not None and trader.team_id not in teams and not is_psp_trader(trader):
            reasons.append("у команды нет ставки на PSB / Vasl / Dushanbe")
        if solution.traffic_id and not group.allowed_traffic.filter(id=solution.traffic_id).exists() and not is_psp_trader(trader):
            reasons.append(f"группа не принимает трафик {solution.traffic.name}")
        if not (group.min_amount_in <= amount <= group.max_amount_in):
            reasons.append(f"сумма вне лимита группы {group.min_amount_in}–{group.max_amount_in}")
        if (group.current_volume or 0) + amount > (group.limit_per_period or 0) and not is_psp_trader(trader):
            reasons.append("исчерпан лимит оборота группы")
        if trader is not None and not trader_covers_inflow(trader, usd_need):
            balance = getattr(getattr(trader, "balance_usdt", None), "amount", 0)
            reasons.append(f"мало USDT у трейдера: {balance}, нужно {usd_need:.2f}")
        if trader is not None:
            margin_ok, margin_skip = margin_ok_for_group(
                group,
                amount=amount,
                payment_system=payment_system,
                merchant=merchant,
            )
            if not margin_ok:
                reasons.append(margin_skip or "маржа ниже минимума")
        details = list(PaymentDetails.objects.filter(group=group).select_related("group", "group__payment_system"))
        live = [detail for detail in details if _detail_skip(detail) is None]
        if not live:
            reasons.append("нет активного телефона или карты")
        if reasons:
            print(f"  · {username} / {group.payment_system.name} / {group.owner or '—'}: " + "; ".join(reasons))
        else:
            banks = sorted({_detail_bank(detail) or "—" for detail in live})
            print(f"  · {username} / {group.payment_system.name}: свободных реквизитов {len(live)}, банки {', '.join(banks)}")


def run() -> dict:
    report = Report()
    print("=" * 60)
    print(f"Проверка {MERCHANT}: готовность к прод-запуску")
    print("=" * 60)

    _check_urls(report)
    _check_page(report)

    user = User.objects.filter(username__iexact=MERCHANT).first()
    if user is None:
        report.fail(f"пользователь {MERCHANT} не найден")
        return _finish(report, {})
    if not user.is_active:
        report.fail(f"пользователь {user.username} выключен")
    else:
        report.ok(f"пользователь {user.username} активен")

    merchant = Merchant.objects.filter(user=user).select_related("balance").first()
    if merchant is None:
        report.fail("кабинет мерчанта не создан")
        return _finish(report, {})
    report.ok(f"мерчант {merchant.id}")

    config = MelbetIntegrationConfig.objects.filter(merchant=merchant).first()
    if config is None:
        report.fail("нет MelbetIntegrationConfig — сначала shell_setup_melbet_smart.py")
        return _finish(report, {"merchant_id": str(merchant.id)})
    if not config.active:
        report.fail("интеграция Melbet выключена")
    else:
        report.ok("интеграция Melbet включена")
    if not (config.public_key or "").strip() or not (config.secret_key or "").strip():
        report.fail("пустой x-api-key или secret")
    else:
        report.ok(f"x-api-key задан, длина {len(config.public_key)}")
    if config.default_ftd:
        report.warn("default_ftd=1: депозит возьмёт FTD-решение")

    try:
        entry = resolve_method_entry(config, currency="RUB", method="psb")
    except ValueError as exc:
        report.fail(str(exc))
        entry = None
    else:
        if entry["payment_system"].upper() != "PSB" or entry["currency"] != "RUB":
            report.fail(f"method psb ведёт на {entry['payment_system']} / {entry['currency']}, нужен PSB / RUB")
        else:
            report.ok("method psb → PSB / RUB")
    method_map = config.method_map if isinstance(config.method_map, dict) else {}
    missing_aliases = [key for key in EXPECTED_METHODS if key not in method_map]
    if missing_aliases:
        report.warn("в method_map нет ключей: " + ", ".join(missing_aliases))

    if not config.whitelist_on:
        report.fail("whitelist выключен")
    else:
        allowed = {str(ip).strip() for ip in (config.whitelist_ips or []) if str(ip).strip()}
        missing_ips = [ip for ip in DEFAULT_IPS if ip not in allowed]
        if missing_ips:
            report.fail("в whitelist нет IP Melbet: " + ", ".join(missing_ips))
        else:
            report.ok(f"whitelist включён, IP Melbet на месте ({len(allowed)})")

    currency_ps = PaymentSystem.objects.filter(name="PSB", currency__symbol="RUB").first()
    if currency_ps is None:
        report.fail("нет PaymentSystem PSB / RUB")
        return _finish(report, {"merchant_id": str(merchant.id)})
    if not currency_ps.in_on:
        report.fail("PaymentSystem PSB выключен (in_on=0)")
    else:
        report.ok("PaymentSystem PSB включён")
    rate = currency_ps.get_rate()
    if rate is None or Decimal(rate) <= 1:
        report.fail(f"курс PSB непригоден: {rate}")
    else:
        report.ok(f"курс PSB {rate}")
    if not merchant.payment_systems.filter(id=currency_ps.id).exists():
        report.fail("PSB не подключён к мерчанту")
    else:
        report.ok("PSB подключён к мерчанту")

    ftd = bool(config.default_ftd)
    solution = _solution_for(merchant, currency_ps, ftd=ftd)
    if solution is None:
        report.fail(f"нет активного MerchantSolution PSB ftd={int(ftd)}")
        return _finish(report, {"merchant_id": str(merchant.id)})
    if solution.min_limit_in <= 0 or solution.max_limit_in < solution.min_limit_in:
        report.fail(f"лимиты решения непригодны: {solution.min_limit_in}–{solution.max_limit_in}")
    else:
        report.ok(
            f"решение ftd={int(solution.ftd)} mdr {solution.mdr_in}% "
            f"лимит {solution.min_limit_in}–{solution.max_limit_in} трафик {solution.traffic.name}"
        )
    other = _solution_for(merchant, currency_ps, ftd=not ftd)
    if other is None:
        report.warn(f"нет запасного решения ftd={int(not ftd)}")

    found = slot_positions(currency_ps, merchant)
    if found is None:
        report.warn("каскад PSB не сохранён: роутинг возьмёт любую команду со ставкой")
    else:
        traders, teams = found
        report.ok(f"каскад PSB: трейдеров {len(traders)}, команд {len(teams)}")

    amount = _probe_amount(solution)
    if amount < solution.min_limit_in or amount > solution.max_limit_in:
        report.fail(f"сумма проверки {amount} вне лимита решения")
        return _finish(report, {"merchant_id": str(merchant.id), "amount": str(amount)})

    traffic = solution.traffic
    active_orders = InOrder.objects.filter(
        status__name__in=["New", "Money sent by user"],
        amount=amount,
        solution__payment_system=currency_ps,
    )
    detail, usd_amount, _ps, success = choose_trader_in(
        amount,
        currency_ps,
        traffic,
        active_orders,
        0,
        merchant=merchant,
    )
    print(f"  пробная выдача {amount} RUB (~{Decimal(usd_amount):.2f} USDT)")
    if not success or detail is None:
        report.fail(f"роутинг не выдал реквизит на {amount} RUB")
        _diagnose(merchant, currency_ps, solution, amount)
        return _finish(report, {"merchant_id": str(merchant.id), "amount": str(amount), "allocated": False})

    group = detail.group
    trader = group.trader
    username = trader.user.username if trader and trader.user_id else "?"
    bank = _detail_bank(detail)
    payload = psb_requisite(detail)
    phone = (detail.phone or "").strip()
    card = (detail.card_number or "").strip()
    report.ok(
        f"реквизит выдан: {username}, {group.payment_system.name}, банк {bank or '—'}, "
        f"телефон {_mask(phone)}, карта {_mask(card)}"
    )
    owner = (group.owner or "").strip()
    if owner.lower() in PLACEHOLDER_OWNERS:
        report.fail(f"выдан слот из setup ({owner}), живой реквизит ещё не подставлен")
    if phone:
        digits = "".join(ch for ch in phone if ch.isdigit())
        if not (len(digits) == 12 and digits.startswith("992")):
            report.warn(f"телефон {_mask(phone)} не таджикский +992: форма ПСБ откроется без инструкции Васл")
    else:
        report.warn("у выданного реквизита нет телефона, только карта")
    if payload.get("bank") not in {"vasl", "dushanbe"} and "vasl" not in (bank or "").lower() and "dushanbe" not in (bank or "").lower():
        report.warn(f"банк реквизита «{bank or '—'}» не Vasl и не Dushanbe City")
    if not _cascade_allows(trader, merchant, currency_ps):
        report.fail("выданный трейдер не входит в каскад PSB")

    return _finish(
        report,
        {
            "merchant_id": str(merchant.id),
            "amount": str(amount),
            "allocated": True,
            "trader": username,
            "bank": bank,
            "detail_id": str(detail.id),
        },
    )


def _finish(report: Report, extra: dict) -> dict:
    print("-" * 60)
    ready = not report.failed
    if ready:
        print("ИТОГ: ГОТОВ")
    else:
        print("ИТОГ: НЕ ГОТОВ")
        for item in report.failed:
            print(f"  - {item}")
    if report.warned:
        print("замечания:")
        for item in report.warned:
            print(f"  - {item}")
    print("DONE")
    result = {"ready": ready, "failed": list(report.failed), "warned": list(report.warned)}
    result.update(extra)
    return result


if not str(__name__).startswith("basics."):
    _result = run()
    if not _result.get("ready"):
        raise SystemExit(1)
