from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)


async def fetch_remote_settings() -> dict | None:
    url = os.getenv("EXCHANGE_SETTINGS_URL", "").strip()
    key = os.getenv("EXCHANGE_SETTINGS_KEY", "").strip()
    if not url or not key:
        return None
    try:
        import aiohttp
    except ImportError:
        log.error("aiohttp is required to load exchange settings from the support desk")
        return None
    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers={"X-Exchange-Bot-Key": key}) as response:
                if response.status != 200:
                    log.warning("exchange settings request failed status=%s", response.status)
                    return None
                payload = await response.json(content_type=None)
    except Exception:
        log.exception("exchange settings request failed")
        return None
    if not isinstance(payload, dict):
        return None
    return payload
