from decimal import Decimal

import pytz
from django.db import transaction
from django.utils import timezone
from trade.models import InOrder, OutOrder, InOrderStatusChange, InOrderStatus, OutOrderStatus
from basics.models import PaymentSystem, PaymentDetails, PaymentDetailsGroup
import logging
from titanpay.settings import SYSTEM_INTERVAL_VALUE
from basics.utils import (
    get_balances,
    get_binance_kzt_halyk_rate,
    get_bybit_kzt_rate,
    get_bybit_rate,
    get_usd_kzt_mid_rate,
    kzt_rate_source,
    xe_kzt_markup_for_ps,
)
from trade.models import Address
from django.utils import timezone
from payments.models import PayOut, PayOutStatus
import json
import os
import uuid
import requests
import pandas as pd
from io import BytesIO
from django.http import HttpResponse, JsonResponse
from rest_framework.exceptions import ValidationError
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError
from payments.utils import upload_to_s3
from titanpay.settings import S3_ENDPOINT, ACCESS_KEY, SECRET_S3_KEY, BUCKET_NAME

AUTOCHECKER_URL = (os.getenv('AUTOCHECKER_URL') or '').strip() or None


def _s3_configured() -> bool:
    return all([S3_ENDPOINT, ACCESS_KEY, SECRET_S3_KEY, BUCKET_NAME])


def _upload_receipt_or_placeholder(order_id, file) -> str:
    object_name = f"out-orders/{order_id}-{getattr(file, 'name', 'receipt.pdf')}"
    if not _s3_configured():
        logging.warning('S3 is not configured; receipt file will not be stored')
        return f'https://storage-not-configured/{object_name}'

    if hasattr(file, 'seek'):
        file.seek(0)
    try:
        return upload_to_s3(file, object_name)
    except (BotoCoreError, ClientError, NoCredentialsError) as exc:
        logging.error('S3 upload failed: %s', exc)
        raise ValidationError({'error': 'Failed to upload receipt file'})


def update_balances():
    deposits = get_balances()
    for deposit in deposits:
        if deposit["amount"] == 0:
            continue
        # try:
        address = Address.objects.get(address_public=deposit["address"])
        with transaction.atomic():
            address.update_balance(Decimal(deposit["amount"]))
        # except:
        #     continue


def update_pd():
    from payments.psp_payin import is_psp_trader

    pd = PaymentDetailsGroup.objects.all()
    for p in pd:
        try:
            uname = ""
            if p.trader_id and getattr(p.trader, "user", None):
                uname = p.trader.user.username or ""
            if (
                is_psp_trader(p.trader)
                or uname in _liveness_exempt_trader_usernames()
                or (p.trader_id and getattr(p.trader, "manual_mode", False))
            ):
                # PSP / exempt / ручной трейдер: liveness не гасит группу.
                fields = []
                if p.status == 5:
                    p.status = 1
                    fields.append("status")
                p.auto_live = timezone.now()
                fields.append("auto_live")
                p.save(update_fields=fields)
                continue
            if int(p.updated_at.timestamp()) // SYSTEM_INTERVAL_VALUE != int(timezone.now().timestamp()) // SYSTEM_INTERVAL_VALUE:
                p.update_current_volume()
        except Exception:
            logging.info(f'Updating PD {p.id} failed')

    active_pd = (
        pd.filter(status=1)
        .exclude(trader__user__username__in=_liveness_exempt_trader_usernames())
        .exclude(trader__manual_mode=True)
    )
    for p in active_pd:
        try:
            p.check_liveness()
        except Exception:
            logging.info(f'Updating PD {p.id} failed')

    setup_pd = (
        pd.filter(status=7)
        .exclude(trader__user__username__in=_liveness_exempt_trader_usernames())
        .exclude(trader__manual_mode=True)
    )
    for p in setup_pd:
        try:
            p.check_liveness()
        except Exception:
            logging.info(f'Updating PD {p.id} failed')


def _psp_trader_usernames() -> list[str]:
    from django.conf import settings

    names = []
    for key in (
        "FAIRPAY_TRADER_USERNAME",
        "EXPAYONE_TRADER_USERNAME",
        "PROTOCOL_TRADER_USERNAME",
        "PLAYMENTS_TRADER_USERNAME",
        "BITZONE_TRADER_USERNAME",
        "PLUTUS_TRADER_USERNAME",
        "GIPAY_TRADER_USERNAME",
        "LAYERONE_TRADER_USERNAME",
        "PAYPLAT_TRADER_USERNAME",
        "VISIONX_TRADER_USERNAME",
        "PATRIOTPAY_TRADER_USERNAME",
        "PATRIOTPAY_LOCAL_TRADER_USERNAME",
        "PATRIOTPAY_KGS_TRADER_USERNAME",
        "PROCHUB_TRADER_USERNAME",
        "PROCHUB_LOCAL_TRADER_USERNAME",
        "NEXUS_TRADER_USERNAME",
        "NEXUS_LOCAL_TRADER_USERNAME",
        "GRX_OZON_TRADER_USERNAME",
        "GRX_KZT_QR_TRADER_USERNAME",
    ):
        val = (getattr(settings, key, None) or "").strip()
        if val:
            names.append(val)
    return names or ["fairpay_agg", "expayone1", "protocol1", "playments1"]


def _liveness_exempt_trader_usernames() -> set[str]:
    from django.conf import settings

    names = set(_psp_trader_usernames())
    extra = getattr(settings, "LIVENESS_EXEMPT_TRADER_USERNAMES", "") or ""
    for part in str(extra).split(","):
        part = part.strip()
        if part:
            names.add(part)
    test_trader = (getattr(settings, "MELBET_KZT_TEST_TRADER_USERNAME", None) or "").strip()
    if test_trader:
        names.add(test_trader)
    kgs_test = (getattr(settings, "MELBET_KGS_TEST_TRADER_USERNAME", None) or "").strip()
    if kgs_test:
        names.add(kgs_test)
    return names

def update_ps():
    from django.conf import settings
    from payments.grx_client import uses_rapira_rate
    from payments.payoutkzt_rate import payoutkzt_ps_name, payoutkzt_xe_markup, store_payoutkzt_rate

    pss = PaymentSystem.objects.all()
    rub_rate = get_bybit_rate("Sber")
    kzt_mid = get_usd_kzt_mid_rate()
    kzt_bybit_kaspi = get_bybit_kzt_rate() if kzt_mid is None else None
    kzt_binance_halyk = get_binance_kzt_halyk_rate() if kzt_mid is None and kzt_bybit_kaspi is None else None
    kzt_p2p = kzt_bybit_kaspi if kzt_bybit_kaspi is not None else kzt_binance_halyk
    kzt_p2p_name = "Bybit/Kaspi" if kzt_bybit_kaspi is not None else "Binance/Halyk"
    playments_ps_name = getattr(settings, "PLAYMENTS_C2C_NAME", "C2CTRY")
    payoutkzt_name = payoutkzt_ps_name()

    if kzt_mid is not None:
        try:
            markup = payoutkzt_xe_markup()
            payout_rate = (kzt_mid * markup).quantize(Decimal("0.001"))
            store_payoutkzt_rate(payout_rate)
            logging.info(
                "PAYOUTKZT mid-market rate: base=%s markup=%s result=%s",
                kzt_mid,
                markup,
                payout_rate,
            )
        except Exception:
            logging.info("Updating PAYOUTKZT rate failed", exc_info=True)

    for ps in pss:
        try:
            currency = ps.currency.symbol if ps.currency else None
            if ps.name == playments_ps_name:
                continue
            if (ps.name or "").strip().upper() == payoutkzt_name.upper():
                continue
            if currency == "KZT":
                if kzt_mid is not None:
                    markup = xe_kzt_markup_for_ps(ps.name)
                    kzt_rate = (kzt_mid * markup).quantize(Decimal("0.001"))
                    source = f"mid+{(markup - 1) * 100}%"
                else:
                    chosen, why = kzt_rate_source(mid=None, bybit=kzt_p2p, current=ps.get_rate())
                    if chosen is None:
                        logging.warning(
                            "KZT rate kept for %s (P2P fallback %s rejected, current=%s candidate=%s)",
                            ps.name,
                            why,
                            ps.get_rate(),
                            kzt_p2p,
                        )
                        continue
                    kzt_rate = chosen
                    source = f"{kzt_p2p_name} (near current)"
                ps.update_rate(kzt_rate)
                logging.info("KZT rate %s (%s): %s", ps.name, source, kzt_rate)
            elif currency == "RUB" and uses_rapira_rate(ps.name):
                from payments.grx_client import fetch_rapira_usdt_rub, rapira_book_url

                # Rapira red top → Rapira ticker → ABCEX ask[0] (see fetch_rapira_usdt_rub).
                rub_red = fetch_rapira_usdt_rub()
                if rub_red is not None:
                    ps.update_rate(rub_red)
                    logging.info(
                        "USDT/RUB red top %s (Rapira %s / ABCEX fallback): %s",
                        ps.name,
                        rapira_book_url(),
                        rub_red,
                    )
                    # Keep ExpressMethod.usdt_rate in sync (used for net_usdt, not payment_settings).
                    try:
                        from payments.integrations.express.models import ExpressMethod

                        updated = ExpressMethod.objects.filter(
                            payment_system_name=ps.name,
                            active=True,
                        ).exclude(usdt_rate=rub_red).update(usdt_rate=rub_red)
                        if updated:
                            logging.info(
                                "ExpressMethod usdt_rate synced for %s → %s (%s rows)",
                                ps.name,
                                rub_red,
                                updated,
                            )
                    except Exception:
                        logging.info("ExpressMethod usdt_rate sync failed for %s", ps.name, exc_info=True)
                elif rub_rate is not None:
                    logging.warning(
                        "%s Rapira+ABCEX unavailable, keeping Bybit rate %s",
                        ps.name,
                        rub_rate,
                    )
                    ps.update_rate(rub_rate)
            elif currency == "RUB" and rub_rate is not None:
                ps.update_rate(rub_rate)
        except Exception:
            logging.info("Updating PS %s (%s) failed", ps.id, ps.name, exc_info=True)


def expire_pay_outs():
    payment_systems = PaymentSystem.objects.all()
    new_status = PayOutStatus.objects.get(name="New")
    for ps in payment_systems:
        time_constraint = timezone.now() - ps.expired_time_out
        expired_pay_outs = PayOut.objects.filter(payment_system=ps, created_at__lte=time_constraint, status=new_status)

        for pay_out in expired_pay_outs:
            pay_out.failed()


def expire():
    from django.db.models import OuterRef, Subquery

    payment_systems = PaymentSystem.objects.all()

    for ps in payment_systems:
        time_in = timezone.now() - ps.expired_time_in
        time_out = timezone.now() - ps.expired_time_out
        arb_time_out = timezone.now() - ps.arbitrage_time_in
        expired_in_orders = InOrder.objects.filter(
            status__name="New",
            creation_date__lte=time_in,
            solution__payment_system=ps,
        )
        # «Деньги отправлены» + трейдер не подтвердил за expired_time_in → Expired + unfreeze.
        # Отсчёт от ПЕРВОГО перехода в Money sent by user (как expires_at в serializers:
        # money_sent_status_change.first() → oldest by pk/created_at).
        money_sent_at = (
            InOrderStatusChange.objects.filter(
                order_id=OuterRef("pk"),
                status__name="Money sent by user",
            )
            .order_by("created_at")
            .values("created_at")[:1]
        )
        money_sent_base = InOrder.objects.filter(
            status__name="Money sent by user",
            solution__payment_system=ps,
        ).annotate(_money_sent_at=Subquery(money_sent_at))
        money_sent_expired = money_sent_base.filter(_money_sent_at__lte=time_in)
        # Нет строки status_change — считаем от updated_date (момент перехода в Money sent).
        money_sent_fallback = money_sent_base.filter(
            _money_sent_at__isnull=True,
            updated_date__lte=time_in,
        )
        expired_out_orders = OutOrder.objects.filter(status__name="New", creation_date__lte=time_out, solution__payment_system=ps, sms_sent=False)
        arbitrage_orders_in = InOrder.objects.filter(status__name="Arbitrage", amount__lte=ps.auto_close_amount, solution__payment_system=ps, updated_date__lte=arb_time_out)

        for order in expired_in_orders:
            try:
                with transaction.atomic():
                    locked = InOrder.objects.select_for_update().get(pk=order.pk)
                    if locked.status and locked.status.name == "New":
                        locked.deal_time_expired()
            except Exception:
                logging.exception("expire: failed to expire InOrder %s", order.pk)

        seen_money_sent = set()
        for order in list(money_sent_expired) + list(money_sent_fallback):
            if order.pk in seen_money_sent:
                continue
            seen_money_sent.add(order.pk)
            try:
                with transaction.atomic():
                    locked = InOrder.objects.select_for_update().get(pk=order.pk)
                    if locked.status and locked.status.name == "Money sent by user":
                        locked.deal_time_expired()
            except Exception:
                logging.exception("expire: failed to expire Money-sent InOrder %s", order.pk)

        for order in expired_out_orders:
            try:
                with transaction.atomic():
                    locked = OutOrder.objects.select_for_update().get(pk=order.pk)
                    if locked.status and locked.status.name == "New":
                        locked.deal_expired()
            except Exception:
                logging.exception("expire: failed to expire OutOrder %s", order.pk)

        for order in arbitrage_orders_in:
            try:
                with transaction.atomic():
                    locked = InOrder.objects.select_for_update().get(id=order.id)
                    if locked.status.name == "Arbitrage":
                        locked.complete_after_arbitrage()
            except Exception:
                logging.exception("expire: failed to close arbitrage InOrder %s", order.pk)

        not_confirmed_time_out = timezone.now() - ps.confirm_time_out
        finished_out_orders = OutOrder.objects.filter(status__name="Money sent by trader", updated_date__lte=not_confirmed_time_out, solution__payment_system=ps, pdf_sent=True, sms_sent=False)
        sms_out_orders = OutOrder.objects.filter(status__name="New", updated_date__lte=time_out, solution__payment_system=ps, pdf_sent=False, sms_sent=True)

        for order in finished_out_orders:
            try:
                with transaction.atomic():
                    order.manual_check()
            except Exception:
                logging.exception("expire: failed manual_check OutOrder %s", order.pk)

        for order in sms_out_orders:
            try:
                with transaction.atomic():
                    order.manual_check()
            except Exception:
                logging.exception("expire: failed sms manual_check OutOrder %s", order.pk)

    # time_fail_out = timezone.now() - ps.constrain_time_out
    # failed_out_orders_new = OutOrder.objects.filter(status=new_out, first_creation_date__lte=time_fail_out)
    # failed_out_orders_exp = OutOrder.objects.filter(status=expired_out, first_creation_date__lte=time_fail_out)
    #
    # for order in failed_out_orders_new:
    #     order.failed()
    # for order in failed_out_orders_exp:
    #     order.failed()


def send_to_fastapi(order: dict, file) -> dict:
    """PDF check via autochecker; без AUTOCHECKER_URL — загрузка в S3 или заглушка URL."""

    order_id = order.get('id', str(uuid.uuid4()))

    if AUTOCHECKER_URL is None:
        file_url = _upload_receipt_or_placeholder(order_id, file)
        return {'file_url': file_url, 'success': True, 'comment': ''}

    files = {
        'file': (file.name, file, file.content_type)
    }
    data = {'order': json.dumps(order)}
    try:
        response = requests.post(AUTOCHECKER_URL + '/pdf/', data=data, files=files, timeout=60)
    except requests.RequestException as exc:
        logging.error('Autochecker request failed: %s', exc)
        raise ValidationError({'error': 'PDF verification service unavailable'})

    if response.status_code != 200:
        logging.error('Autochecker returned %s: %s', response.status_code, response.text[:500])
        raise ValidationError({'error': 'PDF verification failed'})

    return response.json()


def build_orders_excel_buffer(queryset, *, for_merchant: bool = False, payment_fk_id_field: str = 'pay_in__id'):
    payment_column_key = 'payment_id'
    value_fields = [
        'id',
        payment_fk_id_field,
        'status__name',
        'amount',
        'usd_amount',
        'merchant_fee',
        'solution__payment_system__name',
        'creation_date',
        'merchant_order_id',
    ]
    if not for_merchant:
        value_fields.extend([
            'trader_fee',
            'payment_details__group__owner',
        ])

    data = list(queryset.values(*value_fields))

    pay_in_ids = [str(item.get(payment_fk_id_field)) for item in data if item.get(payment_fk_id_field)]
    if payment_fk_id_field == 'pay_in__id':
        from payments.psp_payin import psp_external_references_for_pay_in_ids

        psp_refs = psp_external_references_for_pay_in_ids(pay_in_ids)
    else:
        psp_refs = {}

    for item in data:
        item[payment_column_key] = item.pop(payment_fk_id_field, None)
        ref = psp_refs.get(str(item.get(payment_column_key) or ""), {})
        item["psp_provider"] = ref.get("psp_provider", "")
        item["psp_provider_order_id"] = ref.get("psp_provider_order_id", "")
        if item['creation_date']:
            item['creation_date'] = item['creation_date'].astimezone(pytz.utc).replace(tzinfo=None)
        if not for_merchant:
            mf = Decimal(str(item.get('merchant_fee') or 0))
            tf = Decimal(str(item.get('trader_fee') or 0))
            item['platform_commission'] = mf - tf

    df = pd.DataFrame(data)

    payment_label = 'PayOut ID' if payment_fk_id_field == 'pay_out__id' else 'PayIn ID'
    column_mapping = {
        'id': 'ID (Order)',
        payment_column_key: payment_label,
        'status__name': 'Статус',
        'amount': 'Сумма (Фиат)',
        'usd_amount': 'Сумма (USDT)',
        'merchant_fee': 'Комиссия мерчанта (USDT)',
        'merchant_order_id': 'Merchant order ID',
        'solution__payment_system__name': 'Платёжная система',
        'creation_date': 'Дата создания',
        'psp_provider': 'PSP',
        'psp_provider_order_id': 'ID заявки PSP',
    }
    if not for_merchant:
        column_mapping.update({
            'trader_fee': 'Комиссия трейдера (USDT)',
            'platform_commission': 'Комиссия платформы (USDT)',
            'payment_details__group__owner': 'ФИО',
        })

    df.rename(columns=column_mapping, inplace=True)

    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine='openpyxl') as writer:
        df.to_excel(writer, index=False)
    buffer.seek(0)
    return buffer


def _excel_http_response(buffer, filename_prefix: str):
    filename = f"{filename_prefix}_{timezone.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def orders_excel_http_response(
    queryset,
    *,
    filename_prefix: str = "orders",
    for_merchant: bool = False,
    payment_fk_id_field: str = 'pay_in__id',
):
    buffer = build_orders_excel_buffer(
        queryset,
        for_merchant=for_merchant,
        payment_fk_id_field=payment_fk_id_field,
    )
    return _excel_http_response(buffer, filename_prefix)


def build_transactions_excel_buffer(queryset, *, user=None):
    """Выгрузка проводок: статус и комиссия подтягиваются из связанной заявки.

    Валюта считается по балансу: движения по KZT-балансам мерчанта — в тенге,
    остальные — в USDT.
    """
    from trade.ledger import kzt_balance_ids, user_balance_ids

    own_ids = {str(balance_id) for balance_id in user_balance_ids(user)}
    kzt_ids = {str(balance_id) for balance_id in kzt_balance_ids()}
    merchant_side = user is not None and (
        hasattr(user, 'merchant') or hasattr(user, 'submerchant')
    )
    fee_field = 'merchant_fee' if merchant_side else 'trader_fee'

    value_fields = ['id', 'transaction_type__name', 'value', 'comment', 'creation_date',
                    'from_balance_id', 'to_balance_id']
    for prefix in ('linked_in_order__', 'linked_out_order__'):
        value_fields.extend([
            f'{prefix}id',
            f'{prefix}status__name',
            f'{prefix}amount',
            f'{prefix}{fee_field}',
            f'{prefix}merchant_order_id',
            f'{prefix}solution__payment_system__name',
        ])

    rows = []
    for item in queryset.values(*value_fields):
        in_order_id = item.get('linked_in_order__id')
        out_order_id = item.get('linked_out_order__id')
        prefix = 'linked_in_order__' if in_order_id else 'linked_out_order__'
        from_id = str(item.get('from_balance_id') or '')
        to_id = str(item.get('to_balance_id') or '')
        created = item.get('creation_date')

        if to_id in own_ids:
            direction = 'Incoming'
        elif from_id in own_ids:
            direction = 'Outcoming'
        else:
            direction = ''

        order_amount = item.get(f'{prefix}amount') if (in_order_id or out_order_id) else None
        tx_type = item.get('transaction_type__name')
        if merchant_side and out_order_id and tx_type == 'Charge':
            tx_type = 'Withdrawal'

        rows.append({
            'id': item.get('id'),
            'direction': direction,
            'transaction_type': tx_type,
            'value': order_amount if order_amount is not None else item.get('value'),
            'currency': 'KZT' if from_id in kzt_ids or to_id in kzt_ids else 'USDT',
            'fee': item.get(f'{prefix}{fee_field}'),
            'order_status': item.get(f'{prefix}status__name'),
            'order_kind': 'Deposit' if in_order_id else ('Withdrawal' if out_order_id else ''),
            'order_id': in_order_id or out_order_id,
            'merchant_order_id': item.get(f'{prefix}merchant_order_id'),
            'payment_system': item.get(f'{prefix}solution__payment_system__name'),
            'comment': item.get('comment'),
            'creation_date': created.astimezone(pytz.utc).replace(tzinfo=None) if created else None,
        })

    column_mapping = {
        'id': 'ID (транзакции)',
        'direction': 'Направление',
        'transaction_type': 'Тип',
        'value': 'Сумма',
        'currency': 'Валюта',
        'fee': 'Комиссия мерчанта' if merchant_side else 'Комиссия трейдера',
        'order_status': 'Статус заявки',
        'order_kind': 'Тип заявки',
        'order_id': 'ID заявки',
        'merchant_order_id': 'Merchant order ID',
        'payment_system': 'Платёжная система',
        'comment': 'Комментарий',
        'creation_date': 'Дата',
    }

    df = pd.DataFrame(rows, columns=list(column_mapping))
    df.rename(columns=column_mapping, inplace=True)

    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine='openpyxl') as writer:
        df.to_excel(writer, index=False)
    buffer.seek(0)
    return buffer


def transactions_excel_http_response(queryset, *, user=None, filename_prefix: str = "transactions"):
    buffer = build_transactions_excel_buffer(queryset, user=user)
    return _excel_http_response(buffer, filename_prefix)


_WITHDRAWAL_STATUS_LABEL = {0: "New", 1: "Success", 2: "Rejected"}


def build_withdrawals_excel_buffer(queryset):
    rows = []
    for item in queryset.values(
        "id",
        "status",
        "amount",
        "address_to",
        "comment",
        "date",
        "from_user__username",
    ):
        created = item.get("date")
        rows.append({
            "id": item.get("id"),
            "status": _WITHDRAWAL_STATUS_LABEL.get(item.get("status"), item.get("status")),
            "amount": item.get("amount"),
            "address_to": item.get("address_to"),
            "comment": item.get("comment"),
            "from_user": item.get("from_user__username"),
            "date": created.astimezone(pytz.utc).replace(tzinfo=None) if created else None,
        })

    column_mapping = {
        "id": "ID",
        "status": "Статус",
        "amount": "Сумма (USDT)",
        "address_to": "Адрес",
        "comment": "Комментарий",
        "from_user": "Пользователь",
        "date": "Дата",
    }
    df = pd.DataFrame(rows, columns=list(column_mapping))
    df.rename(columns=column_mapping, inplace=True)

    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df.to_excel(writer, index=False)
    buffer.seek(0)
    return buffer


def withdrawals_excel_http_response(queryset, *, filename_prefix: str = "withdrawals"):
    buffer = build_withdrawals_excel_buffer(queryset)
    return _excel_http_response(buffer, filename_prefix)


def export_to_excel(queryset):
    """Legacy: upload to S3 and return public URL. Requires BUCKET_NAME in .env."""
    buffer = build_orders_excel_buffer(queryset)
    object_name = f"exports/orders_{uuid.uuid4().hex}.xlsx"
    file_url = upload_to_s3(buffer, object_name)
    return file_url
