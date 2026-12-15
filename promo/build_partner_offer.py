#!/usr/bin/env python3
"""Rebuild regional partner-offer cards and the client / internal rate workbooks."""
from __future__ import annotations

from html import escape
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent
HTML = ROOT / "partner-offer.html"
CLIENT_XLSX = ROOT / "AvaPay-partner-rates.xlsx"
INTERNAL_XLSX = ROOT.parent / "docs" / "AvaPay-rates-internal.xlsx"


def card(title, badges, left_h, left, right_h, right, full_h=None, full=None, settle=None):
    badge_html = "".join(
        f'<span class="badge{ " primary" if i == 0 else ""}">{escape(b)}</span>'
        for i, b in enumerate(badges)
    )
    def rows(pairs):
        return "".join(
            f"<div><dt>{escape(a)}</dt><dd>{escape(b)}</dd></div>" for a, b in pairs
        )
    full_html = ""
    if full:
        full_html = (
            f'<div class="offer-full"><h4>{escape(full_h or "Детали")}</h4>'
            f"<p>{escape(full)}</p></div>"
        )
    settle_html = f'<p class="settle-note"><strong>Сеттл:</strong> {escape(settle)}</p>' if settle else ""
    return f"""
      <article class="offer-card">
        <div class="offer-head">
          <h3>{escape(title)}</h3>
          <div class="offer-badges">{badge_html}</div>
        </div>
        <div class="offer-body">
          <div class="offer-grid">
            <div class="offer-block"><h4>{escape(left_h)}</h4><dl>{rows(left)}</dl></div>
            <div class="offer-block"><h4>{escape(right_h)}</h4><dl>{rows(right)}</dl></div>
          </div>
          {full_html}
          {settle_html}
        </div>
      </article>"""


def region(kicker, title, cards, table_rows):
    body = "".join(cards)
    trs = "".join(
        "<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in table_rows
    )
    return f"""
      <section class="section-head section-head--in-grid">
        <p class="section-title">{escape(kicker)}</p>
        <h2>{escape(title)}</h2>
      </section>
      {body}
      <section class="rates-card rates-card--flow">
        <h3>Сводка · {escape(kicker)}</h3>
        <table class="rates-table">
          <thead><tr><th>Гео</th><th>Pay-in</th><th>Pay-out</th><th>Сеттл</th></tr></thead>
          <tbody>{trs}</tbody>
        </table>
      </section>"""


def build_html():
    parts = []

    # --- Центральная Азия и Кавказ. Kaspi is the commercial rate as given. ---
    cis_cards = [
        card(
            "🇰🇿 Казахстан · QR Kaspi",
            ["QR Kaspi · QR ИП", "KZT", "VIP / Trusted"],
            "Вход (pay-in)",
            [("Комиссия", "10,5%"), ("Лимиты", "5 000 – 500 000 KZT"), ("Метод", "QR Kaspi (QR ИП)")],
            "Условия",
            [("Трафик", "VIP / Trusted, 10+ dep"), ("Курс", "XE + 5%"), ("Баланс", "USDT")],
            settle="T+1 · 5 USDT за вывод",
        ),
        card(
            "🇰🇬 Кыргызстан · Local",
            ["H2H · ELQR · Phone · Card", "KGS", "FTD / Trusted"],
            "Вход (pay-in)",
            [("Комиссия", "8% (USDT)"), ("Лимиты", "500 – 1 000 000 KGS"), ("Интеграция", "H2H / Redirect")],
            "Выплаты (pay-out)",
            [("Комиссия", "3,2% (USDT)"), ("Лимиты", "5 000 – 1 000 000 KGS"), ("Out info", "QR, 1–3 чека по сумме")],
            "Курс",
            "XE + 2% (маржа +2%) · баланс USDT · конверсия ~50% · MID лимиты без ограничений",
            settle="USDT · 1,5% · T+1 · курс XE + 2%",
        ),
        card(
            "🇰🇬 Кыргызстан · Bakai",
            ["Bakai Bank", "KGS", "FTD / Trusted"],
            "Вход (pay-in)",
            [("Комиссия", "7,5%"), ("Метод", "P2P Bakai Bank")],
            "Выплаты (pay-out)",
            [("Комиссия", "4,5%"), ("Метод", "P2P Bakai Bank")],
            settle="2% · FTD / Trusted",
        ),
        card(
            "🇰🇬 Кыргызстан · Phone",
            ["KGS Phone", "KGS", "FTD / Trusted"],
            "Вход (pay-in)",
            [("Комиссия", "7%"), ("Метод", "перевод по номеру")],
            "Выплаты (pay-out)",
            [("Комиссия", "4%"), ("Метод", "перевод по номеру")],
            settle="2%",
        ),
        card(
            "🇰🇿 Казахстан · Cross (из KG)",
            ["P2P · Card · Phone", "KZT", "FTD / Trusted"],
            "Вход (pay-in)",
            [("Комиссия", "8%"), ("Лимиты", "3 000 – 250 000 KZT"), ("Банки", "локальные")],
            "Выплаты (pay-out)",
            [("Комиссия", "2%"), ("Лимиты", "20 000 – 150 000 KZT"), ("Курс", "XE + 5%")],
            "Формат",
            "P2P Kazakhstan cross from Kyrgyzstan · Card / Phone",
            settle="T+0 · без доп. комиссии за сеттл",
        ),
        card(
            "🇰🇿 Казахстан · Local",
            ["P2P · Card · Phone", "KZT", "FTD / Trusted"],
            "Вход (pay-in)",
            [("Комиссия", "10%"), ("Лимиты", "20 000 – 500 000 KZT"), ("Банки", "локальные")],
            "Выплаты (pay-out)",
            [("Комиссия", "3%"), ("Лимиты", "30 000 – 500 000 KZT"), ("Курс", "XE + 5%")],
            "Поддержка",
            "Локальный KZT · Support 24/7 · Card / Phone",
            settle="T+0 · без доп. комиссии за сеттл",
        ),
        card(
            "🇺🇿 Узбекистан",
            ["HUMO · Uzcard", "UZS", "P2P"],
            "Вход (pay-in)",
            [("Комиссия", "7%"), ("Лимиты", "5 000 – 5 000 000 UZS"), ("Методы", "HUMO, Uzcard")],
            "Выплаты (pay-out)",
            [("Комиссия", "4,5%"), ("Лимиты", "10 000 – 45 000 000 UZS"), ("Методы", "HUMO, Uzcard")],
            "Курс",
            "HTX, зелёный стакан, строки 2–8",
            settle="по согласованию · HUMO / Uzcard",
        ),
        card(
            "🇹🇯 Таджикистан",
            ["IBT · Alif · Spitamen", "TJS", "P2P"],
            "Вход (pay-in)",
            [("Комиссия", "8,5%"), ("Лимиты", "150 – 35 000 TJS"), ("Банки", "IBT, DC, Alif…")],
            "Выплаты (pay-out)",
            [("Комиссия", "4,5%"), ("Лимиты", "150 – 35 000 TJS"), ("Банки", "те же методы")],
            "Методы и курс",
            "IBT, Dushanbe City, Alif, Spitamen, Orionbank, Eskhata · Bybit 2–4 average",
        ),
        card(
            "🇦🇿 Азербайджан · P2P",
            ["P2P", "AZN", "FTD / STD"],
            "Вход (pay-in)",
            [("Комиссия", "11%"), ("Лимиты", "M10 от 10 · P2P от 30 · до 5 000 AZN"), ("Интеграция", "H2H / Redirect")],
            "Выплаты (pay-out)",
            [("Комиссия", "2,5%"), ("Лимиты", "100 – 1 000 AZN"), ("Курс", "1,76 fix")],
            "Трафик",
            "P2P и M10 · FTD / STD",
            settle="1,5% · T+1",
        ),
        card(
            "🇦🇿 Азербайджан · Cards",
            ["Cards", "AZN", "FTD / Trusted"],
            "Вход (pay-in)",
            [("Комиссия", "10,5%"), ("Метод", "Cards")],
            "Выплаты (pay-out)",
            [("Комиссия", "3%"), ("Метод", "Cards")],
            settle="2,5% · T+0",
        ),
        card(
            "🇦🇿 Азербайджан · банки",
            ["Unibank · Leobank · ABB", "AZN", "FTD / Trusted"],
            "Вход (pay-in)",
            [("Комиссия", "8,7%"), ("Метод", "P2P / C2C")],
            "Выплаты (pay-out)",
            [("Комиссия", "3,5%"), ("Банки", "Unibank, Leobank, ABB, Bank of Baku")],
            settle="2%",
        ),
    ]
    # Fix AZ cards settle text: 2% base + 0.5 = 2.5 already in settle string for cards.
    # Bank channel settle base 1.5 + 0.5 = 2. Payin 7.7+1=8.7. Good.
    cis_table = [
        ["🇰🇿 QR Kaspi", "10,5%", "—", "T+1 · 5 USDT"],
        ["🇰🇬 Local", "8% (USDT)", "3,2% (USDT)", "1,5% · T+1 · XE + 2%"],
        ["🇰🇬 Bakai", "7,5%", "4,5%", "2%"],
        ["🇰🇬 Phone", "7%", "4%", "2%"],
        ["🇰🇿 Cross", "8%", "2%", "XE + 5% · T+0"],
        ["🇰🇿 Local", "10%", "3%", "XE + 5% · T+0"],
        ["🇺🇿 Узбекистан", "7%", "4,5%", "по согласованию"],
        ["🇹🇯 Таджикистан", "8,5%", "4,5%", "Bybit 2–4"],
        ["🇦🇿 P2P / M10", "11%", "2,5%", "1,5% · T+1"],
        ["🇦🇿 Cards", "10,5%", "3%", "2,5%"],
        ["🇦🇿 Банки", "8,7%", "3,5%", "2%"],
    ]
    parts.append(region("Центральная Азия и Кавказ", "Kaspi, локальные рельсы и банки", cis_cards, cis_table))

    eu_cards = [
        card(
            "🇪🇺 Open Banking",
            ["Pay-in · PISP · PSD2", "EUR", "HR · EC + EEA"],
            "Вход (pay-in)",
            [("Комиссия", "3,5%"), ("TRX fee", "0,50 EUR"), ("Лимиты", "10 – 10 000 EUR")],
            "Сеттл",
            [("EUR → IBAN", "0%"), ("EUR → USDT", "1,5% · Kraken"), ("Срок", "T+1")],
            "Покрытие",
            "SEPA Instant / Open Banking (PSD2) · 1 636 банков / 28 стран · monthly minimum 3 000 EUR · boarding индивидуально, KYB-пакет",
            settle="Refund 20 EUR · Investigation 100 EUR/час",
        ),
        card(
            "🇪🇺 Cards / Apple Pay / Google Pay",
            ["Visa / Mastercard", "EUR / USD", "Trusted"],
            "Вход (pay-in)",
            [("EU", "7,3% + 0,60 EUR"), ("WW", "8,3% + 0,60 EUR"), ("Лимиты", "5 – 2 500 EUR")],
            "Сеттл",
            [("Срок и комиссия", "T+3 · 2%"), ("Chargeback", "100 EUR"), ("Refund", "10 EUR")],
            "Лимиты",
            "На карту 5 000 EUR/день · 15 000 EUR/мес · rolling reserve 10% / 180 дней, cap 100 000 EUR · H2H",
        ),
        card(
            "🇪🇺 Cards — FTD",
            ["Visa / Mastercard", "EUR", "FTD"],
            "Вход (pay-in)",
            [("WW", "10,3% + 0,60 EUR"), ("Decline", "0,30 EUR"), ("Лимиты", "6 – 2 200 EUR")],
            "Сеттл",
            [("Срок и комиссия", "T+7 · 2%"), ("Chargeback", "100 EUR"), ("Refund", "10 EUR")],
            "Лимиты",
            "На карту 4 500 EUR/день · 65 000 EUR/мес · rolling reserve 10% / 180 дней · H2H",
        ),
        card(
            "🇳🇱 iDEAL",
            ["Local bank transfer", "EUR", "Trusted / FTD"],
            "Вход (pay-in)",
            [("Trusted", "5,2% + 0,4 EUR"), ("FTD", "8% + 0,50 EUR"), ("Лимиты", "5 – 5 000 EUR")],
            "Сеттл",
            [("Срок и комиссия", "T+4 · 2%"), ("Курс", "Kraken"), ("Refund", "15 EUR")],
            settle="Нидерланды · Redirect",
        ),
        card(
            "🇧🇪 Bancontact",
            ["Local card / bank", "EUR", "Trusted / FTD"],
            "Вход (pay-in)",
            [("Trusted", "5,7% + 0,4 EUR"), ("FTD", "8% + 0,50 EUR"), ("Лимиты", "5 – 5 000 EUR")],
            "Сеттл",
            [("Срок и комиссия", "T+4 · 2%"), ("Курс", "Kraken"), ("Refund", "15 EUR")],
            settle="Бельгия · Redirect",
        ),
        card(
            "🇪🇺 SEPA Out",
            ["SEPA Credit Transfer", "EUR", "Trusted"],
            "Выплаты (pay-out)",
            [("Комиссия", "1% + 0,7 EUR"), ("Top-up", "1%"), ("Лимиты", "max 5 000 EUR")],
            "Сеттл",
            [("Комиссия", "0%"), ("Срок", "T+0"), ("Курс", "Kraken")],
            settle="EC / EEA, UK, CH и ещё ряд стран · H2H",
        ),
        card(
            "🇪🇺 OCT Out",
            ["OCT", "EUR", "Trusted · WW"],
            "Выплаты (pay-out)",
            [("Комиссия", "3,5% + 0,6 EUR"), ("Top-up", "0,5%"), ("Лимиты", "1 – 20 000 EUR")],
            "Сеттл",
            [("Комиссия", "0%"), ("Срок", "T+0"), ("Курс", "Kraken")],
            settle="WW, с ограничениями по странам и бренду карты · H2H",
        ),
        card(
            "🇵🇱 Польша · BLIK",
            ["BLIK", "PLN", "FTD / STD"],
            "Вход (pay-in)",
            [("FTD", "8,5% + 2 PLN"), ("Trusted", "7% + 2 PLN"), ("Лимиты", "25 – 8 000 PLN")],
            "Сеттл",
            [("Комиссия", "2%"), ("Срок", "T+3"), ("Refund", "15 EUR")],
            settle="успешные транзакции",
        ),
        card(
            "🇸🇪 Швеция · Swish",
            ["Swish", "SEK", "FTD"],
            "Вход (pay-in)",
            [("Комиссия", "9% + 6 SEK")],
            "Сеттл",
            [("Комиссия", "2%"), ("Срок", "T+4")],
        ),
        card(
            "🇦🇹 Австрия · EPS",
            ["EPS", "EUR", "FTD"],
            "Вход (pay-in)",
            [("FTD", "8% + 0,50 EUR"), ("Trusted", "6% + 0,40 USD"), ("Лимиты", "5 – 5 000 EUR")],
            "Сеттл",
            [("Комиссия", "2%"), ("Срок", "T+4"), ("Refund", "15 EUR")],
        ),
        card(
            "🇵🇹 Португалия · MB WAY",
            ["MB WAY", "EUR", "Trusted / FTD"],
            "Вход (pay-in)",
            [("FTD", "8% + 0,50 EUR"), ("Trusted", "6,5% + 0,40 EUR"), ("Лимиты", "5 – 5 000 EUR")],
            "Сеттл",
            [("Комиссия", "2%"), ("Срок", "T+4"), ("Refund", "25 EUR")],
        ),
        card(
            "🇪🇸 Испания · Bizum",
            ["Bizum", "EUR", "Trusted"],
            "Вход (pay-in)",
            [("Комиссия", "7% + 0,50 EUR"), ("Лимиты", "5 – 5 000 EUR")],
            "Сеттл",
            [("Комиссия", "1,5%"), ("Срок", "T+3"), ("Refund", "15 EUR")],
            settle="Redirect · курс Kraken",
        ),
        card(
            "🇵🇹 Португалия · Multibanco",
            ["Multibanco", "EUR", "Trusted / FTD"],
            "Вход (pay-in)",
            [("Trusted", "6% + 0,40 EUR"), ("FTD", "7,5% + 0,40 EUR"), ("Лимиты", "5 – 5 000 EUR")],
            "Сеттл",
            [("Комиссия", "1,5%"), ("Срок", "T+3"), ("Refund", "25 EUR")],
            settle="Redirect · курс Kraken",
        ),
        card(
            "🇮🇹 Италия · MyBank",
            ["MyBank", "EUR", "Trusted / FTD"],
            "Вход (pay-in)",
            [("Trusted", "5,5% + 0,40 EUR"), ("FTD", "7% + 0,40 EUR"), ("Лимиты", "5 – 5 000 EUR")],
            "Сеттл",
            [("Комиссия", "1,5%"), ("Срок", "T+3"), ("Refund", "25 EUR")],
            settle="Redirect · курс Kraken",
        ),
        card(
            "🇲🇩 Молдова · MIA",
            ["MIA Classic", "MDL", "Trusted"],
            "Вход (pay-in)",
            [("Комиссия", "11%"), ("Лимиты", "100 – 20 000 MDL")],
            "Сеттл",
            [("Комиссия", "1,5%"), ("Срок", "T+2"), ("Курс", "курс банка")],
            settle="Redirect · обеспечительный депозит 5 000 USD · refund 25 EUR",
        ),
        card(
            "🇩🇪 Германия · Klarna",
            ["Klarna", "EUR", "Trusted"],
            "Вход (pay-in)",
            [("Комиссия", "8%"), ("Лимиты", "5 – 5 000 EUR"), ("Статус", "запуск уточняется")],
            "Сеттл",
            [("Комиссия", "1,5%"), ("Срок", "T+3"), ("Refund", "25 EUR")],
            settle="ставка ориентировочная · Redirect · Kraken",
        ),
        card(
            "🇨🇭 Швейцария · Twint",
            ["Twint", "CHF", "Trusted"],
            "Вход (pay-in)",
            [("Комиссия", "6%"), ("Лимиты", "5 – 5 000 CHF"), ("Статус", "запуск уточняется")],
            "Сеттл",
            [("Комиссия", "1,5%"), ("Срок", "T+3"), ("Refund", "30 EUR")],
            settle="ставка ориентировочная · Redirect · Kraken",
        ),
    ]
    eu_table = [
        ["🇪🇺 Open Banking", "3,5% + 0,50 EUR", "—", "T+1 · IBAN 0% / USDT 1,5%"],
        ["🇪🇺 Cards Trusted", "7,3% / 8,3% + 0,60 EUR", "—", "T+3 · 2%"],
        ["🇪🇺 Cards FTD", "10,3% + 0,60 EUR", "—", "T+7 · 2%"],
        ["🇳🇱 iDEAL", "5,2% / 8% + фикс.", "—", "T+4 · 2%"],
        ["🇧🇪 Bancontact", "5,7% / 8% + фикс.", "—", "T+4 · 2%"],
        ["🇪🇺 SEPA Out", "—", "1% + 0,7 EUR", "T+0 · 0%"],
        ["🇪🇺 OCT Out", "—", "3,5% + 0,6 EUR", "T+0 · 0%"],
        ["🇵🇱 BLIK", "8,5% / 7% + 2 PLN", "—", "T+3 · 2%"],
        ["🇸🇪 Swish", "9% + 6 SEK", "—", "T+4 · 2%"],
        ["🇦🇹 EPS", "8% + 0,50 / 6% + 0,40 USD", "—", "T+4 · 2%"],
        ["🇵🇹 MB WAY", "8% + 0,50 / 6,5% + 0,40", "—", "T+4 · 2%"],
        ["🇪🇸 Bizum", "7% + 0,50 EUR", "—", "T+3 · 1,5%"],
        ["🇵🇹 Multibanco", "6% / 7,5% + 0,40 EUR", "—", "T+3 · 1,5%"],
        ["🇮🇹 MyBank", "5,5% / 7% + 0,40 EUR", "—", "T+3 · 1,5%"],
        ["🇲🇩 MIA", "11%", "—", "T+2 · 1,5%"],
        ["🇩🇪 Klarna", "8%", "—", "T+3 · 1,5%"],
        ["🇨🇭 Twint", "6%", "—", "T+3 · 1,5%"],
    ]
    parts.append(region("Европа", "EC + EEA, локальные методы и карты", eu_cards, eu_table))

    mena_cards = [
        card("🇧🇭 Бахрейн", ["BenefitPay", "BHD", "MENA"],
             "Вход (pay-in)", [("Комиссия", "8,5%"), ("Лимиты", "1 – 1 000 BHD")],
             "Выплаты (pay-out)", [("Комиссия", "4%"), ("Лимиты", "1 – 1 000 BHD")],
             settle="T+0 · 0,5% + $5 · Binance"),
        card("🇮🇶 Ирак", ["IBAN / phone · SuperQi · Zain Cash", "MENA"],
             "Вход (pay-in)", [("Комиссия", "8,5%"), ("Лимиты", "1 000 – 2 000 000")],
             "Выплаты (pay-out)", [("Комиссия", "4%"), ("Лимиты", "5 000 – 3 000 000")],
             "Банки", "Al-Rafidain, FIB",
             settle="T+0 · 0,5% · Binance"),
        card("🇯🇴 Иордания", ["Orange Money · CliQ", "JOD", "FTD / STD"],
             "Вход (pay-in)", [("Комиссия", "8,7%"), ("Лимиты", "1 – 1 000 JOD")],
             "Выплаты (pay-out)", [("Комиссия", "5%"), ("Лимиты", "5 – 1 000 JOD")],
             settle="T+0 · 2% · Binance P2P · Redirect / H2H"),
        card("🇱🇧 Ливан", ["Whish (P2P)", "USD", "FTD / TTD"],
             "Вход (pay-in)", [("Комиссия", "8,5%"), ("Лимиты", "$5 – $1 000")],
             "Выплаты (pay-out)", [("Комиссия", "4%"), ("Лимиты", "$5 – $1 000")],
             settle="USDT · T+0 · 0,5% + $5 · USD 1:1 · H2H"),
        card("🇲🇦 Марокко", ["Bank transfer", "MAD", "FTD + Trusted"],
             "Вход (pay-in)", [("Комиссия", "9%"), ("Лимиты", "20 – 5 000 MAD")],
             "Выплаты (pay-out)", [("Комиссия", "4,5%"), ("Лимиты", "20 – 5 000 MAD")],
             "Банки", "Bank of Africa, Al Barid, CIH, BMCE, Societe General · H2H",
             settle="T+0 · 2,5% · курс Binance"),
        card("🇸🇦 Саудовская Аравия", ["Barq Wallet", "SAR", "FTD / STD"],
             "Вход (pay-in)", [("Комиссия", "8,5%"), ("Лимиты", "10 – 1 000 SAR")],
             "Выплаты (pay-out)", [("Комиссия", "4%"), ("Лимиты", "10 – 1 500 SAR")],
             settle="T+0 · 0,5% · Binance P2P"),
        card("🇸🇾 Сирия", ["Sham Cash", "SYP", "FTD / STD"],
             "Вход (pay-in)", [("Комиссия", "8,5%"), ("Лимиты", "10 – 5 000 SYP")],
             "Выплаты (pay-out)", [("Комиссия", "4%"), ("Лимиты", "10 – 5 000 SYP")],
             settle="T+0 · 0,5% + $5 · daily rate · Redirect / H2H"),
        card("🇦🇪 ОАЭ", ["Bank transfer IBAN", "AED", "FTD / Trusted"],
             "Вход (pay-in)", [("Комиссия", "9,7%"), ("Метод", "IBAN")],
             "Выплаты (pay-out)", [("Комиссия", "5,5%"), ("Метод", "IBAN")],
             settle="2%"),
        card("🇩🇿 Алжир", ["BaridiMob", "DZD", "FTD / Trusted"],
             "Вход (pay-in)", [("Комиссия", "8,5%"), ("Метод", "BaridiMob P2P")],
             "Выплаты (pay-out)", [("Комиссия", "4%"), ("Статус", "доступность уточняется")],
             settle="2% · у поставщика канал временно offline"),
    ]
    mena_table = [
        ["🇧🇭 Бахрейн", "8,5%", "4%", "T+0 · 0,5% + $5"],
        ["🇮🇶 Ирак", "8,5%", "4%", "T+0 · 0,5%"],
        ["🇯🇴 Иордания", "8,7%", "5%", "2%"],
        ["🇱🇧 Ливан", "8,5%", "4%", "0,5% + $5"],
        ["🇲🇦 Марокко", "9%", "4,5%", "T+0 · 2,5%"],
        ["🇸🇦 Саудовская Аравия", "8,5%", "4%", "T+0 · 0,5%"],
        ["🇸🇾 Сирия", "8,5%", "4%", "0,5% + $5"],
        ["🇦🇪 ОАЭ", "9,7%", "5,5%", "2%"],
        ["🇩🇿 Алжир", "8,5%", "4%", "2%"],
    ]
    parts.append(region("Ближний Восток и Северная Африка", "MENA", mena_cards, mena_table))

    africa = [
        ("🇧🇯 Бенин", "Mobile Money", "6%", "4,5%", "3% · T+3", "MTN, Moov, CELTIS"),
        ("🇧🇫 Буркина-Фасо", "Mobile Money", "6%", "5,1%", "3% · T+3", "Moov, Orange"),
        ("🇨🇩 DRC", "Mobile Money", "4,5%", "4%", "2,5% · T+5", "Orange, Airtel, Africell"),
        ("🇪🇬 Египет", "Кошельки и банки", "7,6%", "4% + 6/45 EGP", "4,3% · T+3", "InstaPay, Orange, Vodafone, Etisalat, Fawry · 6 EGP momo, 45 EGP банк"),
        ("🇬🇲 Гамбия", "Mobile Money", "6%", "5,5%", "3,5% · T+3", "Afrimoney, Wave, Gamcell, Qcell, Africell"),
        ("🇬🇭 Гана", "Mobile Money", "6%", "5%", "3% · T+3", "MTN, AirtelTigo, Telecel, Vodacom"),
        ("🇨🇮 Кот-д’Ивуар", "Mobile Money", "6,5%", "6%", "3% · T+3", "MTN, Moov, Orange, Wave"),
        ("🇰🇪 Кения", "M-Pesa / Airtel", "4,4%", "3,5%", "3% · T+3", "M-Pesa, Airtel, банк на выплатах"),
        ("🇳🇬 Нигерия", "Bank transfer", "4,5%", "3,2%", "3% · T+3", "PayAttitude, Opay, Palmpay, банк"),
        ("🇷🇼 Руанда", "Mobile Money", "6,6%", "4%", "3% · T+3", "MTN, Airtel"),
        ("🇸🇳 Сенегал", "Mobile Money", "6,5%", "6%", "3% · T+3", "Orange, Wave, MTN, Yas"),
        ("🇿🇦 ЮАР", "EFT", "8,5%", "5% + 115 ZAR", "3% · T+3", "EFT, все банки"),
        ("🇹🇿 Танзания", "Mobile Money", "5,6%", "4%", "3% · T+3", "Tigo, Vodacom, Halotel, Airtel"),
        ("🇹🇬 Того", "Mobile Money", "6,4%", "5,5%", "3,5% · T+3", "T-money, Moov"),
        ("🇺🇬 Уганда", "Mobile Money", "5,2%", "4,5%", "3% · T+3", "MTN, Airtel"),
        ("🇿🇲 Замбия", "Mobile Money", "6%", "4,7%", "3% · T+3 – T+7", "Zamtel, Airtel, MTN"),
        ("🇸🇱 Сьерра-Леоне", "Orange", "6,5%", "5,5%", "3%", "Orange"),
        ("🇨🇲 Камерун", "Mobile Money", "5,2%", "4,7%", "3%", "MTN, Orange"),
        ("🇱🇷 Либерия", "Mobile Money", "6%", "5%", "2,5%", "MTN, Orange"),
        ("🇬🇳 Гвинея", "Mobile Money", "6%", "6%", "3%", "Orange, MTN"),
    ]
    af_cards = []
    af_table = []
    for title, method, pin, pout, settle, methods in africa:
        af_cards.append(card(
            title, [method, "Африка", "Gambling / Forex"],
            "Вход (pay-in)", [("Комиссия", pin), ("Метод", method)],
            "Выплаты (pay-out)", [("Комиссия", pout), ("Методы", methods)],
            settle=settle,
        ))
        af_table.append([title, pin, pout, settle])
    parts.append(region("Африка", "Mobile money, кошельки и банковские переводы", af_cards, af_table))

    latam_cards = [
        card("🇲🇽 Мексика", ["Bank VA / SPEI", "MXN", "LATAM"],
             "Вход (pay-in)", [("Комиссия", "2,5% + 4 MXN"), ("Лимиты", "10 – 50 000 MXN")],
             "Выплаты (pay-out)", [("Комиссия", "1,5% + 4 MXN"), ("Лимиты", "10 – 50 000 MXN")],
             settle="по запросу · daily rate"),
        card("🇦🇷 Аргентина", ["P2C · CVU / CBU", "ARS", "FTD + STD"],
             "Вход (pay-in)", [("Комиссия", "5,5%"), ("Лимиты", "4 000 – 2 000 000 ARS")],
             "Выплаты (pay-out)", [("Комиссия", "3%"), ("Лимиты", "4 000 – 2 000 000 ARS")],
             "Условия", "H2H · ликвидность без лимита · конверсия 85%+",
             settle="2%"),
        card("🇧🇷 Бразилия · PIX", ["PIX", "BRL", "FTD / Trusted"],
             "Вход (pay-in)", [("Комиссия", "4,5%"), ("Лимиты", "R$ 10 – 15 000")],
             "Выплаты (pay-out)", [("Комиссия", "2%"), ("Лимиты", "R$ 10 – 15 000")],
             settle="USDT · 2% · T+0 · курс Binance spot"),
        card("🇨🇴 Колумбия", ["Nequi / Bank", "COP", "FTD / STD"],
             "Вход (pay-in)", [("Nequi", "4,5% + 1 000 COP")],
             "Выплаты (pay-out)", [("Банк", "3% + 3 000 COP")],
             settle="3%"),
    ]
    latam_table = [
        ["🇲🇽 Мексика", "2,5% + 4 MXN", "1,5% + 4 MXN", "по запросу"],
        ["🇦🇷 Аргентина", "5,5%", "3%", "2%"],
        ["🇧🇷 PIX", "4,5%", "2%", "USDT 2% · T+0"],
        ["🇨🇴 Колумбия", "4,5% + 1 000 COP", "3% + 3 000 COP", "3%"],
    ]
    parts.append(region("Латинская Америка", "SPEI, CVU, PIX и локальные методы", latam_cards, latam_table))

    apac_cards = [
        card("🇹🇷 Турция", ["Havale / IBAN Fast", "TRY", "FTD / Trusted"],
             "Вход (pay-in)", [("Комиссия", "8,5%"), ("Минимум", "250")],
             "Выплаты (pay-out)", [("Комиссия", "3,5%"), ("Ордер", "100 000 TRY · 4–10")],
             settle="2,5% · курс XE + 3% / Binance P2P"),
        card("🇲🇳 Монголия", ["IBAN / QR", "MNT", "FTD / Trusted"],
             "Вход (pay-in)", [("Комиссия", "8,5%"), ("Лимиты", "5 000 – 5 000 000 MNT")],
             "Выплаты (pay-out)", [("Комиссия", "4%"), ("Банки", "Khaan, Arig, Golomt и другие")],
             settle="2% · курс XE + 4%"),
        card("🇰🇷 Южная Корея", ["P2P bank transfer", "KRW", "FTD / Trusted"],
             "Вход (pay-in)", [("Комиссия", "9,5%"), ("Лимиты", "30 000 – 5 000 000 KRW")],
             "Выплаты (pay-out)", [("Комиссия", "5%"), ("Лимиты", "30 000 – 5 000 000 KRW")],
             settle="T+0 · курс Google USD/KRW + 10% · H2H / Redirect"),
        card("🇮🇳 Индия", ["UPI / IMPS", "INR", "FTD / STD / Trust"],
             "Вход (pay-in)", [("Комиссия", "8%"), ("Лимиты", "200 – 200 000 INR")],
             "Выплаты (pay-out)", [("Комиссия", "4,5% + 6 INR"), ("Лимиты", "100 – 200 000 INR")],
             settle="T+0 · USDT 0,5% · XE + 11 · H2H"),
        card("🇧🇩 Бангладеш", ["bKash · Nagad", "BDT", "FTD / Trusted"],
             "Вход (pay-in)", [("Комиссия", "7,1%")],
             "Выплаты (pay-out)", [("Комиссия", "3,7%")],
             settle="0,5%"),
        card("🇵🇰 Пакистан", ["EasyPaisa · JazzCash", "PKR", "FTD / Trusted"],
             "Вход (pay-in)", [("Комиссия", "8%"), ("Метод", "кошельки и банк")],
             "Выплаты (pay-out)", [("Комиссия", "4%")],
             settle="0,5%"),
        card("🇱🇰 Шри-Ланка", ["Банки и кошельки", "LKR", "FTD / Trusted"],
             "Вход (pay-in)", [("Комиссия", "10%")],
             "Выплаты (pay-out)", [("Комиссия", "4,5%")],
             "Методы", "Hattan, Commercial, Upay, LOLC, Dialog Finance, Sampath, NDB, Nations Trust",
             settle="0,5%"),
        card("🇳🇵 Непал", ["eSewa", "NPR", "FTD / Trusted"],
             "Вход (pay-in)", [("Комиссия", "10%")],
             "Выплаты (pay-out)", [("Комиссия", "4,5%")],
             settle="0,5%"),
        card("🇰🇭 Камбоджа", ["KHQR (Bakong) / ABA PAY", "APAC"],
             "Вход (pay-in)", [("Комиссия", "6,5%"), ("Лимиты", "10 – 10 000")],
             "Выплаты (pay-out)", [("Комиссия", "3%"), ("Лимиты", "10 – 10 000")],
             settle="T+0 · daily rate · доступность метода и валюта лимита уточняются"),
        card("🇮🇩 Индонезия", ["QRIS / DANA", "IDR"],
             "Вход (pay-in)", [("Комиссия", "3,5%"), ("Лимиты", "50 000 – 50 000 000 IDR")],
             "Выплаты (pay-out)", [("Комиссия", "2% + 800 IDR"), ("Лимиты", "50 000 – 50 000 000 IDR")],
             settle="D0 · daily rate"),
        card("🇱🇦 Лаос", ["Bank transfer / QR", "LAK"],
             "Вход (pay-in)", [("Комиссия", "6%"), ("Метод", "перевод или QR")],
             "Выплаты (pay-out)", [("Комиссия", "4%"), ("Метод", "банковский перевод")],
             "Лимиты", "100 000 – 50 000 000 LAK · объём сеттла 100 – 20 000 USDT",
             settle="D0 · курс USDT в день сеттла"),
        card("🇲🇾 Малайзия", ["DuitNow", "MYR"],
             "Вход (pay-in)", [("Комиссия", "3,5%"), ("Депозит", "RM 20 – 49 999"), ("QR", "RM 20 – 4 999")],
             "Выплаты (pay-out)", [("Комиссия", "2%"), ("Лимиты", "RM 50 – 4 999")],
             settle="по запросу · daily rate"),
        card("🇵🇭 Филиппины · GCash", ["GCash / USDT", "PHP"],
             "Вход (pay-in)", [("Комиссия", "4%"), ("Лимиты", "100 – 50 000 PHP")],
             "Выплаты (pay-out)", [("Комиссия", "1,5% + 5 PHP"), ("Лимиты", "100 – 50 000 PHP")],
             settle="T+0 · 0,5% · success rate 80–88% · callback API"),
        card("🇵🇭 Филиппины · GCash Intent", ["GCash Intent", "PHP", "FTD / Trusted"],
             "Вход (pay-in)", [("Комиссия", "6%")],
             "Выплаты (pay-out)", [("Комиссия", "1,5%")],
             settle="0,5%"),
        card("🇵🇭 Филиппины · Maya", ["Maya", "PHP", "FTD / Trusted"],
             "Вход (pay-in)", [("Комиссия", "3,3%")],
             "Выплаты (pay-out)", [("Комиссия", "1,7%")],
             settle="0,5%"),
        card("🇻🇳 Вьетнам", ["VietQR / MoMo", "VND"],
             "Вход (pay-in)", [("Комиссия", "2,5%"), ("Лимиты", "200 000 – 200 000 000 VND")],
             "Выплаты (pay-out)", [("Комиссия", "1%"), ("Лимиты", "200 000 – 200 000 000 VND")],
             settle="D0 · daily rate"),
        card("🇹🇭 Таиланд", ["Bank / Prompt QR", "THB", "FTD / Trusted"],
             "Вход (pay-in)", [("Комиссия", "6,2%"), ("Статус", "доступность уточняется")],
             "Выплаты (pay-out)", [("Комиссия", "2,8%")],
             settle="2% · у поставщика канал временно offline"),
        card("🇦🇺 Австралия · PayID", ["PayID", "AUD", "FTD / Trusted"],
             "Вход (pay-in)", [("FTD", "11%"), ("Trusted", "9%"), ("Лимиты", "20 – 6 800 AUD")],
             "Выплаты (pay-out)", [("Комиссия", "5%"), ("Лимиты", "150 – 50 000 AUD")],
             settle="2,5% · T+3 · PayID также для Новой Зеландии"),
        card("🇳🇿 Новая Зеландия", ["Bank transfer", "NZD", "FTD / STD"],
             "Вход (pay-in)", [("Комиссия", "8% + 5 NZD")],
             "Выплаты (pay-out)", [("Комиссия", "5,5% + 5 NZD")],
             settle="3,2%"),
    ]
    apac_table = [
        ["🇹🇷 Турция", "8,5%", "3,5%", "2,5%"],
        ["🇲🇳 Монголия", "8,5%", "4%", "2%"],
        ["🇰🇷 Корея", "9,5%", "5%", "Google + 10%"],
        ["🇮🇳 Индия", "8%", "4,5% + 6 INR", "USDT 0,5%"],
        ["🇧🇩 Бангладеш", "7,1%", "3,7%", "0,5%"],
        ["🇵🇰 Пакистан", "8%", "4%", "0,5%"],
        ["🇱🇰 Шри-Ланка", "10%", "4,5%", "0,5%"],
        ["🇳🇵 Непал", "10%", "4,5%", "0,5%"],
        ["🇰🇭 Камбоджа", "6,5%", "3%", "T+0"],
        ["🇮🇩 Индонезия", "3,5%", "2% + 800 IDR", "D0"],
        ["🇱🇦 Лаос", "6%", "4%", "D0"],
        ["🇲🇾 Малайзия", "3,5%", "2%", "по запросу"],
        ["🇵🇭 GCash", "4%", "1,5% + 5 PHP", "0,5%"],
        ["🇵🇭 Intent", "6%", "1,5%", "0,5%"],
        ["🇵🇭 Maya", "3,3%", "1,7%", "0,5%"],
        ["🇻🇳 Вьетнам", "2,5%", "1%", "D0"],
        ["🇹🇭 Таиланд", "6,2%", "2,8%", "2%"],
        ["🇦🇺 PayID", "FTD 11% / Trusted 9%", "5%", "2,5%"],
        ["🇳🇿 Новая Зеландия", "8% + 5 NZD", "5,5% + 5 NZD", "3,2%"],
    ]
    parts.append(region("Азия, Евразия и Океания", "P2P, QR и локальные рельсы", apac_cards, apac_table))

    na_cards = [
        card("🇨🇦 Канада", ["Interac", "CAD", "FTD / Trusted"],
             "Вход (pay-in)", [("Комиссия", "6% + 1 CAD"), ("Условие", "фикс. за успех")],
             "Выплаты (pay-out)", [("Комиссия", "4 CAD")],
             settle="2,5%"),
    ]
    parts.append(region("Северная Америка", "Interac", na_cards, [["🇨🇦 Канада", "6% + 1 CAD", "4 CAD", "2,5%"]]))
    return "\n".join(parts)


CLIENT_ROWS = [
    ("Центральная Азия и Кавказ", "Казахстан", "QR Kaspi (QR ИП)", "10,5%", "—", "5 000 – 500 000 KZT", "T+1 · 5 USDT за вывод", "XE + 5% · баланс USDT", "VIP / Trusted, 10+ dep"),
    ("Центральная Азия и Кавказ", "Кыргызстан", "Local ELQR / Phone / Card", "8% (USDT)", "3,2% (USDT)", "in 500 – 1 000 000 · out 5 000 – 1 000 000 KGS", "USDT 1,5% · T+1", "XE + 2%", "FTD / Trusted"),
    ("Центральная Азия и Кавказ", "Кыргызстан", "Bakai Bank", "7,5%", "4,5%", "—", "2%", "—", "FTD / Trusted"),
    ("Центральная Азия и Кавказ", "Кыргызстан", "Phone", "7%", "4%", "—", "2%", "—", "FTD / Trusted"),
    ("Центральная Азия и Кавказ", "Казахстан", "Cross из KG, Card / Phone", "8%", "2%", "in 3 000 – 250 000 · out 20 000 – 150 000 KZT", "T+0", "XE + 5%", "FTD / Trusted"),
    ("Центральная Азия и Кавказ", "Казахстан", "Local Card / Phone", "10%", "3%", "in 20 000 – 500 000 · out 30 000 – 500 000 KZT", "T+0", "XE + 5%", "FTD / Trusted"),
    ("Центральная Азия и Кавказ", "Узбекистан", "HUMO / Uzcard", "7%", "4,5%", "in 5 000 – 5 000 000 · out 10 000 – 45 000 000 UZS", "по согласованию", "HTX 2–8", "P2P"),
    ("Центральная Азия и Кавказ", "Таджикистан", "IBT, DC, Alif, Spitamen, Orion, Eskhata", "8,5%", "4,5%", "150 – 35 000 TJS", "—", "Bybit 2–4 average", "P2P"),
    ("Центральная Азия и Кавказ", "Азербайджан", "P2P / M10", "11%", "2,5%", "M10 от 10 · P2P от 30 · до 5 000 AZN · out 100 – 1 000", "1,5% · T+1", "1,76 fix", "FTD / STD"),
    ("Центральная Азия и Кавказ", "Азербайджан", "Cards", "10,5%", "3%", "—", "2,5%", "—", "FTD / Trusted"),
    ("Центральная Азия и Кавказ", "Азербайджан", "Unibank, Leobank, ABB, Bank of Baku", "8,7%", "3,5%", "—", "2%", "—", "FTD / Trusted"),
    ("Европа", "EC + EEA", "Open Banking / PSD2", "3,5% + 0,50 EUR", "—", "10 – 10 000 EUR", "T+1 · IBAN 0% · USDT 1,5% Kraken", "Kraken", "HR"),
    ("Европа", "EC + EEA", "Cards Trusted", "EU 7,3% + 0,60 EUR · WW 8,3% + 0,60 EUR", "—", "5 – 2 500 EUR", "T+3 · 2%", "—", "Trusted"),
    ("Европа", "EC + EEA", "Cards FTD", "10,3% + 0,60 EUR", "—", "6 – 2 200 EUR", "T+7 · 2%", "—", "FTD"),
    ("Европа", "Нидерланды", "iDEAL", "Trusted 5,2% + 0,4 EUR · FTD 8% + 0,50 EUR", "—", "5 – 5 000 EUR", "T+4 · 2%", "Kraken", "Trusted / FTD"),
    ("Европа", "Бельгия", "Bancontact", "Trusted 5,7% + 0,4 EUR · FTD 8% + 0,50 EUR", "—", "5 – 5 000 EUR", "T+4 · 2%", "Kraken", "Trusted / FTD"),
    ("Европа", "SEPA", "SEPA Out", "—", "1% + 0,7 EUR", "max 5 000 EUR", "T+0 · 0%", "Kraken", "Trusted"),
    ("Европа", "WW", "OCT Out", "—", "3,5% + 0,6 EUR", "1 – 20 000 EUR", "T+0 · 0%", "Kraken", "Trusted"),
    ("Европа", "Польша", "BLIK", "FTD 8,5% + 2 PLN · Trusted 7% + 2 PLN", "—", "25 – 8 000 PLN", "T+3 · 2%", "daily market", "FTD / Trusted"),
    ("Европа", "Швеция", "Swish", "9% + 6 SEK", "—", "—", "T+4 · 2%", "—", "FTD"),
    ("Европа", "Австрия", "EPS", "FTD 8% + 0,50 EUR · Trusted 6% + 0,40 USD", "—", "5 – 5 000 EUR", "T+4 · 2%", "Kraken", "FTD / Trusted"),
    ("Европа", "Португалия", "MB WAY", "FTD 8% + 0,50 EUR · Trusted 6,5% + 0,40 EUR", "—", "5 – 5 000 EUR", "T+4 · 2%", "Kraken", "FTD / Trusted"),
    ("Европа", "Испания", "Bizum", "7% + 0,50 EUR", "—", "5 – 5 000 EUR", "T+3 · 1,5%", "Kraken", "Trusted"),
    ("Европа", "Португалия", "Multibanco", "Trusted 6% + 0,40 EUR · FTD 7,5% + 0,40 EUR", "—", "5 – 5 000 EUR", "T+3 · 1,5%", "Kraken", "Trusted / FTD"),
    ("Европа", "Италия", "MyBank", "Trusted 5,5% + 0,40 EUR · FTD 7% + 0,40 EUR", "—", "5 – 5 000 EUR", "T+3 · 1,5%", "Kraken", "Trusted / FTD"),
    ("Европа", "Молдова", "MIA Classic", "11%", "—", "100 – 20 000 MDL", "T+2 · 1,5%", "курс банка", "Trusted · депозит 5 000 USD"),
    ("Европа", "Германия", "Klarna", "8%", "—", "5 – 5 000 EUR", "T+3 · 1,5%", "Kraken", "Trusted · запуск уточняется"),
    ("Европа", "Швейцария", "Twint", "6%", "—", "5 – 5 000 CHF", "T+3 · 1,5%", "Kraken", "Trusted · запуск уточняется"),
    ("MENA", "Бахрейн", "BenefitPay", "8,5%", "4%", "1 – 1 000 BHD", "T+0 · 0,5% + $5", "Binance", "—"),
    ("MENA", "Ирак", "IBAN / SuperQi / Zain Cash", "8,5%", "4%", "in 1 000 – 2 000 000 · out 5 000 – 3 000 000", "T+0 · 0,5%", "Binance", "—"),
    ("MENA", "Иордания", "Orange Money / CliQ", "8,7%", "5%", "in 1 – 1 000 · out 5 – 1 000 JOD", "2%", "Binance P2P", "FTD / STD"),
    ("MENA", "Ливан", "Whish", "8,5%", "4%", "$5 – $1 000", "T+0 · 0,5% + $5", "USD 1:1", "FTD / TTD"),
    ("MENA", "Марокко", "Bank transfer", "9%", "4,5%", "20 – 5 000 MAD", "T+0 · 2,5%", "Binance", "FTD + Trusted"),
    ("MENA", "Саудовская Аравия", "Barq Wallet", "8,5%", "4%", "in 10 – 1 000 · out 10 – 1 500 SAR", "T+0 · 0,5%", "Binance P2P", "FTD / STD"),
    ("MENA", "Сирия", "Sham Cash", "8,5%", "4%", "10 – 5 000 SYP", "T+0 · 0,5% + $5", "daily rate", "FTD / STD"),
    ("MENA", "ОАЭ", "IBAN", "9,7%", "5,5%", "—", "2%", "—", "FTD / Trusted"),
    ("MENA", "Алжир", "BaridiMob", "8,5%", "4%", "—", "2%", "—", "доступность уточняется"),
    ("Африка", "Бенин", "MTN, Moov, CELTIS", "6%", "4,5%", "—", "3% · T+3", "—", "Gambling / Forex"),
    ("Африка", "Буркина-Фасо", "Moov, Orange", "6%", "5,1%", "—", "3% · T+3", "—", "Gambling / Forex"),
    ("Африка", "DRC", "Orange, Airtel, Africell", "4,5%", "4%", "—", "2,5% · T+5", "—", "—"),
    ("Африка", "Египет", "InstaPay, Orange, Vodafone, Fawry", "7,6%", "4% + 6/45 EGP", "—", "4,3% · T+3", "—", "Gambling / Forex · 6 EGP momo, 45 EGP банк"),
    ("Африка", "Гамбия", "Afrimoney, Wave, Gamcell, Qcell", "6%", "5,5%", "—", "3,5% · T+3", "—", "Gambling / Forex"),
    ("Африка", "Гана", "MTN, AT, Telecel", "6%", "5%", "—", "3% · T+3", "—", "Gambling / Forex"),
    ("Африка", "Кот-д’Ивуар", "MTN, Moov, Orange, Wave", "6,5%", "6%", "—", "3% · T+3", "—", "Gambling / Forex"),
    ("Африка", "Кения", "M-Pesa, Airtel", "4,4%", "3,5%", "—", "3% · T+3", "—", "Gambling / Forex"),
    ("Африка", "Нигерия", "Opay, Palmpay, банк", "4,5%", "3,2%", "—", "3% · T+3", "—", "Gambling / Forex"),
    ("Африка", "Руанда", "MTN, Airtel", "6,6%", "4%", "—", "3% · T+3", "—", "Gambling / Forex"),
    ("Африка", "Сенегал", "Orange, Wave, MTN", "6,5%", "6%", "—", "3% · T+3", "—", "Gambling / Forex"),
    ("Африка", "ЮАР", "EFT", "8,5%", "5% + 115 ZAR", "—", "3% · T+3", "—", "Forex"),
    ("Африка", "Танзания", "Tigo, Vodacom, Airtel, Halotel", "5,6%", "4%", "—", "3% · T+3", "—", "Gambling / Forex"),
    ("Африка", "Того", "T-money, Moov", "6,4%", "5,5%", "—", "3,5%", "—", "Gambling / Forex"),
    ("Африка", "Уганда", "MTN, Airtel", "5,2%", "4,5%", "—", "3%", "—", "Gambling / Forex"),
    ("Африка", "Замбия", "Zamtel, Airtel, MTN", "6%", "4,7%", "—", "3%", "—", "Gambling / Forex"),
    ("Африка", "Сьерра-Леоне", "Orange", "6,5%", "5,5%", "—", "3%", "—", "Gambling / Forex"),
    ("Африка", "Камерун", "MTN, Orange", "5,2%", "4,7%", "—", "3%", "—", "Gambling"),
    ("Африка", "Либерия", "MTN, Orange", "6%", "5%", "—", "2,5%", "—", "Gambling"),
    ("Африка", "Гвинея", "Orange, MTN", "6%", "6%", "—", "3%", "—", "Forex"),
    ("Латинская Америка", "Мексика", "SPEI / Bank VA", "2,5% + 4 MXN", "1,5% + 4 MXN", "10 – 50 000 MXN", "по запросу", "daily rate", "—"),
    ("Латинская Америка", "Аргентина", "CVU / CBU", "5,5%", "3%", "4 000 – 2 000 000 ARS", "2%", "—", "FTD + STD · H2H"),
    ("Латинская Америка", "Бразилия", "PIX", "4,5%", "2%", "R$ 10 – 15 000", "USDT 2% · T+0", "Binance spot", "FTD / Trusted"),
    ("Латинская Америка", "Колумбия", "Nequi / банк", "4,5% + 1 000 COP", "3% + 3 000 COP", "—", "3%", "—", "FTD / STD"),
    ("Азия и Океания", "Турция", "Havale / IBAN", "8,5%", "3,5%", "минимум 250", "2,5%", "XE + 3% / Binance P2P", "FTD / Trusted"),
    ("Азия и Океания", "Монголия", "IBAN / QR", "8,5%", "4%", "5 000 – 5 000 000 MNT", "2%", "XE + 4%", "FTD / Trusted"),
    ("Азия и Океания", "Южная Корея", "P2P bank", "9,5%", "5%", "30 000 – 5 000 000 KRW", "T+0", "Google USD/KRW + 10%", "FTD / Trusted"),
    ("Азия и Океания", "Индия", "UPI / IMPS", "8%", "4,5% + 6 INR", "in 200 – 200 000 · out 100 – 200 000 INR", "USDT 0,5% · T+0", "XE + 11", "FTD / STD / Trust"),
    ("Азия и Океания", "Бангладеш", "bKash / Nagad", "7,1%", "3,7%", "—", "0,5%", "—", "FTD / Trusted"),
    ("Азия и Океания", "Пакистан", "EasyPaisa / JazzCash / банк", "8%", "4%", "—", "0,5%", "—", "FTD / Trusted"),
    ("Азия и Океания", "Шри-Ланка", "Банки и кошельки", "10%", "4,5%", "—", "0,5%", "—", "FTD / Trusted"),
    ("Азия и Океания", "Непал", "eSewa", "10%", "4,5%", "—", "0,5%", "—", "FTD / Trusted"),
    ("Азия и Океания", "Камбоджа", "KHQR / ABA PAY", "6,5%", "3%", "10 – 10 000", "T+0", "daily rate", "уточняется"),
    ("Азия и Океания", "Индонезия", "QRIS / DANA", "3,5%", "2% + 800 IDR", "50 000 – 50 000 000 IDR", "D0", "daily rate", "—"),
    ("Азия и Океания", "Лаос", "QR / перевод", "6%", "4%", "100 000 – 50 000 000 LAK", "D0", "USDT в день сеттла", "—"),
    ("Азия и Океания", "Малайзия", "DuitNow", "3,5%", "2%", "депозит RM 20 – 49 999 · QR до 4 999 · out RM 50 – 4 999", "по запросу", "daily rate", "—"),
    ("Азия и Океания", "Филиппины", "GCash / USDT", "4%", "1,5% + 5 PHP", "100 – 50 000 PHP", "0,5% · T+0", "daily rate", "—"),
    ("Азия и Океания", "Филиппины", "GCash Intent", "6%", "1,5%", "—", "0,5%", "—", "FTD / Trusted"),
    ("Азия и Океания", "Филиппины", "Maya", "3,3%", "1,7%", "—", "0,5%", "—", "FTD / Trusted"),
    ("Азия и Океания", "Вьетнам", "VietQR / MoMo", "2,5%", "1%", "200 000 – 200 000 000 VND", "D0", "daily rate", "—"),
    ("Азия и Океания", "Таиланд", "Bank / Prompt QR", "6,2%", "2,8%", "—", "2%", "—", "доступность уточняется"),
    ("Азия и Океания", "Австралия и Новая Зеландия", "PayID", "FTD 11% · Trusted 9%", "5%", "in 20 – 6 800 · out 150 – 50 000 AUD", "2,5%", "daily market", "FTD / Trusted"),
    ("Азия и Океания", "Новая Зеландия", "Bank transfer", "8% + 5 NZD", "5,5% + 5 NZD", "—", "3,2%", "—", "FTD / STD"),
    ("Северная Америка", "Канада", "Interac", "6% + 1 CAD", "4 CAD", "—", "2,5%", "—", "FTD / Trusted"),
]


def style_book(ws, headers):
    fill = PatternFill("solid", fgColor="0C24FB")
    font = Font(color="FFFFFF", bold=True, name="Calibri")
    thin = Border(
        left=Side(style="thin", color="E8EAEF"),
        right=Side(style="thin", color="E8EAEF"),
        top=Side(style="thin", color="E8EAEF"),
        bottom=Side(style="thin", color="E8EAEF"),
    )
    ws.append(headers)
    for cell in ws[1]:
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    ws.auto_filter.ref = ws.dimensions
    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 22
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            cell.border = thin
            cell.font = Font(name="Calibri", size=11)
    for i, _ in enumerate(headers, 1):
        ws.column_dimensions[get_column_letter(i)].width = 28
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.oddHeader.left.text = "AvaPay"
    ws.oddFooter.right.text = "Страница &P из &N"
    ws.print_title_rows = "1:1"
    ws.page_setup.horizontalCentered = True
    ws.sheet_view.showGridLines = False


def write_client():
    wb = Workbook()
    ws = wb.active
    ws.title = "Ставки для клиентов"
    headers = ["Регион", "Страна", "Метод", "Pay-in", "Pay-out", "Лимиты", "Сеттл", "Курс", "Трафик"]
    ws.append(headers)
    for row in CLIENT_ROWS:
        ws.append(list(row))
    style_book_only(ws)
    wb.save(CLIENT_XLSX)


def style_book_only(ws):
    fill = PatternFill("solid", fgColor="0C24FB")
    font = Font(color="FFFFFF", bold=True, name="Calibri")
    thin = Border(
        left=Side(style="thin", color="E8EAEF"),
        right=Side(style="thin", color="E8EAEF"),
        top=Side(style="thin", color="E8EAEF"),
        bottom=Side(style="thin", color="E8EAEF"),
    )
    for cell in ws[1]:
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    ws.auto_filter.ref = ws.dimensions
    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 22
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            cell.border = thin
            cell.font = Font(name="Calibri", size=11)
    for i in range(1, ws.max_column + 1):
        ws.column_dimensions[get_column_letter(i)].width = 26
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.print_title_rows = "1:1"
    ws.page_setup.horizontalCentered = True
    ws.sheet_view.showGridLines = False
    ws.oddHeader.left.text = "AvaPay · ставки"
    ws.oddFooter.right.text = "Стр. &P / &N"
    ws.page_margins.left = 0.4
    ws.page_margins.right = 0.4
    ws.sheet_properties.pageSetUpPr.fitToPage = True


INTERNAL = [
    # region, country, provider, method, in, out, settle, cycle, in_client, out_client, settle_client, note
    ("Центральная Азия", "Казахстан", "Прямой оффер", "QR Kaspi (QR ИП)", "10,5%", "—", "T+1, 5 USDT за вывод", "T+1", "10,5%", "—", "T+1 · 5 USDT", "Клиентская ставка задана отдельно, надбавка не применялась"),
    ("Центральная Азия", "Кыргызстан", "AvaPay", "ELQR / Phone / Card", "7%", "3,2%", "0%", "T+0", "8%", "3,2%", "1,5% · T+1", "Pay-in и сеттл подняты по Connpay. Payout 3,2% выше"),
    ("Центральная Азия", "Кыргызстан", "WinnerPay", "Bakai Bank", "6,5%", "4%", "1,5%", "—", "7,5%", "4,5%", "2%", "База выше на payout, чем у local"),
    ("Центральная Азия", "Кыргызстан", "WinnerPay", "KGS Phone", "6%", "3,5%", "1,5%", "—", "7%", "4%", "2%", "Отдельный метод"),
    ("Центральная Азия", "Казахстан", "AvaPay", "Cross из KG", "8%", "2%", "без доп. комиссии", "T+0", "8%", "2%", "T+0", "Собственный оффер"),
    ("Центральная Азия", "Казахстан", "AvaPay", "Local Card / Phone", "10%", "3%", "без доп. комиссии", "T+0", "10%", "3%", "T+0", "Собственный оффер"),
    ("Центральная Азия", "Узбекистан", "AvaPay", "HUMO / Uzcard", "7%", "4,5%", "по согласованию", "—", "7%", "4,5%", "по согласованию", "Собственный оффер выше базы WinnerPay"),
    ("Центральная Азия", "Узбекистан", "WinnerPay", "HUMO/Uzcard/Visa/MC", "3,7%", "2,5%", "1,5%", "—", "—", "—", "—", "Временно offline, в клиентский оффер не брали: ставки ниже"),
    ("Центральная Азия", "Таджикистан", "AvaPay", "P2P банки", "8,5%", "4,5%", "—", "—", "8,5%", "4,5%", "—", "Собственный оффер"),
    ("Центральная Азия", "Азербайджан", "AvaPay", "P2P", "9%", "2,5%", "0%", "T+0", "11%", "2,5%", "1,5% · T+1", "Pay-in и сеттл подняты по Connpay. Payout оставлен"),
    ("Центральная Азия", "Азербайджан", "WinnerPay", "Cards", "9,5%", "2,5%", "2%", "—", "10,5%", "3%", "2,5%", "Отдельный метод, надбавка к этой базе"),
    ("Центральная Азия", "Азербайджан", "WinnerPay", "Unibank, Leobank, ABB, Bank of Baku", "7,7%", "3%", "1,5%", "—", "8,7%", "3,5%", "2%", "Отдельный метод"),
    ("Европа", "EC+EEA", "AvaPay Europe", "Open Banking", "3,5% + 0,50 EUR", "—", "IBAN 0% / USDT 1,5%", "T+1", "3,5% + 0,50 EUR", "—", "без изменений", "Собственный оффер"),
    ("Европа", "EC+EEA", "AvaPay Europe", "Cards Trusted", "EU 7% + 0,35 / non-EU 7,5% + 0,35", "—", "1%", "T+3", "7,3% / 8,3% + 0,60 EUR", "—", "2%", "WinnerPay база выше после надбавки"),
    ("Европа", "EC+EEA", "WinnerPay", "EU Cards Trusted", "6,3% + 0,60 EUR", "—", "1,5%", "T+3", "7,3% + 0,60 EUR", "—", "2%", "Выбрана эта база против AvaPay 7% + 0,35"),
    ("Европа", "EC+EEA", "WinnerPay", "WW Cards Trusted", "7,3% + 0,60 EUR", "—", "1,5%", "T+3", "8,3% + 0,60 EUR", "—", "2%", "Выше non-EU 7,5% + 0,35"),
    ("Европа", "EC+EEA", "AvaPay Europe", "Cards FTD", "9,6% + 0,40 EUR", "—", "1,5%", "T+7", "10,3% + 0,60 EUR", "—", "2%", "Заменено более высокой базой WinnerPay"),
    ("Европа", "EC+EEA", "WinnerPay", "WW Cards FTD", "9,3% + 0,60 EUR", "—", "1,5%", "T+5", "10,3% + 0,60 EUR", "—", "2%", "9,3+1 и фикс 0,60 выше, чем 9,6+0,40"),
    ("Европа", "Нидерланды", "AvaPay Europe", "iDEAL Trusted", "5,2% + 0,4 EUR", "—", "1%", "T+3", "5,2% + 0,4 EUR", "—", "2%", "Trusted оставлен, FTD поднят"),
    ("Европа", "Нидерланды", "WinnerPay", "iDEAL FTD", "7% + 0,50 EUR", "—", "1,5%", "T+4", "8% + 0,50 EUR", "—", "2%", "Выше AFF FTD 7,7% + 0,4"),
    ("Европа", "Бельгия", "AvaPay Europe", "Bancontact Trusted", "5,7% + 0,4 EUR", "—", "1%", "T+3", "5,7% + 0,4 EUR", "—", "2%", "Trusted оставлен"),
    ("Европа", "Бельгия", "WinnerPay", "Bancontact FTD", "7% + 0,50 EUR", "—", "1,5%", "T+4", "8% + 0,50 EUR", "—", "2%", "Процент после надбавки выше 7,2%"),
    ("Европа", "Польша", "WinnerPay", "BLIK FTD", "7% + 2 PLN", "—", "1,5%", "T+4", "8,5% + 2 PLN", "—", "2%", "Ниже Connpay FTD 7,5%"),
    ("Европа", "Польша", "WinnerPay", "BLIK STD", "6% + 2 PLN", "—", "1,5%", "T+4", "7% + 2 PLN", "—", "2%", "Совпадает с Connpay Trusted после надбавки"),
    ("Европа", "Швеция", "WinnerPay", "Swish", "8% + 6 SEK", "—", "1,5%", "T+4", "9% + 6 SEK", "—", "2%", "Новый метод"),
    ("Европа", "Австрия", "WinnerPay", "EPS", "7% + 0,50 EUR", "—", "1,5%", "T+4", "8% + 0,50 EUR", "—", "2%", "Новый метод"),
    ("Европа", "Португалия", "WinnerPay", "MB WAY", "7% + 0,50 EUR", "—", "1,5%", "T+4", "8% + 0,50 EUR", "—", "2%", "Новый метод"),
    ("Европа", "SEPA", "AvaPay Europe", "SEPA Out", "—", "1% + 0,7 EUR", "0%", "T+0", "—", "1% + 0,7 EUR", "0%", "Собственный оффер"),
    ("Европа", "WW", "AvaPay Europe", "OCT Out", "—", "3,5% + 0,6 EUR", "0%", "T+0", "—", "3,5% + 0,6 EUR", "0%", "Собственный оффер"),
    ("MENA", "Марокко", "Ambrix", "Bank transfer", "7,5%", "3,5%", "по запросу", "—", "9%", "4,5%", "2,5%", "Pay-in 7,5 ниже WinnerPay 8"),
    ("MENA", "Марокко", "Avadapay May 2026", "Bank of Africa, Al Barid, BMCE", "<1M 7% / ≥5M 6,5%", "4%", "USDT 0,5% / fiat 1%", "T+0", "9%", "4,5%", "2,5%", "Payout 4% — максимальный"),
    ("MENA", "Марокко", "WinnerPay", "Bank transfer", "8%", "3,8%", "2%", "—", "9%", "4,5%", "2,5%", "Pay-in 8% и сеттл 2% — максимальные"),
    ("MENA", "Иордания", "Ambrix", "Orange Money", "7,5%", "3,5%", "0%", "T+0", "8,7%", "5%", "2%", "Ниже WinnerPay"),
    ("MENA", "Иордания", "WinnerPay", "Orange Money, CliQ", "7,7%", "4,5%", "1,5%", "—", "8,7%", "5%", "2%", "Максимальные ставки"),
    ("MENA", "ОАЭ", "WinnerPay", "IBAN", "8,7%", "5%", "1,5%", "—", "9,7%", "5,5%", "2%", "Новый регион"),
    ("MENA", "Алжир", "WinnerPay", "BaridiMob", "7,5%", "3,5%", "1,5%", "—", "8,5%", "4%", "2%", "Временно offline, в оффер с пометкой"),
    ("Африка", "Бенин", "Avadapay May 2026", "MTN, Moov", "5%", "4%", "2,5%", "T+3", "6%", "4,5%", "3%", "Максимум среди трёх источников"),
    ("Африка", "Бенин", "WinnerPay Gambling", "MTN, Moov", "4,9%", "4%", "2,5%", "—", "6%", "4,5%", "3%", "Ниже"),
    ("Африка", "Бенин", "WinnerPay Forex", "MTN, Moov, CELTIS", "4,7%", "4%", "2,5%", "—", "6%", "4,5%", "3%", "Ниже, метод CELTIS добавлен"),
    ("Африка", "Буркина-Фасо", "Avadapay May 2026", "Moov, Orange", "4,5%", "4,5%", "2,5%", "T+3", "6%", "5,1%", "3%", "Сеттл максимальный"),
    ("Африка", "Буркина-Фасо", "WinnerPay Gambling", "Orange", "5%", "4,6%", "2%", "—", "6%", "5,1%", "3%", "Pay-in и payout максимальные"),
    ("Африка", "Египет", "Avadapay May 2026", "E-wallet", "6% / 5%", "2,5%", "1,5%", "T+3", "7,6%", "4%", "4,3%", "Pay-in ниже ch2"),
    ("Африка", "Египет", "WinnerPay ch1", "Orange, Fawry, Vodafone, банк", "4,7%", "2,6% + 6 EGP / 45 EGP", "3,8%", "—", "7,6%", "4%", "4,3%", "Сеттл 3,8% максимальный, фикс. сохранён"),
    ("Африка", "Египет", "WinnerPay ch2", "Vodafone, Etisalat, Orange, InstaPay, Fawry", "6,6%", "3,5%", "1,5%", "—", "7,6%", "4%", "4,3%", "Pay-in и payout максимальные"),
    ("Африка", "Египет", "WinnerPay ch3", "Orange / InstaPay / Vodafone", "5,5%", "3,5%", "1,5%", "—", "7,6%", "4%", "4,3%", "Ниже ch2"),
    ("Африка", "Нигерия", "Avadapay May 2026", "PayAttitude, Opay, Palmpay", "2,2%", "1,5% + 100 NGN", "1,5%", "T+3", "4,5%", "3,2%", "3%", "Ниже forex ch2"),
    ("Африка", "Нигерия", "WinnerPay Gambling", "Bank transfer", "2,6%", "1% + 500 NGN", "2%", "—", "4,5%", "3,2%", "3%", "Ниже"),
    ("Африка", "Нигерия", "WinnerPay Forex 1", "PalmPay, Opay", "3,2%", "1% + 400 NGN", "2,5%", "—", "4,5%", "3,2%", "3%", "Сеттл максимальный"),
    ("Африка", "Нигерия", "WinnerPay Forex 2", "Opay, Bank transfer", "3,5%", "2,7%", "2,5%", "—", "4,5%", "3,2%", "3%", "Pay-in и payout максимальные"),
    ("Африка", "ЮАР", "Avadapay May 2026", "EFT", "7,5%", "4,5% + 115 ZAR", "2%", "T+3", "8,5%", "5% + 115 ZAR", "3%", "Pay-in максимальный, фикс. 115 ZAR сохранён"),
    ("Африка", "ЮАР", "WinnerPay Forex", "EFT all banks", "5%", "4,5%", "2,5%", "—", "8,5%", "5% + 115 ZAR", "3%", "Сеттл 2,5% максимальный"),
    ("Африка", "Кения", "WinnerPay Forex", "Mpesa, Airtel, bank", "3,2%", "3%", "2,5%", "—", "4,4%", "3,5%", "3%", "Payout и сеттл максимальные"),
    ("Африка", "Кения", "WinnerPay Gambling", "MPESA, Airtel", "3,4%", "2,7%", "2%", "—", "4,4%", "3,5%", "3%", "Pay-in максимальный"),
    ("Африка", "Кения", "Avadapay May 2026", "Mpesa", "2,5%", "2% + 100 KES", "1% + 4 000 KES", "T+3", "4,4%", "3,5%", "3%", "Проценты ниже, фикс. не складывался с более высоким процентом"),
    ("Азия", "Индия", "Ambrix", "UPI / IMPS", "6,5%", "3,5% + 6 INR", "USDT 0%", "T+0", "8%", "4,5% + 6 INR", "0,5%", "Процент ниже WinnerPay, фикс. 6 INR сохранён"),
    ("Азия", "Индия", "WinnerPay", "UPI, PhonePe, PayTM, IMPS, GPay", "7%", "4%", "0%", "—", "8%", "4,5% + 6 INR", "0,5%", "Проценты максимальные"),
    ("Азия", "Монголия", "Ambrix", "IBAN / QR", "6,5%", "2,5%", "нет процента", "T+0", "8,5%", "4%", "2%", "Ниже WinnerPay"),
    ("Азия", "Монголия", "WinnerPay", "Khaan, Arig, Golomt", "7,5%", "3,5%", "1,5%", "—", "8,5%", "4%", "2%", "Максимальные ставки"),
    ("Азия", "Корея", "Ambrix", "P2P", "7%", "3,5%", "нет процента, FX +8%", "T+0", "9,5%", "5%", "FX +10%", "Ниже"),
    ("Азия", "Корея", "WinnerPay", "P2P bank", "8,5%", "4,5%", "Google USD + 10%", "—", "9,5%", "5%", "FX +10%", "Максимум. +10% — курс, не комиссия сеттла"),
    ("Азия", "Турция", "Ambrix", "Havale / IBAN", "7,5%", "3%", "по запросу", "—", "8,5%", "3,5%", "2,5%", "Pay-in максимальный"),
    ("Азия", "Турция", "WinnerPay", "IBAN P2P", "6,7%", "3%", "2%", "—", "8,5%", "3,5%", "2,5%", "Сеттл 2% максимальный"),
    ("Азия", "Филиппины", "Ambrix", "GCash / USDT", "3%", "1% + 5 PHP", "нет процента", "T+0", "4%", "1,5% + 5 PHP", "0,5%", "Выше QR 2,5%, фикс. 5 PHP сохранён"),
    ("Азия", "Филиппины", "WinnerPay", "GCash QR", "2,5%", "1%", "0%", "—", "4%", "1,5% + 5 PHP", "0,5%", "Ниже Intent и Ambrix"),
    ("Азия", "Филиппины", "WinnerPay", "GCash Intent", "5%", "1%", "0%", "—", "6%", "1,5%", "0,5%", "Отдельный метод"),
    ("Азия", "Филиппины", "WinnerPay", "Maya", "2,3%", "1,2%", "0%", "—", "3,3%", "1,7%", "0,5%", "Отдельный метод"),
    ("Азия", "Бангладеш", "WinnerPay", "bKash, Nagad", "6,1%", "3,2%", "0%", "—", "7,1%", "3,7%", "0,5%", "0% сеттла считается указанной комиссией"),
    ("Азия", "Пакистан", "WinnerPay", "EasyPaisa, JazzCash, банк", "7%", "3,5%", "0%", "—", "8%", "4%", "0,5%", "Новый"),
    ("Азия", "Шри-Ланка", "WinnerPay", "Банки и кошельки", "9%", "4%", "0%", "—", "10%", "4,5%", "0,5%", "Новый"),
    ("Азия", "Непал", "WinnerPay", "eSewa", "9%", "4%", "0%", "—", "10%", "4,5%", "0,5%", "Новый"),
    ("Азия", "Таиланд", "WinnerPay", "Bank, Prompt QR", "5,2%", "2,3%", "1,5%", "—", "6,2%", "2,8%", "2%", "Временно offline"),
    ("Азия", "Австралия", "WinnerPay", "PayID", "9,2%", "4,5%", "2%", "—", "FTD 11% / Trusted 9%", "5%", "2,5%", "Payout и сеттл выше Connpay. Pay-in ниже"),
    ("Азия", "Новая Зеландия", "WinnerPay", "Bank transfer", "7% + 5 NZD", "5% + 5 NZD", "2,7%", "—", "8% + 5 NZD", "5,5% + 5 NZD", "3,2%", "Новый"),
    ("Латинская Америка", "Аргентина", "Сообщение партнёра", "CVU / CBU", "4%", "2%", "не указан", "—", "5,5%", "3%", "2%", "Ниже WinnerPay"),
    ("Латинская Америка", "Аргентина", "WinnerPay", "Bank transfer CVU", "4,5%", "2,5%", "1,5%", "—", "5,5%", "3%", "2%", "Максимальные ставки. Лимиты и H2H взяты из сообщения"),
    ("Латинская Америка", "Бразилия", "Сообщение партнёра", "PIX", "3,5%", "1,5%", "1,5%", "T+0", "4,5%", "2%", "2%", "Единственный источник"),
    ("Латинская Америка", "Колумбия", "WinnerPay", "Nequi", "3,5% + 1 000 COP", "—", "2,5%", "—", "4,5% + 1 000 COP", "—", "3%", "Pay-in"),
    ("Латинская Америка", "Колумбия", "WinnerPay", "Bank transfer", "—", "2,5% + 3 000 COP", "2,5%", "—", "—", "3% + 3 000 COP", "3%", "Pay-out"),
    ("Северная Америка", "Канада", "WinnerPay", "Interac", "5% + 1 CAD", "4 CAD", "2%", "—", "6% + 1 CAD", "4 CAD", "2,5%", "У payout нет процента, 4 CAD оставлены"),
    ("Африка", "Гана", "WinnerPay Forex", "AT, Telecel, MTN", "5%", "4,5%", "2,5%", "—", "6%", "5%", "3%", "Максимальные проценты. Фикс. 50 GHS из другого источника не складывался"),
    ("Африка", "Гана", "Avadapay May 2026", "MTN, AirtelTigo, Vodacom", "4%", "1,5% + 50 GHS", "2,5%", "T+3", "6%", "5%", "3%", "Процент ниже"),
    ("Африка", "Кот-д’Ивуар", "Avadapay May 2026", "MTN, Moov, Orange, Wave", "5,5%", "5,5%", "2,5%", "T+3", "6,5%", "6%", "3%", "Максимум"),
    ("Африка", "Сенегал", "Avadapay May 2026", "Orange", "5,5%", "5,5%", "2,5%", "T+3", "6,5%", "6%", "3%", "Максимум"),
    ("Африка", "Танзания", "WinnerPay Forex", "Tigo, Vodafone, Airtel, Halotel", "4,6%", "3,5%", "2,5%", "—", "5,6%", "4%", "3%", "Максимум"),
    ("Африка", "Того", "WinnerPay Forex", "Tmoney, Moov", "5,4%", "4,5%", "2,5%", "—", "6,4%", "5,5%", "3,5%", "Pay-in отсюда. Payout и сеттл выше в May 2026: 5% и 3%"),
    ("Африка", "Того", "Avadapay May 2026", "T-money, Moov", "5%", "5%", "3%", "T+3", "6,4%", "5,5%", "3,5%", "Payout и сеттл максимальные"),
    ("Африка", "Уганда", "Avadapay May 2026", "MTN, Airtel", "4%", "4%", "2%", "T+3", "5,2%", "4,5%", "3%", "Payout максимальный"),
    ("Африка", "Уганда", "WinnerPay Forex", "Airtel, MTN", "4,2%", "3,5% + bank 3 500 UGX", "2,5%", "—", "5,2%", "4,5%", "3%", "Pay-in и сеттл максимальные"),
    ("Африка", "Замбия", "WinnerPay Forex", "Zamtel, MTN, Airtel", "5%", "4,2%", "2,5%", "—", "6%", "4,7%", "3%", "Максимум. Цикл May 2026 до T+7"),
    ("Африка", "Руанда", "WinnerPay Gambling", "MTN, Airtel", "5,6%", "3,5%", "2%", "—", "6,6%", "4%", "3%", "Pay-in и payout максимальные"),
    ("Африка", "Руанда", "WinnerPay Forex", "MTN, Airtel", "5,5%", "1,5% + 5 500 RWF", "2,5%", "—", "6,6%", "4%", "3%", "Сеттл максимальный"),
    ("Африка", "Гамбия", "WinnerPay Gambling", "Gamcell, Qcell, Africell", "5%", "5%", "2%", "—", "6%", "5,5%", "3,5%", "Pay-in и payout максимальные"),
    ("Африка", "Гамбия", "Avadapay May 2026", "Afrimoney, Wave", "4%", "4%", "3%", "T+3", "6%", "5,5%", "3,5%", "Сеттл максимальный"),
    ("Африка", "DRC", "Avadapay May 2026", "Orange, Airtel, Africell", "3,5%", "3,5%", "2%", "T+5", "4,5%", "4%", "2,5%", "Единственный источник"),
    ("Африка", "Сьерра-Леоне", "WinnerPay Forex", "Orange", "5,5%", "5%", "2,5%", "—", "6,5%", "5,5%", "3%", "Payout и сеттл максимальные"),
    ("Африка", "Сьерра-Леоне", "WinnerPay Gambling", "Orange", "5,5%", "4,5%", "2%", "—", "6,5%", "5,5%", "3%", "Pay-in тот же"),
    ("Африка", "Камерун", "WinnerPay", "MTN, Orange", "4,2%", "4,2%", "2,5%", "—", "5,2%", "4,7%", "3%", "Единственный источник"),
    ("Африка", "Либерия", "WinnerPay", "MTN, Orange", "5%", "4,5%", "2%", "—", "6%", "5%", "2,5%", "Единственный источник"),
    ("Африка", "Гвинея", "WinnerPay Forex", "Orange, MTN", "5%", "5,5%", "2,5%", "—", "6%", "6%", "3%", "Единственный источник"),
    ("Европа", "EC+EEA", "Primepay", "Open Banking PayIn", "2,3% + 0,50 EUR", "—", "IBAN 0% / USDT 1,5%", "T+1", "3,5% + 0,50 EUR", "—", "без изменений", "2,3% + 1 п.п. = 3,3% ниже опубликованных 3,5%. KYB-пакет, лицензия в файле не указана"),
    ("Европа", "EC+EEA", "Connpay", "Cards Trusted Visa/MC, Apple Pay, Google Pay", "EU 5,80% + 0,35 EUR / non-EU 6,30% + 0,35 EUR", "—", "1%", "T+3", "7,3% / 8,3% + 0,60 EUR", "—", "2%", "После надбавки ниже текущего оффера. Лимиты и rolling reserve совпадают с карточкой"),
    ("Европа", "EC+EEA", "Connpay", "Cards FTD Visa/MC", "8,4% + 0,40 EUR", "—", "1,5%", "T+7", "10,3% + 0,60 EUR", "—", "2%", "После надбавки 9,4% ниже 10,3%"),
    ("Европа", "SEPA", "Connpay", "SEPA Out", "—", "1% + 0,7 EUR, top-up 1%", "0%", "T+0", "—", "1% + 0,7 EUR", "0%", "Совпадает с опубликованным оффером, повторная надбавка не применялась"),
    ("Европа", "WW", "Connpay", "OCT Out", "—", "3,5% + 0,6 EUR, top-up 0,5%", "0%", "T+0", "—", "3,5% + 0,6 EUR", "0%", "Совпадает с опубликованным оффером"),
    ("Европа", "Нидерланды", "Connpay", "iDEAL", "Trusted 4% + 0,4 / FTD 6,5% + 0,4", "—", "1%", "T+3", "5,2% + 0,4 / 8% + 0,50", "—", "2%", "После надбавки ниже текущих"),
    ("Европа", "Бельгия", "Connpay", "Bancontact", "Trusted 4,5% + 0,4 / FTD 6% + 0,4", "—", "1%", "T+3", "5,7% + 0,4 / 8% + 0,50", "—", "2%", "После надбавки ниже текущих"),
    ("Европа", "Польша", "Connpay", "BLIK", "Trusted 6% + 2 PLN / FTD 7,5% + 2 PLN", "—", "1,5%", "T+3", "7% + 2 PLN / 8,5% + 2 PLN", "—", "2%", "FTD выше WinnerPay. Лимиты 25–8 000 PLN"),
    ("Европа", "Австрия", "Connpay", "EPS", "Trusted 5% + 0,40 USD / FTD 6,5% + 0,40 USD", "—", "1%", "T+3", "6% + 0,40 USD / 8% + 0,50 EUR", "—", "2%", "FTD процент ниже WinnerPay. Trusted добавлен отдельной строкой"),
    ("Европа", "Португалия", "Connpay", "MB WAY", "Trusted 5,5% + 0,4 / FTD 7% + 0,4", "—", "1%", "T+3", "6,5% + 0,40 / 8% + 0,50", "—", "2%", "FTD фикс ниже WinnerPay. Trusted добавлен"),
    ("Европа", "Испания", "Connpay", "Bizum", "6% + 0,50 EUR", "—", "1%", "T+3", "7% + 0,50 EUR", "—", "1,5%", "Новый метод. Trusted, лимиты 5–5 000 EUR"),
    ("Европа", "Португалия", "Connpay", "Multibanco", "Trusted 5% + 0,4 / FTD 6,5% + 0,4", "—", "1%", "T+3", "6% + 0,40 / 7,5% + 0,40", "—", "1,5%", "Новый метод"),
    ("Европа", "Италия", "Connpay", "MyBank", "Trusted 4,5% + 0,4 / FTD 6% + 0,4", "—", "1%", "T+3", "5,5% + 0,40 / 7% + 0,40", "—", "1,5%", "Новый метод"),
    ("Европа", "Молдова", "Connpay", "MIA Classic", "10%", "—", "1%", "T+2", "11%", "—", "1,5%", "Новый метод. Депозит 5 000 USD"),
    ("Европа", "Германия", "Connpay", "Klarna", "~7%", "—", "1%", "T+3", "8%", "—", "1,5%", "В оффере October помечен как upcoming в ноябре. Ставка ориентировочная, запуск уточняется"),
    ("Европа", "Швеция", "Connpay", "Swish", "~5%", "—", "1%", "T+3", "9% + 6 SEK", "—", "2%", "После надбавки ниже WinnerPay. В клиентскую карточку не переносили"),
    ("Европа", "Швейцария", "Connpay", "Twint", "~5%", "—", "1%", "T+3", "6%", "—", "1,5%", "Upcoming в исходном оффере. Запуск уточняется"),
    ("Центральная Азия", "Кыргызстан", "Connpay", "P2P phone, ELQR, Mbank, Bakai", "7%", "2,3%", "1% + FX Binance +0,5% от 10 000 USDT", "T+1", "8%", "3,2%", "1,5%", "Pay-in и сеттл выше собственного. Payout ниже"),
    ("Центральная Азия", "Узбекистан", "Connpay", "Humo / Uzcard", "3,5%", "2%", "1%", "T+1", "7%", "4,5%", "по согласованию", "Ниже собственного. В оффере пометка maintenance"),
    ("Центральная Азия", "Азербайджан", "Connpay", "Quasi ecom", "9,5%", "2,5%", "1%", "T+1", "10,5%", "3%", "2,5%", "Совпадает с Cards после надбавки. Сеттл ниже текущего 2,5%"),
    ("Центральная Азия", "Азербайджан", "Connpay", "P2P / M10", "10%", "нет", "1%", "T+1", "11%", "2,5%", "1,5%", "Pay-in выше собственного P2P. Курс в источнике 1,75, в карточке оставлен 1,76"),
    ("Евразия", "Турция", "Connpay", "Havale, Papara, A101, Kliq и другие кошельки", "7%", "1%", "1% + курс Paribu +3%", "T+0", "8,5%", "3,5%", "2,5%", "После надбавки ниже текущего. Методы только во внутреннем списке"),
    ("Россия", "Россия", "Connpay", "OCT RUB Metal", "—", "4%", "0%", "T+0", "—", "—", "—", "Не Европа. В клиентский оффер не переносили. Курс Rapira +0,5%"),
    ("Россия", "Россия", "Connpay", "Transgran UZS", "10,5%", "—", "1%", "T+2", "—", "—", "—", "Не Европа. В клиентский оффер не переносили"),
    ("Океания", "Австралия / Новая Зеландия", "Connpay", "PayID", "FTD 10% / Trusted 8%", "3,5%", "1,5%", "T+3", "FTD 11% / Trusted 9%", "5%", "2,5%", "Pay-in выше WinnerPay. Payout и сеттл оставлены более высокие"),
]


def write_internal():
    INTERNAL_XLSX.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Исходные и выбор"
    headers = [
        "Регион", "Страна", "Поставщик", "Метод",
        "Pay-in исходный", "Pay-out исходный", "Сеттл исходный", "Цикл",
        "Pay-in клиенту", "Pay-out клиенту", "Сеттл клиенту", "Как выбрали",
    ]
    ws.append(headers)
    for row in INTERNAL:
        ws.append(list(row))
    style_book_only(ws)
    wb.save(INTERNAL_XLSX)


def write_neutral():
    """Contact-free copy: logo only, no site, no messenger, no named manager."""
    text = HTML.read_text()
    text = text.replace(
        """        <img src="logo.png" alt="AvaPay" />
        <div>
          <h1>AvaPay</h1>
          <p>Payment Solution · PSP</p>
        </div>""",
        '        <img src="logo.png" alt="AvaPay" />',
    )
    text = text.replace(
        """        <strong>Коммерческое предложение</strong>
        для партнёров<br />
        promo.avapay.net
        <a class="pdf-download" href="AvaPay-partner-offer.pdf" download>Скачать PDF</a><a class="pdf-download" href="AvaPay-partner-rates.xlsx" download>Скачать ставки Excel</a>""",
        """        <strong>Коммерческое предложение</strong>
        для партнёров""",
    )
    text = text.replace(
        "Офферы разложены по регионам. QR Kaspi стоит первым. Детали подключения и онбординг — через персонального менеджера в Telegram.",
        "Офферы разложены по регионам. QR Kaspi стоит первым.",
    )
    text = text.replace(
        """        <h3>Онбординг через <span class="hl">@avapay_manager</span> — без веб-форм</h3>
        <p>Быстрый старт: обсуждение гео, ставок, лимитов и интеграции напрямую с менеджером.</p>
      </div>
      <a class="btn" href="https://t.me/avapay_manager" style="background:#fff;color:var(--primary)">Написать в Telegram</a>""",
        """        <h3>Онбординг без веб-форм</h3>
        <p>Гео, ставки, лимиты и интеграция согласуются отдельно.</p>
      </div>""",
    )
    text = text.replace(
        "<li><strong>Онбординг:</strong> персональный менеджер, без веб-форм</li>",
        "<li><strong>Онбординг:</strong> без веб-форм</li>",
    )
    text = text.replace(
        "<li><strong>Поддержка:</strong> 24/7 по рабочим гео · эскалация через менеджера</li>",
        "<li><strong>Поддержка:</strong> 24/7 по рабочим гео</li>",
    )
    text = text.replace(
        '        <p class="info-contact">Telegram: @avapay_manager · avapay.net</p>\n',
        "",
    )
    text = text.replace(
        "<li><span><strong>Напишите менеджеру</strong> в Telegram — укажите гео и тип трафика</span></li>",
        "<li><span><strong>Согласуйте гео</strong> и тип трафика</span></li>",
    )
    text = text.replace(
        "<p>Напишите менеджеру: укажите страны, объёмы и тип трафика — подготовим индивидуальные условия.</p>\n        <div>\n          <a class=\"btn\" href=\"https://t.me/avapay_manager\">@avapay_manager</a>\n          <a class=\"btn btn-outline\" href=\"https://avapay.net/\">Платформа avapay.net</a>\n        </div>",
        "<p>Укажите страны, объёмы и тип трафика — условия подключения согласуются отдельно.</p>",
    )
    leaked = []
    for needle in ("t.me", "avapay.net", "promo.avapay", "@avapay", "Telegram", "telegram"):
        if needle in text:
            leaked.append(needle)
    if leaked:
        raise SystemExit(f"neutral copy still has: {leaked}")
    out = ROOT / "partner-offer-neutral.html"
    out.write_text(text)
    print("neutral", out)


def splice():
    text = HTML.read_text()
    start = text.find('    <div class="offer-page offer-page--lead">')
    if start < 0:
        start = text.find('    <div class="offer-page offer-page--flow">')
    end = text.find('    <section class="print-sheet print-sheet--last">')
    if start < 0 or end < 0:
        raise SystemExit(f"markers missing {start} {end}")
    block = (
        '    <div class="offer-page offer-page--flow">\n'
        + build_html()
        + "\n    </div>\n    </section>\n\n"
    )
    text = text[:start] + block + text[end:]
    old_table_start = text.find('      <section class="rates-card">\n        <h3>Сводка ставок по гео</h3>')
    old_table_end = text.find('      </section>\n\n      <section class="footer-cta">')
    if old_table_start > 0 and old_table_end > old_table_start:
        text = text[:old_table_start] + text[old_table_end:]
    text = text.replace(
        "Ниже — актуальные офферы по странам.",
        "Офферы разложены по регионам. QR Kaspi стоит первым.",
    )
    pdf_link = '<a class="pdf-download" href="AvaPay-partner-offer.pdf" download>Скачать PDF</a>'
    xlsx_link = '<a class="pdf-download" href="AvaPay-partner-rates.xlsx" download>Скачать ставки Excel</a>'
    if xlsx_link not in text:
        text = text.replace(pdf_link, pdf_link + xlsx_link)
    HTML.write_text(text)


if __name__ == "__main__":
    splice()
    write_client()
    write_internal()
    write_neutral()
    print("html", HTML.stat().st_size)
    print("client", CLIENT_XLSX)
    print("internal", INTERNAL_XLSX)
