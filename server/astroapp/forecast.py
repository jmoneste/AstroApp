"""Hourly values from the public Clear Outside forecast page."""
import html
import re

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query

from .security import require_session

router = APIRouter(prefix="/api/forecast", dependencies=[Depends(require_session)])
METRICS = ("Total Clouds", "Low Clouds", "Medium Clouds", "High Clouds", "Precipitation Probability",
           "Wind Speed/Direction", "Chance of Frost", "Temperature", "Dew Point", "Fog", "Relative Humidity")


def plain(markup):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


def hourly_forecast(page):
    sections = re.split(r'<div class="fc_day_date"[^>]*>(.*?)</div>', page, flags=re.S)
    days = []
    for title, content in zip(sections[1::2], sections[2::2]):
        ratings = re.search(r'fc_hour_ratings"[^>]*>\s*<ul>(.*?)</ul>', content, flags=re.S)
        if not ratings:
            continue
        hours = [match[1] for cell in re.findall(r"<li[^>]*>(.*?)</li>", ratings[1], re.S)
                 if (match := re.match(r"(\d{2})\b", plain(cell)))]
        rows = {}
        pattern = r'<span class="fc_detail_label"><span>([^<]+)</span></span>\s*<div class="fc_hours">\s*<ul>(.*?)</ul>'
        for label, cells in re.findall(pattern, content, re.S):
            label = plain(label)
            if not any(label == metric or label.startswith(metric+" (") for metric in METRICS):
                continue
            values = []
            for attrs, value in re.findall(r"<li([^>]*)>(.*?)</li>", cells, re.S):
                tooltip = re.search(r'title="([^"]*)"', attrs) if label.startswith("Wind") else None
                values.append(plain(tooltip[1] if tooltip else value) or "—")
            if len(values) == len(hours):
                rows[label] = values
        if hours and rows:
            days.append({"day": plain(title), "hours": hours, "rows": rows})
    return days


@router.get("/hourly")
async def forecast(latitude: float = Query(ge=-90, le=90), longitude: float = Query(ge=-180, le=180)):
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            response = await client.get(f"https://clearoutside.com/forecast/{latitude:.2f}/{longitude:.2f}")
            response.raise_for_status()
            days = hourly_forecast(response.text)
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Clear Outside is unavailable. Check the server’s internet connection.") from exc
    if not days:
        raise HTTPException(502, "Clear Outside did not provide an hourly forecast for this location")
    return days
