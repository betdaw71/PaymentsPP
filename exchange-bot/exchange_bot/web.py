from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from exchange_bot.models import OutMessage
from exchange_bot.providers.base import InvalidSignature, ProviderError

log = logging.getLogger(__name__)

Notify = Callable[[list[OutMessage]], Awaitable[None]]


def create_web_app(exchange, notify: Notify):
    from aiohttp import web

    async def health(_request):
        return web.json_response({"ok": True})

    async def webhook(request):
        provider = request.match_info["provider"]
        body = await request.read()
        try:
            messages = await exchange.apply_webhook(provider, body, request.headers)
        except InvalidSignature:
            return web.json_response({"ok": False, "error": "invalid signature"}, status=401)
        except ProviderError as exc:
            log.info("webhook rejected provider=%s error=%s", provider, exc)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception:
            log.exception("webhook failed provider=%s", provider)
            return web.json_response({"ok": False}, status=500)
        if messages:
            try:
                await notify(messages)
            except Exception:
                log.exception("failed to deliver webhook notifications provider=%s", provider)
        return web.json_response({"ok": True, "messages": len(messages)})

    async def payout_webhook(request):
        body = await request.read()
        try:
            messages = await exchange.apply_payout_webhook(body, request.headers)
        except InvalidSignature:
            return web.json_response({"ok": False, "error": "invalid signature"}, status=401)
        except ProviderError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception:
            log.exception("payout webhook failed")
            return web.json_response({"ok": False}, status=500)
        if messages:
            try:
                await notify(messages)
            except Exception:
                log.exception("failed to deliver payout notifications")
        return web.json_response({"ok": True, "messages": len(messages)})

    app = web.Application()
    app.router.add_get("/health", health)
    app.router.add_post("/webhooks/providers/{provider}", webhook)
    app.router.add_post("/webhooks/payouts", payout_webhook)
    return app


async def start_web(exchange, settings, notify: Notify):
    from aiohttp import web

    app = create_web_app(exchange, notify)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, settings.webhook_host, settings.webhook_port)
    await site.start()
    log.info("provider webhooks on %s:%s", settings.webhook_host, settings.webhook_port)
    return runner
