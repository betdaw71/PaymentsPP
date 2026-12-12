from __future__ import annotations

import contextvars
import re
from html import escape

from exchange_bot.catalog import asset_label
from exchange_bot.config import Settings
from exchange_bot.models import Order, User
from exchange_bot.money import format_crypto, format_rub

_bound: contextvars.ContextVar = contextvars.ContextVar("exchange_screen_settings", default=None)


def bind(settings: Settings) -> None:
    _bound.set(settings)


def _screen(key: str, fallback: str, settings: Settings | None = None, **fields: object) -> str:
    source = settings if settings is not None else _bound.get()
    raw = ""
    if source is not None:
        raw = str((getattr(source, "screens", None) or {}).get(key) or "")
    if not raw.strip():
        return fallback
    values = {name: "" if value is None else str(value) for name, value in fields.items()}

    def replace(match: re.Match) -> str:
        return values.get(match.group(1), match.group(0))

    return re.sub(r"\{([A-Za-z0-9_]+)\}", replace, raw)

CANCEL_REASONS = (
    ("no_requisite", "Бот не выдал реквизиты"),
    ("bad_requisite", "Реквизиты не подошли для оплаты"),
    ("bad_amount", "Неверная сумма к пополнению в валюте"),
    ("bad_wallet", "Неверно указан кошелек для пополнения"),
)

STATUS_LABELS = {
    "matching": "подбор реквизитов",
    "awaiting_payment": "ожидает оплату",
    "user_paid": "клиент отметил оплату",
    "payout_queued": "оплата получена, отправка в очереди",
    "sending": "отправка в сеть",
    "completed": "исполнена",
    "cancelled": "отменена",
    "failed": "отклонена",
    "expired": "истекла",
}


def start_text(settings: Settings) -> str:
    lines = [
        f"<b>{escape(settings.brand)}</b>",
        "Обмен валюты 24/7!",
        "/start — перезапуск бота.",
    ]
    if settings.rules_url:
        lines.append(f'Правила — <a href="{escape(settings.rules_url)}">{escape(settings.rules_url)}</a>')
    lines.append("")
    lines.append("Выберите раздел в меню снизу.")
    lines.append("«Обмен» — купить криптовалюту за рубли.")
    lines.append("Продажа криптовалюты идёт через оператора.")
    return _screen("start", "\n".join(lines), settings, brand=escape(settings.brand))


def operation_text(settings: Settings) -> str:
    fallback = (
        f"<b>{escape(settings.brand)}</b>\n"
        "Обмен валюты 24/7\n\n"
        "Какую операцию Вы хотите совершить?"
    )
    return _screen("exchange", fallback, settings, brand=escape(settings.brand))


def sell_text() -> str:
    settings = _bound.get()
    brand = escape(settings.brand) if settings is not None else ""
    return _screen("sell", "Чтобы продать криптовалюту, напишите нашему оператору", settings, brand=brand)


def amount_prompt(asset: str, network: str, rub_min, rub_max, crypto_min, crypto_max, precision: int) -> str:
    label = asset_label(asset, network)
    fallback = (
        "Ваша заявка:\n\n"
        "Операция: Покупка\n"
        f"Валюта: {escape(label)}\n\n"
        "🔹 Введите сумму в Рублях!\n"
        f"от {format_rub(rub_min)} Рублей\n"
        f"до {format_rub(rub_max)} Рублей\n\n"
        f"🔸 Или введите сумму в {escape(asset)}!\n"
        f"от {format_crypto(crypto_min, precision)} {escape(asset)}\n"
        f"до {format_crypto(crypto_max, precision)} {escape(asset)}"
    )
    return _screen(
        "amount",
        fallback,
        label=escape(label),
        rub_min=format_rub(rub_min),
        rub_max=format_rub(rub_max),
        asset=escape(asset),
        crypto_min=format_crypto(crypto_min, precision),
        crypto_max=format_crypto(crypto_max, precision),
    )


def bad_amount_text(asset: str, network: str, rub_min, rub_max, crypto_min, crypto_max, precision: int) -> str:
    return "Сумма вне доступного диапазона.\n\n" + amount_prompt(
        asset, network, rub_min, rub_max, crypto_min, crypto_max, precision
    )


def ambiguous_text(raw: str, asset: str) -> str:
    return f"Сумма {escape(raw)} подходит и для рублей, и для {escape(asset)}. Что вы имели в виду?"


def calc_text(asset: str, network: str, rate, rub_min, rub_max, crypto_min, crypto_max, precision: int) -> str:
    label = asset_label(asset, network)
    return (
        f"Курс покупки {escape(label)}: <b>{format_rub(rate)} RUB</b> за 1 {escape(asset)}\n"
        f"Лимит: {format_rub(rub_min)}–{format_rub(rub_max)} RUB "
        f"({format_crypto(crypto_min, precision)}–{format_crypto(crypto_max, precision)} {escape(asset)})\n\n"
        "Отправьте сумму сообщением."
    )


def wallet_text(asset: str, network: str, crypto, precision: int) -> str:
    label = asset_label(asset, network)
    fallback = (
        "Ваша заявка:\n\n"
        "Операция: Покупка\n"
        f"Валюта: {escape(label)}\n"
        f"Кол-во: {format_crypto(crypto, precision)} {escape(asset)}\n\n"
        "🔸 Укажите кошелек!"
    )
    return _screen(
        "wallet",
        fallback,
        label=escape(label),
        crypto=format_crypto(crypto, precision),
        asset=escape(asset),
    )


def bad_wallet_text(network: str) -> str:
    return f"Похоже, адрес не подходит для {escape(network)}. Проверьте его и отправьте снова."


def methods_text(offers: list[dict], hidden_count: int) -> str:
    lines = [
        "🔸 Для оплаты по Вашей заявке на данный момент доступны следующие методы оплаты:",
        "",
    ]
    for offer in offers:
        lines.append(f"— {escape(offer['title'])}")
    lines.extend(
        [
            "",
            "Уведомляем, что для каждого метода предусмотрен свой лимит по сумме.",
        ]
    )
    if hidden_count:
        lines.append(
            "Отсутствие других методов в списке говорит о том, что их лимиты временно выше "
            "и не подходят для указанной вами суммы."
        )
        lines.append("")
        lines.append("❗ Для получения дополнительных методов оплаты рекомендуем увеличить сумму сделки. ❗")
    note = ""
    if hidden_count:
        note = (
            "Отсутствие других методов в списке говорит о том, что их лимиты временно выше "
            "и не подходят для указанной вами суммы.\n\n"
            "❗ Для получения дополнительных методов оплаты рекомендуем увеличить сумму сделки. ❗"
        )
    methods = "\n".join(f"— {escape(offer['title'])}" for offer in offers)
    return _screen("methods", "\n".join(lines), methods=methods, limits_note=note)


def no_methods_text() -> str:
    return (
        "Сейчас нет способов оплаты под эту сумму. "
        "Измените сумму или напишите оператору."
    )


def confirm_text(draft: dict, bonus, payable) -> str:
    label = asset_label(draft["asset"], draft["network"])
    method = _method_label(draft)
    lines = [
        "👀 Проверьте и подтвердите Ваши данные!",
        "",
        "Ваша заявка:",
        "",
        "Операция: Покупка",
        f"Валюта: {escape(label)}",
        f"Кол-во: {escape(str(draft['crypto_amount']))} {escape(draft['asset'])}",
        f"Способ оплаты: {escape(method)}",
        f"Кошелек: <code>{escape(draft['wallet'])}</code>",
    ]
    if draft.get("use_bonuses"):
        lines.append(f"Бонусы: −{format_rub(bonus)} RUB")
        lines.append(f"К оплате с учётом бонусов: {format_rub(payable)} RUB")
    lines.extend(
        [
            "",
            '📍 Используйте «Бонусы»',
            '✅ Чтобы продолжить, нажмите «Подтвердить»',
            '🔄 Если вы допустили ошибку, нажмите «Заново»',
            "",
            "❗ Нажав кнопку «Подтвердить», Вы автоматически соглашаетесь с условиями сделки!",
        ]
    )
    bonus_line = ""
    if draft.get("use_bonuses"):
        bonus_line = f"Бонусы: −{format_rub(bonus)} RUB\nК оплате с учётом бонусов: {format_rub(payable)} RUB"
    return _screen(
        "confirm",
        "\n".join(lines),
        label=escape(label),
        crypto=escape(str(draft["crypto_amount"])),
        asset=escape(draft["asset"]),
        method=escape(method),
        wallet=escape(draft["wallet"]),
        bonus_line=bonus_line,
    )


def _method_label(draft: dict) -> str:
    if draft.get("bank"):
        return f"Оплата с {draft['bank']}"
    offers = draft.get("offers") or []
    index = draft.get("method_index")
    if index is None or index >= len(offers):
        return "—"
    return offers[index]["title"]


def matching_text(order: Order) -> str:
    method = order.method_title or "—"
    if order.bank:
        method = f"Оплата с {order.bank}"
    precision = _precision(order)
    fallback = (
        f"Ваша заявка: №{order.public_no}\n\n"
        "⚠️ Подбираем для Вас реквизиты, они появятся здесь!\n"
        "Мы пришлем дополнительное уведомление!\n\n"
        f"Вы получите: {format_crypto(order.crypto_amount, precision)} {escape(order.asset)}\n"
        f"Способ оплаты: {escape(method)}\n"
        f"Ваш кошелек: <code>{escape(order.wallet)}</code>\n\n"
        "❌ Если Вы хотите отменить заявку, нажмите «Отмена»!"
    )
    return _screen(
        "matching",
        fallback,
        order_no=str(order.public_no),
        crypto=format_crypto(order.crypto_amount, precision),
        asset=escape(order.asset),
        method=escape(method),
        wallet=escape(order.wallet),
    )


def payment_text(order: Order, settings: Settings) -> str:
    precision = _precision(order)
    method = order.requisite_method_title or order.method_title or "—"
    lines = [
        "🔴 <b>НЕВЕРНАЯ / НЕСВОЕВРЕМЕННАЯ ОПЛАТА ВЛЕЧЕТ ЗА СОБОЙ НЕОБРАТИМУЮ ПОТЕРЮ СРЕДСТВ!</b>",
    ]
    if order.pay_amount < order.original_pay_amount:
        lines.extend(
            [
                "",
                "🎁 Вы получили скидку на обмен! 🎁",
                f"К оплате <b>{format_rub(order.pay_amount)} RUB</b>, вместо {format_rub(order.original_pay_amount)} RUB.",
            ]
        )
    elif order.pay_amount > order.original_pay_amount:
        lines.extend(
            [
                "",
                "Сумма к оплате пересчитана провайдером.",
                f"К оплате <b>{format_rub(order.pay_amount)} RUB</b> (было {format_rub(order.original_pay_amount)} RUB).",
            ]
        )
    lines.extend(
        [
            "",
            f"⚠️ Для завершения сделки оплатите <b>{format_rub(order.pay_amount)} RUB</b> "
            f"в течение <b>{settings.payment_ttl_minutes} минут</b> на счёт {escape(settings.brand)}:",
            "",
            f"Банк: {escape(order.bank or 'unknown')}",
            f"Получатель: {escape(order.recipient or '—')}",
        ]
    )
    if order.card_number:
        lines.append(f"Карта: <code>{escape(order.card_number)}</code>")
    if order.phone:
        lines.append(f"Телефон: <code>{escape(order.phone)}</code>")
    if order.account:
        lines.append(f"Счёт: <code>{escape(order.account)}</code>")
    if order.qr_url:
        lines.append(f'QR: <a href="{escape(order.qr_url)}">{escape(order.qr_url)}</a>')
    if order.payment_url and order.payment_url != order.qr_url:
        lines.append(f'Ссылка: <a href="{escape(order.payment_url)}">{escape(order.payment_url)}</a>')
    lines.extend(
        [
            "",
            f"Вы получите: {format_crypto(order.crypto_amount, precision)} {escape(order.asset)}",
            f"Способ оплаты: {escape(method)}",
            f"Ваш кошелек: <code>{escape(order.wallet)}</code>",
            "",
            f"Заявка №{order.public_no}",
            "",
            "✅ После оплаты нажмите «Я оплатил» и ожидайте ответ от бота!",
            "❌ Если Вы хотите отменить заявку, нажмите «Отмена»!",
        ]
    )
    requisites = []
    if order.card_number:
        requisites.append(f"Карта: <code>{escape(order.card_number)}</code>")
    if order.phone:
        requisites.append(f"Телефон: <code>{escape(order.phone)}</code>")
    if order.account:
        requisites.append(f"Счёт: <code>{escape(order.account)}</code>")
    if order.qr_url:
        requisites.append(f'QR: <a href="{escape(order.qr_url)}">{escape(order.qr_url)}</a>')
    if order.payment_url and order.payment_url != order.qr_url:
        requisites.append(f'Ссылка: <a href="{escape(order.payment_url)}">{escape(order.payment_url)}</a>')
    extra = ""
    if order.pay_amount < order.original_pay_amount:
        extra = (
            f"\n🎁 Вы получили скидку на обмен! 🎁\n"
            f"К оплате <b>{format_rub(order.pay_amount)} RUB</b>, вместо {format_rub(order.original_pay_amount)} RUB.\n"
        )
    elif order.pay_amount > order.original_pay_amount:
        extra = (
            "\nСумма к оплате пересчитана провайдером.\n"
            f"К оплате <b>{format_rub(order.pay_amount)} RUB</b> (было {format_rub(order.original_pay_amount)} RUB).\n"
        )
    return _screen(
        "payment",
        "\n".join(lines),
        settings,
        brand=escape(settings.brand),
        pay_amount=format_rub(order.pay_amount),
        ttl=str(settings.payment_ttl_minutes),
        extra=extra,
        bank=escape(order.bank or "unknown"),
        recipient=escape(order.recipient or "—"),
        requisites="\n".join(requisites),
        crypto=format_crypto(order.crypto_amount, precision),
        asset=escape(order.asset),
        method=escape(method),
        wallet=escape(order.wallet),
        order_no=str(order.public_no),
    )


def user_paid_text(order: Order, provider_notified: bool) -> str:
    lines = [
        f"Заявка №{order.public_no}: отметку «Я оплатил» приняли.",
        "Ожидаем подтверждение от платёжного провайдера. Криптовалюта уйдёт на кошелёк после него.",
    ]
    if not provider_notified:
        lines.append("Провайдера уведомить не удалось. Заявка сохранена, поддержка её видит.")
    return _screen("user_paid", "\n".join(lines), order_no=str(order.public_no))


def provider_paid_text(order: Order) -> str:
    precision = _precision(order)
    return (
        f"Оплата по заявке №{order.public_no} получена.\n"
        f"{format_crypto(order.crypto_amount, precision)} {escape(order.asset)} поставлены в очередь на отправку "
        f"на <code>{escape(order.wallet)}</code>."
    )


def payout_pending_text(order: Order) -> str:
    precision = _precision(order)
    fallback = (
        f"Оплата по заявке №{order.public_no} получена.\n"
        f"Отправка {format_crypto(order.crypto_amount, precision)} {escape(order.asset)} "
        f"на <code>{escape(order.wallet)}</code> уже запущена. Хеш транзакции придёт следующим сообщением."
    )
    return _screen(
        "payout_pending",
        fallback,
        order_no=str(order.public_no),
        crypto=format_crypto(order.crypto_amount, precision),
        asset=escape(order.asset),
        wallet=escape(order.wallet),
    )


def payout_failed_text(order: Order) -> str:
    precision = _precision(order)
    fallback = (
        f"Оплата по заявке №{order.public_no} получена.\n"
        f"Автоматическая отправка {format_crypto(order.crypto_amount, precision)} {escape(order.asset)} "
        "не прошла. Оператор отправит перевод вручную, повторно платить не нужно."
    )
    return _screen(
        "payout_failed",
        fallback,
        order_no=str(order.public_no),
        crypto=format_crypto(order.crypto_amount, precision),
        asset=escape(order.asset),
    )


def admin_payout_failed_text(order: Order, error: str) -> str:
    return (
        f"Автоотправка заявки №{order.public_no} не выполнена.\n"
        f"{escape(order.asset)} {format_crypto(order.crypto_amount, _precision(order))} → {escape(order.wallet)}\n"
        f"Причина: {escape(error)}\n"
        "Повторить: /payout "
        f"{order.public_no}. Закрыть вручную: /sent {order.public_no} <txid>"
    )


def payout_done_text(order: Order, txid: str) -> str:
    precision = _precision(order)
    fallback = (
        f"Заявка №{order.public_no} исполнена.\n"
        f"На кошелёк отправлено {format_crypto(order.crypto_amount, precision)} {escape(order.asset)}.\n"
        f"Tx: <code>{escape(txid)}</code>"
    )
    return _screen(
        "payout_done",
        fallback,
        order_no=str(order.public_no),
        crypto=format_crypto(order.crypto_amount, precision),
        asset=escape(order.asset),
        txid=escape(txid),
    )


def cancel_question_text() -> str:
    return _screen("cancel_question", "По какой причине решили отменить заявку?")


def cancelled_text(order: Order) -> str:
    del order
    return _screen(
        "cancelled",
        "❌ Вы самостоятельно отменили данную заявку!\n\n"
        "✅ Чтобы создать новую, выберите нужную валюту из предложенных ниже "
        "или нажмите «Обмен» в меню снизу!",
    )


def failed_text(order: Order) -> str:
    return (
        f"Заявка №{order.public_no} отклонена платёжным провайдером.\n"
        "Деньги, если уже ушли, нужно разбирать с поддержкой. Бонусы по этой заявке возвращены."
    )


def expired_text(order: Order) -> str:
    return (
        f"Срок оплаты заявки №{order.public_no} истёк.\n"
        "Реквизиты больше не действуют. Создайте новую заявку через «Обмен»."
    )


def active_order_text(order: Order) -> str:
    return (
        f"У вас уже есть заявка №{order.public_no} ({STATUS_LABELS.get(order.status, order.status)}).\n"
        "Завершите оплату или отмените её, прежде чем создавать новую."
    )


def history_intro() -> str:
    return _screen("history", "Тут можно посмотреть историю ваших сделок")


def history_list(orders: list[Order]) -> str:
    if not orders:
        return "Сделок пока нет."
    lines = ["История сделок:"]
    for order in orders:
        label = asset_label(order.asset, order.network)
        state = STATUS_LABELS.get(order.status, order.status)
        lines.append(
            f"№{order.public_no} · Покупка {escape(label)} · "
            f"{format_crypto(order.crypto_amount, _precision(order))} {escape(order.asset)} · {escape(state)}"
        )
    return "\n".join(lines)


def cabinet_text(user: User, invited: int, settings: Settings) -> str:
    link = referral_link(settings, user.tg_id)
    fallback = (
        "🌐 Добро пожаловать!\n"
        f"В данном разделе хранится информация по Вашим активам в сервисе <b>{escape(settings.brand)}</b>\n\n"
        "Чтобы получить бонусы, нужно выполнить несколько простых шагов:\n\n"
        "✅ Поделиться с другом Вашей уникальной реферальной ссылкой\n"
        "(Ваша ссылка снизу)\n\n"
        "✅ Приглашённый друг должен совершить обмен через бота, перейдя строго по Вашей ссылке\n\n"
        f"✅ Вам будет начислено до {format_rub(settings.referral_percent)}% в бонусах "
        "от суммы уплаченной комиссии Вашего приглашённого друга. "
        "Бонусы отображаются в данном разделе, а также при списании во время обмена. "
        "(1 бонус = 1 рубль)\n\n"
        f"📍 Бонусы: {format_rub(user.bonus_balance)}\n"
        f"💰 Баланс: {format_rub(user.balance)}\n"
        f"👥 Кол-во приглашенных: {invited}\n"
        f"📄 Ваша реферальная ссылка:\n{escape(link)}"
    )
    return _screen(
        "cabinet",
        fallback,
        settings,
        brand=escape(settings.brand),
        referral_percent=format_rub(settings.referral_percent),
        bonus=format_rub(user.bonus_balance),
        balance=format_rub(user.balance),
        invited=str(invited),
        link=escape(link),
    )


def partners_text(user: User, invited: int, settings: Settings) -> str:
    link = referral_link(settings, user.tg_id)
    fallback = (
        f"<b>Партнёрская программа {escape(settings.brand)}</b>\n\n"
        "Приведите клиента по своей ссылке. После его оплаченного обмена вам начислится "
        f"до {format_rub(settings.referral_percent)}% от комиссии сервиса по этой сделке.\n"
        "1 бонус = 1 рубль. Бонусы можно списать при следующей покупке.\n\n"
        f"Приглашено: {invited}\n"
        f"Бонусы: {format_rub(user.bonus_balance)}\n"
        f"Ссылка:\n{escape(link)}"
    )
    return _screen(
        "partners",
        fallback,
        settings,
        brand=escape(settings.brand),
        referral_percent=format_rub(settings.referral_percent),
        invited=str(invited),
        bonus=format_rub(user.bonus_balance),
        link=escape(link),
    )


def contacts_text() -> str:
    fallback = (
        "🙏 Пожалуйста, обращайтесь к сотрудникам, которые компетентны в ваших вопросах!\n\n"
        "💰 <b>Оператор</b> — обмен и выплаты: заявки, оплата, комиссии, бонусы, "
        "а также работа автоматического бота.\n\n"
        "🤝 <b>Менеджер</b> — реклама, акции, скидки, предложения о сотрудничестве, "
        "вопросы по недавним изменениям в сервисе и жалобам на работу.\n\n"
        "🎮 <b>Администратор чата</b> — розыгрыши, правила чата, жалобы на участников "
        "и доступ к чату."
    )
    return _screen("contacts", fallback)


def help_intro(settings: Settings) -> str:
    fallback = (
        f"🌐 <b>{escape(settings.brand)}</b> предоставляет инструкцию по работе бота-обменника. "
        "Ознакомьтесь с ней по кнопке «Инструкция».\n\n"
        "Вопрос по работе бота можно задать оператору."
    )
    return _screen("help", fallback, settings, brand=escape(settings.brand))


def manual_text() -> str:
    fallback = (
        "<b>Как купить криптовалюту</b>\n"
        "1. «Обмен» → «Купить» → валюта\n"
        "2. Сумма в рублях или в монете, в пределах лимита\n"
        "3. Адрес кошелька в нужной сети\n"
        "4. Способ оплаты из тех, что выдал провайдер\n"
        "5. «Подтвердить» и оплата строго по выданным реквизитам\n"
        "6. «Я оплатил» и ожидание подтверждения\n\n"
        "Продажа криптовалюты идёт через оператора.\n"
        "Неверный или просроченный перевод провайдер не зачисляет."
    )
    return _screen("manual", fallback)


def qr_text() -> str:
    fallback = (
        "<b>Инструкция по QR-оплате</b>\n"
        "1. Откройте ссылку из заявки или отсканируйте QR в приложении банка.\n"
        "2. Проверьте сумму: она должна совпасть до копейки, включая скидку.\n"
        "3. Оплатите в отведённый срок. Старые реквизиты другой заявки не подходят.\n"
        "4. Вернитесь в бот и нажмите «Я оплатил».\n"
        "5. Дождитесь подтверждения провайдера. Только после него монета уходит на кошелёк."
    )
    return _screen("qr", fallback)


def vpn_text(settings: Settings) -> str:
    if settings.vpn_url:
        fallback = f'Бесплатный VPN: <a href="{escape(settings.vpn_url)}">{escape(settings.vpn_url)}</a>'
        url = escape(settings.vpn_url)
    else:
        fallback = "Раздел VPN пока не настроен."
        url = "пока не настроен"
    return _screen("vpn", fallback, settings, vpn_url=url)


def custom_asset_prompt() -> str:
    return "Напишите тикер валюты, которой нет в списке."


def custom_asset_operator(asset: str) -> str:
    return (
        f"Валюта {escape(asset)} не подключена к автоматическому обмену.\n"
        "Напишите оператору — он подскажет, можно ли провести такую сделку."
    )


def idle_text() -> str:
    return "Откройте меню и нажмите «Обмен», чтобы создать заявку."


def missing_link_text() -> str:
    return "Ссылка пока не задана в настройках бота."


def late_payment_text(order: Order) -> str:
    return (
        f"По заявке №{order.public_no} пришла оплата, хотя заявка в статусе «{STATUS_LABELS.get(order.status, order.status)}».\n"
        "Автоматическая отправка криптовалюты остановлена. Нужна ручная проверка."
    )


def admin_requisite_text(order: Order, username: str | None) -> str:
    who = f"@{username}" if username else str(order.user_id)
    return (
        f"Заявка №{order.public_no} · реквизит выдан\n"
        f"Клиент: {escape(who)} ({order.user_id})\n"
        f"{escape(order.asset)} {format_crypto(order.crypto_amount, _precision(order))} → "
        f"{format_rub(order.pay_amount)} RUB\n"
        f"Провайдер: {escape(order.provider_code or '—')} / {escape(order.provider_order_id or '—')}"
    )


def admin_user_paid_text(order: Order) -> str:
    return f"Клиент отметил оплату по заявке №{order.public_no}."


def admin_paid_text(order: Order) -> str:
    return (
        f"Провайдер подтвердил оплату заявки №{order.public_no}. "
        f"К отправке: {format_crypto(order.crypto_amount, _precision(order))} {escape(order.asset)} "
        f"на {escape(order.wallet)}"
    )


def bonus_out_of_limit_text() -> str:
    return (
        "С учётом бонусов сумма выходит за лимит выбранного метода. "
        "Отключите бонусы или начните заявку заново с другой суммой."
    )


def referral_link(settings: Settings, tg_id: int) -> str:
    return f"https://t.me/{settings.bot_username}?start={tg_id}"


def _precision(order: Order) -> int:
    from exchange_bot.catalog import COINS

    coin = COINS.get(order.asset)
    return coin.precision if coin else 8
