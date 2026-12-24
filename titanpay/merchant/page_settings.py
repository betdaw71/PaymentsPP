"""Дизайн hosted payment page: платформа → мерчант → метод мерчанта."""
from __future__ import annotations

from django.conf import settings

DESIGN_AUTO = "auto"
DESIGN_CLASSIC = "classic"
DESIGN_MELBET = "melbet"
DESIGN_PIPAY = "pipay"
DESIGN_PSB = "psb"
DESIGN_GAZPROM = "gazprom"
DESIGN_ALFA = "alfa"

DESIGN_CODES = (DESIGN_AUTO, DESIGN_CLASSIC, DESIGN_MELBET, DESIGN_PIPAY, DESIGN_PSB, DESIGN_GAZPROM, DESIGN_ALFA)

DESIGN_TEMPLATES = {
    DESIGN_CLASSIC: "payment_page/pay.html",
    DESIGN_MELBET: "payment_page/pay_melbet.html",
    DESIGN_PIPAY: "payment_page/pay_pipay.html",
    DESIGN_PSB: "payment_page/pay_psb_mobcom.html",
    DESIGN_GAZPROM: "payment_page/pay_gazprom.html",
    DESIGN_ALFA: "payment_page/pay_alfa.html",
}

DESIGN_LABELS = {
    DESIGN_AUTO: "Авто (по методу)",
    DESIGN_CLASSIC: "AvaPay",
    DESIGN_MELBET: "Melbet",
    DESIGN_PIPAY: "PiPay / Ozon",
    DESIGN_PSB: "PSB dark",
    DESIGN_GAZPROM: "Газпромбанк",
    DESIGN_ALFA: "Альфа-Банк",
}


def design_choices(*, include_inherit: bool = False) -> list[dict[str, str]]:
    items = []
    if include_inherit:
        items.append({"value": "", "title": "Как на платформе"})
    for code in DESIGN_CODES:
        items.append({"value": code, "title": DESIGN_LABELS[code]})
    return items


def _normalize(code: str | None) -> str:
    raw = (code or "").strip().lower()
    if raw in DESIGN_CODES:
        return raw
    return ""


def default_design() -> str:
    from merchant.models import PlatformConfig

    stored = ""
    try:
        stored = _normalize(PlatformConfig.load().payment_page_design)
    except Exception:
        stored = ""
    if stored:
        return stored
    env = _normalize(getattr(settings, "PAYMENT_PAGE_DEFAULT_DESIGN", None) or DESIGN_AUTO)
    return env or DESIGN_AUTO


def set_default_design(code: str) -> str:
    from merchant.models import PlatformConfig

    chosen = _normalize(code) or DESIGN_AUTO
    cfg = PlatformConfig.load()
    cfg.payment_page_design = chosen
    cfg.save(update_fields=["payment_page_design"])
    return chosen


def merchant_design(merchant) -> str:
    chosen = _normalize(getattr(merchant, "payment_page_design", None) if merchant is not None else None)
    if chosen:
        return chosen
    return default_design()


def solution_for_payin(pay_in):
    from merchant.models import MerchantSolution

    order = getattr(pay_in, "order", None)
    solution = getattr(order, "solution", None) if order is not None else None
    if solution is not None:
        return solution
    merchant = getattr(pay_in, "merchant", None)
    ps = getattr(pay_in, "payment_system", None)
    if merchant is None or ps is None:
        return None
    qs = MerchantSolution.objects.filter(merchant=merchant, payment_system=ps, status=1)
    ftd = getattr(pay_in, "deferred_ftd", None)
    if ftd is not None:
        match = qs.filter(ftd=bool(ftd)).first()
        if match is not None:
            return match
    return qs.first()


def resolve_design_code(merchant, query_tpl: str | None = None, pay_in=None) -> str:
    override = _normalize(query_tpl)
    if override:
        return override
    if pay_in is not None:
        solution = solution_for_payin(pay_in)
        chosen = _normalize(getattr(solution, "payment_page_design", None) if solution is not None else None)
        if chosen:
            return chosen
        merchant = getattr(pay_in, "merchant", None) or merchant
    return merchant_design(merchant)


def preview_design_code(design: str | None) -> str:
    """Код шаблона для предпросмотра. auto/пусто → classic."""
    chosen = _normalize(design)
    if chosen in (DESIGN_CLASSIC, DESIGN_MELBET, DESIGN_PIPAY, DESIGN_PSB, DESIGN_GAZPROM, DESIGN_ALFA):
        return chosen
    return DESIGN_CLASSIC


def preview_template(design: str | None) -> str:
    return DESIGN_TEMPLATES[preview_design_code(design)]


def payment_page_template(pay_in, query_tpl: str | None = None) -> str:
    """Имя Django-шаблона. auto — текущая эвристика метода/мерчанта."""
    from django.core.exceptions import ObjectDoesNotExist

    from merchant.kzt_settlement import is_melbet_merchant
    from payments.psb_deeplinks import uses_psb_mobcom_page

    design = resolve_design_code(getattr(pay_in, "merchant", None), query_tpl, pay_in=pay_in)
    if design != DESIGN_AUTO:
        return DESIGN_TEMPLATES.get(design, DESIGN_TEMPLATES[DESIGN_CLASSIC])

    if uses_psb_mobcom_page(pay_in):
        return DESIGN_TEMPLATES[DESIGN_PSB]
    from payments.gazprom_checkout import is_gazprom_payment_system

    ps = getattr(pay_in, "payment_system", None)
    if is_gazprom_payment_system(getattr(ps, "name", None)):
        return DESIGN_TEMPLATES[DESIGN_GAZPROM]
    from payments.alfa_checkout import is_alfa_payment_system

    if is_alfa_payment_system(getattr(ps, "name", None)):
        return DESIGN_TEMPLATES[DESIGN_ALFA]
    try:
        if getattr(pay_in, "pipay_session", None) is not None:
            return DESIGN_TEMPLATES[DESIGN_PIPAY]
    except (ObjectDoesNotExist, AttributeError):
        pass
    merchant = getattr(pay_in, "merchant", None)
    if getattr(settings, "MELBET_PAYMENT_PAGE_ENABLED", True) and is_melbet_merchant(merchant):
        return DESIGN_TEMPLATES[DESIGN_MELBET]
    return DESIGN_TEMPLATES[DESIGN_CLASSIC]


def uses_psb_form_shell(pay_in, query_tpl: str | None = None) -> bool:
    """ПСБ → Васл / Душанбе при design=auto. Старая SPA-форма остаётся на ?tpl=psb-form."""
    from payments.psb_deeplinks import uses_psb_mobcom_page
    from payments.psb_payform import uses_psb_transgran_page

    design = resolve_design_code(getattr(pay_in, "merchant", None), query_tpl, pay_in=pay_in)
    if design != DESIGN_AUTO:
        return False
    if uses_psb_mobcom_page(pay_in):
        return False
    return uses_psb_transgran_page(pay_in)
