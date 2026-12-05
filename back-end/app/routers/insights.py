"""GET /api/v1/insights: site-wide totals read from the GA4 Data API.

Signs in as a Google Cloud service account, so the key never reaches the browser. Needs:
  GA_PROPERTY_ID        numeric GA4 property id (Admin > Property details), not the G- id
  GOOGLE_CLIENT_EMAIL   the service account's email
  GOOGLE_PRIVATE_KEY    the service account's private_key, as in the JSON key file
  INSIGHTS_SINCE        optional GA4 start date, default "365daysAgo"

The response shape is front-end/src/features/insights/types.ts (`Insights`). It is cached at
Vercel's edge for a minute, so GA4 is asked at most ~60 times an hour per region.
"""

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.config import settings

log = logging.getLogger(__name__)
router = APIRouter()

SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://analyticsdata.googleapis.com/v1beta"

Row = dict[str, Any]
Report = dict[str, Any]


def _json(body: Any, status: int = 200, cache: bool = True) -> JSONResponse:
    # One minute at the edge: fresh enough for the live layer, and still at most
    # ~60 GA4 calls an hour per region however many people visit.
    cache_control = "public, max-age=30, s-maxage=60, stale-while-revalidate=600" if cache else "no-store"
    return JSONResponse(body, status_code=status, headers={"cache-control": cache_control})


def access_token(email: str, key: str) -> str:
    from google.auth.transport.requests import Request
    from google.oauth2 import service_account

    creds = service_account.Credentials.from_service_account_info(
        {"client_email": email, "private_key": key, "token_uri": TOKEN_URL}, scopes=[SCOPE]
    )
    creds.refresh(Request())
    return creds.token


def dim(r: Row, i: int = 0) -> str:
    values = r.get("dimensionValues") or []
    return values[i].get("value", "") if i < len(values) else ""


def num(r: Row, i: int = 0) -> float:
    values = r.get("metricValues") or []
    try:
        n = float(values[i].get("value", 0)) if i < len(values) else 0.0
    except ValueError:
        return 0
    return int(n) if n.is_integer() else n


def country_rows(rows: list[Row] | None) -> list[dict]:
    out = [{"code": dim(r, 0), "name": dim(r, 1), "users": num(r)} for r in rows or []]
    return [c for c in out if re.fullmatch(r"[A-Z]{2}", c["code"])]


def section_rows(rows: list[Row]) -> list[dict]:
    return [
        {"id": dim(r)[len("section_"):], "views": num(r, 0), "users": num(r, 1)}
        for r in rows
        if dim(r).startswith("section_")
    ]


def click_rows(rows: list[Row]) -> list[dict]:
    return [{"id": dim(r)[len("click_"):], "count": num(r, 0)} for r in rows if dim(r).startswith("click_")]


def events_starting_with(prefix: str) -> dict:
    return {"filter": {"fieldName": "eventName", "stringFilter": {"matchType": "BEGINS_WITH", "value": prefix}}}


async def fetch_reports(property_id: str, token: str, since: str) -> tuple[list[Report], list[Report] | None]:
    """The five historical reports, and the three realtime ones (None if realtime failed)."""
    headers = {"authorization": f"Bearer {token}"}
    date_ranges = [{"startDate": since, "endDate": "today"}]
    section_or_click = {"orGroup": {"expressions": [events_starting_with("section_"), events_starting_with("click_")]}}

    async with httpx.AsyncClient(timeout=20) as client:

        async def call(path: str, body: dict) -> dict:
            res = await client.post(f"{API}/properties/{property_id}:{path}", json=body, headers=headers)
            if res.status_code != 200:
                raise RuntimeError(f"{path} {res.status_code}: {res.text[:300]}")
            return res.json()

        # Realtime = the last 30 minutes, seconds behind. Reported separately from the
        # totals (never added to them: once GA4 catches up the same visit is in both).
        async def realtime() -> list[Report] | None:
            try:
                return list(
                    await asyncio.gather(
                        call("runRealtimeReport", {"metrics": [{"name": "activeUsers"}]}),
                        call(
                            "runRealtimeReport",
                            {
                                "dimensions": [{"name": "countryId"}, {"name": "country"}],
                                "metrics": [{"name": "activeUsers"}],
                                "limit": 250,
                            },
                        ),
                        call(
                            "runRealtimeReport",
                            {
                                "dimensions": [{"name": "eventName"}],
                                "metrics": [{"name": "eventCount"}, {"name": "activeUsers"}],
                                "dimensionFilter": section_or_click,
                                "limit": 100,
                            },
                        ),
                    )
                )
            except Exception as err:  # realtime is a bonus layer; never fail the totals for it
                log.error("insights realtime: %s", err)
                return None

        batch_body = {
            "requests": [
                {
                    "dateRanges": date_ranges,
                    "metrics": [{"name": "totalUsers"}, {"name": "newUsers"}, {"name": "sessions"}, {"name": "screenPageViews"}],
                },
                {"dateRanges": date_ranges, "dimensions": [{"name": "newVsReturning"}], "metrics": [{"name": "activeUsers"}]},
                {
                    "dateRanges": date_ranges,
                    "dimensions": [{"name": "countryId"}, {"name": "country"}],
                    "metrics": [{"name": "totalUsers"}],
                    "limit": 250,
                },
                {
                    "dateRanges": date_ranges,
                    "dimensions": [{"name": "city"}, {"name": "country"}],
                    "metrics": [{"name": "totalUsers"}],
                    "dimensionFilter": {"notExpression": {"filter": {"fieldName": "city", "stringFilter": {"value": "(not set)"}}}},
                    "orderBys": [{"metric": {"metricName": "totalUsers"}, "desc": True}],
                    "limit": 8,
                },
                {
                    "dateRanges": date_ranges,
                    "dimensions": [{"name": "eventName"}],
                    "metrics": [{"name": "eventCount"}, {"name": "totalUsers"}],
                    "dimensionFilter": section_or_click,
                    "limit": 100,
                },
            ]
        }
        batch, live = await asyncio.gather(call("batchRunReports", batch_body), realtime())
    return batch.get("reports", []), live


def build_insights(reports: list[Report], live: list[Report] | None, since: str) -> dict:
    totals_r, returning_r, countries_r, places_r, events_r = (reports + [{}] * 5)[:5]
    t = (totals_r.get("rows") or [None])[0]
    events = events_r.get("rows") or []

    live_body = None
    if live:
        users_r, live_countries_r, live_events_r = live
        live_events = live_events_r.get("rows") or []
        users_rows = users_r.get("rows") or []
        live_body = {
            "users": num(users_rows[0]) if users_rows else 0,
            "countries": country_rows(live_countries_r.get("rows")),
            "sections": section_rows(live_events),
            "clicks": click_rows(live_events),
        }

    return {
        "updatedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "since": since,
        "totals": {
            "users": num(t, 0) if t else 0,
            "newUsers": num(t, 1) if t else 0,
            "returningUsers": sum(num(r) for r in returning_r.get("rows") or [] if dim(r) == "returning"),
            "sessions": num(t, 2) if t else 0,
            "views": num(t, 3) if t else 0,
        },
        "live": live_body,
        "countries": country_rows(countries_r.get("rows")),
        "places": [{"city": dim(r, 0), "country": dim(r, 1), "users": num(r)} for r in places_r.get("rows") or []],
        "sections": section_rows(events),
        "clicks": click_rows(events),
    }


@router.get("/insights")
async def insights():
    property_id = settings.ga_property_id
    email = settings.google_client_email
    key = settings.google_private_key.replace("\\n", "\n")
    since = settings.insights_since or "365daysAgo"
    if not property_id or not email or not key:
        return _json({"error": "Insights are not configured yet."}, 503, cache=False)

    try:
        token = await asyncio.to_thread(access_token, email, key)
        reports, live = await fetch_reports(property_id, token, since)
        return _json(build_insights(reports, live, since))
    except Exception as err:
        log.error("insights: %s", err)
        return _json({"error": "Could not read analytics right now."}, 502, cache=False)
