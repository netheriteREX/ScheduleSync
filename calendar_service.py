import logging
from datetime import datetime, timezone, timedelta

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from auth import dict_to_credentials

logger = logging.getLogger(__name__)


def _parse_dt(dt_str):
    """Parse an ISO 8601 dateTime string into an aware UTC datetime."""
    dt_str = dt_str.replace("Z", "+00:00")
    dt = datetime.fromisoformat(dt_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def fetch_events(credentials_dict, days=7, time_min=None):
    """
    Fetch events from the user's primary Google Calendar for the next `days` days.
    Returns a list of normalized event dicts (without user_name — caller fills that in).
    Skips all-day (date-only) events and malformed events.
    Raises google.auth.exceptions.RefreshError if token refresh fails (caller handles).
    If time_min is provided, use it as the range start instead of now.
    """
    credentials = dict_to_credentials(credentials_dict)
    service = build("calendar", "v3", credentials=credentials, cache_discovery=False)

    now = time_min if time_min is not None else datetime.now(timezone.utc)
    time_max = now + timedelta(days=days)

    try:
        result = (
            service.events()
            .list(
                calendarId="primary",
                timeMin=now.isoformat(),
                timeMax=time_max.isoformat(),
                singleEvents=True,
                orderBy="startTime",
                maxResults=250,
            )
            .execute()
        )
    except HttpError as exc:
        logger.error("Google Calendar API error: %s", exc)
        return []

    events = []
    for item in result.get("items", []):
        start_info = item.get("start", {})
        end_info = item.get("end", {})

        # Skip all-day (date-only) events
        if "dateTime" not in start_info:
            continue

        try:
            start = _parse_dt(start_info["dateTime"])
        except (KeyError, ValueError) as exc:
            logger.warning("Could not parse start for event %s: %s", item.get("id"), exc)
            continue

        if "dateTime" in end_info:
            try:
                end = _parse_dt(end_info["dateTime"])
            except (KeyError, ValueError):
                end = start + timedelta(hours=1)
        else:
            # All-day guard: skip
            continue

        # Skip malformed events
        if start >= end:
            continue

        events.append(
            {
                "id": item.get("id", ""),
                "title": item.get("summary", "Untitled"),
                "start": start,
                "end": end,
                "user_name": "",  # filled by fetch_all_events
            }
        )

    return events


def fetch_all_events(users_dict, days=7, time_min=None):
    """
    Fetch and merge events for all users.
    Returns (merged_events, failed_users) where failed_users is a list of names
    whose token refresh or fetch failed.
    If time_min is provided, fetch events starting from that datetime.
    """
    from google.auth.exceptions import RefreshError

    all_events = []
    failed_users = []

    for name, cred_dict in users_dict.items():
        try:
            events = fetch_events(cred_dict, days=days, time_min=time_min)
            for event in events:
                event["user_name"] = name
            all_events.extend(events)
        except RefreshError:
            logger.warning("Token refresh failed for user: %s", name)
            failed_users.append(name)
        except Exception as exc:
            logger.error("Unexpected error fetching events for %s: %s", name, exc)
            failed_users.append(name)

    all_events.sort(key=lambda e: e["start"])
    return all_events, failed_users
