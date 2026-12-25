#!/usr/bin/env python3
"""Проверка платёжной страницы так, как её открывает клиент.

Ключи мерчанта не нужны и заявка от Melbet не создаётся.
Без аргументов скрипт открывает публичную форму ПСБ, которую видит клиент.
Можно передать ссылку на оплату или UUID уже созданной заявки.

  python3 scripts/check_client_payment_page.py
  python3 scripts/check_client_payment_page.py https://pay.avapay12332.bid/<uuid>
  python3 scripts/check_client_payment_page.py <uuid>

Проверяются SSL, доступность, скорость ответа, медиафайлы и ссылки.
Телефон в отчёте маскируется.
"""
from __future__ import annotations

import argparse
import json
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

PREVIEW_ID = "00000000-0000-4000-8000-000000000001"
DEFAULT_PAY = "https://pay.avapay12332.bid"
SLOW_SECONDS = 2.0
FAIL_SECONDS = 5.0
CERT_WARN_DAYS = 14
UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
ATTR_RE = re.compile(r"""(?:src|href)=["']([^"']+)["']""", re.I)
CSS_URL_RE = re.compile(r"""url\((['"]?)(/[^)'"]+)\1\)""")
MEDIA_PATHS = (
    "/assets/index-B3HOBS7X.css",
    "/assets/index-DeMuMjTB.js",
    "/fonts/inter-cyrillic.woff2",
    "/fonts/inter-latin.woff2",
    "/instructions/vasl-logo.png",
    "/instructions/psb-vasl-1.png",
    "/instructions/psb-vasl-2.png",
    "/instructions/psb-vasl-3.png",
    "/instructions/psb-vasl-4.png",
    "/instructions/psb-vasl-5.png",
    "/instructions/psb-vasl-6.png",
    "/instructions/psb-vasl-7.png",
)
BANK_NAMES = {
    "vasl": "Васл",
    "dushanbe": "Душанбе Сити",
}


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

    def info(self, text: str) -> None:
        print(f"  ..   {text}")


def mask_phone(value: str) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    return f"***{digits[-4:]}" if len(digits) >= 4 else "—"


def client_bank_name(requisite: dict) -> str:
    label = str(requisite.get("bank_label") or "").strip()
    if label:
        return label
    bank = str(requisite.get("bank") or "").strip()
    return BANK_NAMES.get(bank, bank or "—")


def client_page_url(target: str, pay_host: str) -> str:
    target = (target or "").strip()
    host = pay_host.rstrip("/")
    if not target:
        return f"{host}/paymentRequest/{PREVIEW_ID}/"
    if UUID_RE.match(target):
        return f"{host}/{target}/"
    return target


def fetch(url: str, *, data: bytes | None = None, headers: dict | None = None, timeout: float = 20.0) -> dict:
    req_headers = {"User-Agent": "client-payment-page-check/1", "Accept": "*/*"}
    if headers:
        req_headers.update(headers)
    if data is not None and "Content-Type" not in req_headers:
        req_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        url,
        data=data,
        headers=req_headers,
        method="POST" if data is not None else "GET",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            return {
                "status": response.status,
                "headers": {key.lower(): value for key, value in response.headers.items()},
                "body": body,
                "elapsed": time.perf_counter() - started,
                "error": "",
                "url": response.geturl(),
            }
    except urllib.error.HTTPError as exc:
        body = exc.read() if exc.fp else b""
        return {
            "status": exc.code,
            "headers": {key.lower(): value for key, value in (exc.headers.items() if exc.headers else [])},
            "body": body,
            "elapsed": time.perf_counter() - started,
            "error": str(exc),
            "url": url,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": 0,
            "headers": {},
            "body": b"",
            "elapsed": time.perf_counter() - started,
            "error": str(exc),
            "url": url,
        }


def note_speed(report: Report, label: str, result: dict) -> None:
    if result["status"] == 0:
        report.fail(f"{label}: нет ответа ({result['error']})")
        return
    elapsed = result["elapsed"]
    if not 200 <= result["status"] < 400:
        report.fail(f"{label}: HTTP {result['status']}, {elapsed:.2f} с")
        return
    if elapsed > FAIL_SECONDS:
        report.fail(f"{label}: HTTP {result['status']}, {elapsed:.2f} с")
    elif elapsed > SLOW_SECONDS:
        report.warn(f"{label}: HTTP {result['status']}, {elapsed:.2f} с, дольше {SLOW_SECONDS:.0f} с")
    else:
        report.ok(f"{label}: HTTP {result['status']}, {elapsed:.2f} с")


def is_local_host(host: str) -> bool:
    host = (host or "").lower()
    return host in {"localhost", "127.0.0.1", "pay.localhost"} or host.endswith(".localhost")


def check_ssl(report: Report, url: str) -> None:
    parsed = urlparse(url)
    print(f"SSL {parsed.hostname}")
    if parsed.scheme != "https" or is_local_host(parsed.hostname or ""):
        report.info(f"{parsed.hostname or url} без публичного HTTPS, сертификат не проверяется")
        return
    host = parsed.hostname or ""
    port = parsed.port or 443
    started = time.perf_counter()
    try:
        context = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=10) as raw:
            with context.wrap_socket(raw, server_hostname=host) as wrapped:
                cert = wrapped.getpeercert()
                proto = wrapped.version()
    except Exception as exc:  # noqa: BLE001
        report.fail(f"сертификат {host} не прошёл проверку: {exc}")
        return
    elapsed = time.perf_counter() - started
    not_after = cert.get("notAfter") if cert else None
    if not not_after:
        report.fail(f"сертификат {host} без срока действия")
        return
    expires = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
    days = (expires - datetime.now(timezone.utc)).total_seconds() / 86400
    subject = dict(item[0] for item in cert.get("subject", ()))
    issuer = dict(item[0] for item in cert.get("issuer", ()))
    report.ok(
        f"{host}: {proto}, {elapsed:.2f} с, до {expires:%d.%m.%Y}, "
        f"CN {subject.get('commonName', '—')}, издатель {issuer.get('commonName', '—')}"
    )
    if days < 0:
        report.fail(f"сертификат {host} истёк")
    elif days < CERT_WARN_DAYS:
        report.warn(f"сертификат {host} истекает через {days:.0f} дн.")


def media_kind(path: str, body: bytes, content_type: str) -> str | None:
    lowered = path.lower()
    ctype = (content_type or "").lower()
    if lowered.endswith(".png"):
        return None if body.startswith(b"\x89PNG\r\n\x1a\n") else "файл не PNG"
    if lowered.endswith(".woff2"):
        return None if body.startswith(b"wOF2") else "файл не WOFF2"
    if lowered.endswith(".css"):
        return None if "css" in ctype or b"{" in body[:200] else "ответ не похож на CSS"
    if lowered.endswith(".js"):
        head = body.lstrip()[:80].lower()
        if head.startswith(b"<!doctype") or head.startswith(b"<html"):
            return "вместо скрипта пришла HTML-страница"
        return None if len(body) > 1000 else "скрипт слишком короткий"
    return None


def check_media(report: Report, origin: str) -> None:
    print("Медиафайлы")
    for path in MEDIA_PATHS:
        result = fetch(origin + path)
        note_speed(report, path, result)
        if result["status"] != 200 or not result["body"]:
            report.fail(f"{path} не открылся")
            continue
        problem = media_kind(path, result["body"], result["headers"].get("content-type", ""))
        if problem:
            report.fail(f"{path}: {problem}")
        else:
            report.ok(f"{path}: {len(result['body'])} байт, тип {result['headers'].get('content-type', '—')}")


def html_links(html: str, origin: str) -> list[str]:
    found: list[str] = []
    for raw in ATTR_RE.findall(html):
        if raw.startswith(("data:", "javascript:", "mailto:", "#")):
            continue
        found.append(urljoin(origin + "/", raw))
    return found


def check_page_links(report: Report, origin: str, html: str) -> None:
    print("Ссылки страницы")
    links = html_links(html, origin)
    if not links:
        report.fail("в HTML нет ссылок на скрипт и стили")
        return
    for url in links:
        result = fetch(url)
        note_speed(report, url, result)
        if result["status"] != 200 or not result["body"]:
            report.fail(f"ссылка не открылась: {url}")
        else:
            report.ok(f"ссылка открылась: {urlparse(url).path}")
        if urlparse(url).path.endswith(".css"):
            css = result["body"].decode("utf-8", errors="replace")
            for font in CSS_URL_RE.findall(css):
                font_url = urljoin(origin + "/", font[1])
                font_result = fetch(font_url)
                if font_result["status"] == 200 and font_result["body"].startswith(b"wOF2"):
                    report.ok(f"шрифт из CSS открылся: {font[1]}")
                else:
                    report.fail(f"шрифт из CSS не открылся: {font[1]}")


def form_post(origin: str, pay_id: str, action: str) -> dict:
    payload = json.dumps({"action": action, "click_step": 1}).encode("utf-8")
    return fetch(f"{origin}/api/v2/external/payments/payins/forms/{pay_id}", data=payload)


def print_client_view(report: Report, body: dict) -> str:
    requisite = body.get("requisite") if isinstance(body.get("requisite"), dict) else {}
    phone = "".join(ch for ch in str(requisite.get("requisite") or "") if ch.isdigit())
    actions = body.get("actions") if isinstance(body.get("actions"), list) else []
    print("Как страница отображается клиенту")
    report.info(f"сумма {body.get('amount')} RUB")
    report.info(f"банк {client_bank_name(requisite)}, страна {requisite.get('bank_country') or '—'}")
    report.info(f"получатель {requisite.get('name') or '—'}")
    report.info(f"телефон {mask_phone(phone)}")
    if "1click" in actions:
        report.info("клиент видит кнопку перехода в приложение банка")
    elif "requisites" in actions:
        report.info("клиент видит реквизиты без кнопки приложения")
    else:
        report.info("на странице нет реквизитов для оплаты")
    return phone


def check_form(report: Report, origin: str, pay_id: str) -> dict:
    print("Данные, которые страница показывает клиенту")
    show = form_post(origin, pay_id, "show")
    note_speed(report, "форма show", show)
    try:
        payload = json.loads(show["body"].decode("utf-8") or "{}")
    except json.JSONDecodeError:
        payload = {}
    body = payload.get("response") if isinstance(payload.get("response"), dict) else {}
    if show["status"] != 200 or not body:
        report.fail(f"форма не отдала данные, HTTP {show['status']}")
        return {}
    phone = print_client_view(report, body)
    if body.get("status") != 0:
        report.fail(f"форма не в ожидании оплаты, status={body.get('status')}")
    else:
        report.ok("форма ждёт оплату")
    if not (phone.startswith("992") and len(phone) == 12):
        report.fail("реквизит не таджикский телефон, кнопка ПСБ может не собрать ссылку")
    else:
        report.ok("реквизит — телефон +992")

    click = form_post(origin, pay_id, "1click")
    note_speed(report, "форма 1click", click)
    try:
        clicked = json.loads(click["body"].decode("utf-8") or "{}").get("response") or {}
    except json.JSONDecodeError:
        clicked = {}
    android_urls = clicked.get("android_urls") if isinstance(clicked.get("android_urls"), list) else []
    ios_urls = clicked.get("ios_urls") if isinstance(clicked.get("ios_urls"), list) else []
    android = str(clicked.get("android_url") or "")
    redirect = str(clicked.get("redirect") or "")
    links = [item for item in (android_urls or [android]) if item]
    if not links:
        report.fail("кнопка банка не получила ссылку приложения")
    else:
        report.ok(f"кнопка банка получила ссылок Android {len(android_urls) or 1}, iOS {len(ios_urls) or 1}")
        if phone and not any(phone in item for item in links):
            report.fail("в ссылках банка нет телефона заявки")
        else:
            report.ok("ссылка банка содержит телефон заявки")
        schemes = [item for item in links if item.startswith(("psbmobile://", "intent://", "bank100000000010://"))]
        if len(schemes) != len(links):
            report.warn("среди ссылок банка есть адрес, который не является ссылкой приложения")
    if redirect.startswith("http") and urlparse(redirect).netloc != urlparse(origin).netloc:
        report.fail(f"после кнопки клиент уходит на другой домен: {redirect}")
    elif redirect:
        launch = fetch(urljoin(origin + "/", redirect))
        note_speed(report, "страница открытия банка", launch)
        html = launch["body"].decode("utf-8", errors="replace")
        if launch["status"] != 200:
            report.fail("страница открытия банка не открылась")
        elif "psbmobile://" in html or "intent://" in html:
            report.ok("страница открытия банка содержит ссылку приложения")
        else:
            report.fail("страница открытия банка без ссылки приложения")
    return body


def check_form_script(report: Report, origin: str, html: str) -> None:
    print("Скрипт формы")
    script_url = ""
    for url in html_links(html, origin):
        if urlparse(url).path.endswith(".js"):
            script_url = url
            break
    if not script_url:
        report.fail("в HTML нет скрипта формы")
        return
    result = fetch(script_url)
    text = result["body"].decode("utf-8", errors="replace")
    if result["status"] != 200 or "1click" not in text:
        report.fail("скрипт формы не вызывает 1click")
        return
    if "android_url" in text:
        report.ok("после кнопки скрипт открывает ссылку банка")
    elif "redirect" in text:
        report.warn("скрипт открывает страницу запуска и не берёт прямую ссылку банка из ответа")
    else:
        report.fail("скрипт формы не открывает ссылку банка")


def check_payment_page(report: Report, page_url: str) -> None:
    parsed = urlparse(page_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    parts = [part for part in parsed.path.split("/") if part]
    pay_id = ""
    if parts and UUID_RE.match(parts[-1]):
        pay_id = parts[-1]
    elif len(parts) >= 2 and UUID_RE.match(parts[1]):
        pay_id = parts[1]
    if not pay_id:
        report.fail(f"в адресе нет UUID заявки: {page_url}")
        return

    check_ssl(report, origin)
    print(f"Страница клиента {page_url}")
    page = fetch(page_url)
    note_speed(report, "HTML страницы", page)
    html = page["body"].decode("utf-8", errors="replace")
    if page["status"] != 200:
        report.fail(f"страница недоступна, HTTP {page['status']}")
        return
    if "index-DeMuMjTB.js" not in html:
        report.fail("страница открылась, но это не форма оплаты ПСБ")
        return
    report.ok("страница доступна и отдаёт форму оплаты")
    check_page_links(report, origin, html)
    check_media(report, origin)
    check_form_script(report, origin, html)
    check_form(report, origin, pay_id)


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Проверка платёжной страницы глазами клиента")
    parser.add_argument("target", nargs="?", help="ссылка на оплату или UUID заявки")
    parser.add_argument("--pay-host", default=DEFAULT_PAY)
    args = parser.parse_args(argv)

    report = Report()
    print("=" * 64)
    print("Проверка платёжной страницы для клиента")
    print("=" * 64)

    page_url = client_page_url(args.target or "", args.pay_host)
    if not args.target:
        report.info("проверяется та же форма, которую клиент видит на странице оплаты")
    check_payment_page(report, page_url)

    print("-" * 64)
    if report.failed:
        print("ИТОГ: ПРОВЕРКА НЕ ПРОЙДЕНА")
        for item in report.failed:
            print(f"  - {item}")
    else:
        print("ИТОГ: КЛИЕНТ ОТКРЫВАЕТ СТРАНИЦУ, СЕРТИФИКАТ, ФАЙЛЫ И ССЫЛКИ В ПОРЯДКЕ")
    if report.warned:
        print("замечания:")
        for item in report.warned:
            print(f"  - {item}")
    print("DONE")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(run())
