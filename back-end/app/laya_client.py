"""Client for the guard service (guard-service/app.py): asks Laya how likely a message is to
be on-topic for the portfolio chat. Any failure returns None ("unsure"), so the LLM judge
decides instead; Laya being down never blocks or breaks the chat."""

import logging

import httpx

from app.config import Settings

log = logging.getLogger(__name__)


async def relevance(message: str, s: Settings) -> float | None:
    if not s.laya_url:
        return None
    headers = {"Authorization": f"Bearer {s.laya_api_key}"} if s.laya_api_key else {}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(s.laya_timeout, connect=1.0)) as client:
            res = await client.post(f"{s.laya_url.rstrip('/')}/v1/relevance", json={"message": message[:2000]}, headers=headers)
        if res.status_code != 200:
            log.warning("laya: %s %s", res.status_code, res.text[:200])
            return None
        p = float(res.json()["relevant_probability"])
        return p if 0.0 <= p <= 1.0 else None
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as err:
        log.warning("laya: unavailable (%s: %s)", err.__class__.__name__, err)
        return None
