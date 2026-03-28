import os
import re
import hashlib
import secrets
import base64
import logging
import string
from datetime import datetime, timezone, timedelta

from dotenv import load_dotenv

load_dotenv()

from flask import (
    Flask,
    render_template,
    redirect,
    url_for,
    request,
    session,
    flash,
    jsonify,
)
from flask_session import Session

from auth import get_oauth_flow, credentials_to_dict, dict_to_credentials
from calendar_service import fetch_all_events
from conflict_engine import find_conflicts
from filter_engine import tag_events, is_ignored

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)


# ---------------------------------------------------------------------------
# Custom Jinja2 filters
# ---------------------------------------------------------------------------

def _pluralize(count, singular="", plural="s"):
    return singular if int(count) == 1 else plural


def _fmt_dt(dt, fmt="%a %b %d, %I:%M %p"):
    """Format a datetime, stripping leading zeros from day/hour portably."""
    s = dt.strftime(fmt)
    # Remove zero-padding: " 01" -> " 1", " 02:00 PM" -> " 2:00 PM"
    s = re.sub(r"\b0(\d)", r"\1", s)
    return s


def _fmt_time(dt):
    s = dt.strftime("%I:%M %p")
    s = re.sub(r"\b0(\d)", r"\1", s)
    return s


app.secret_key = os.environ["FLASK_SECRET_KEY"]
app.jinja_env.filters["pluralize"] = _pluralize
app.jinja_env.filters["fmt_dt"] = _fmt_dt
app.jinja_env.filters["fmt_time"] = _fmt_time

app.config["SESSION_TYPE"] = "filesystem"
app.config["SESSION_FILE_DIR"] = "./flask_session"
app.config["SESSION_PERMANENT"] = False
Session(app)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _conflict_to_json(conflict):
    """Serialize a conflict dict — converting datetimes to ISO strings."""

    def event_to_json(e):
        return {
            "id": e["id"],
            "title": e["title"],
            "start": e["start"].isoformat(),
            "end": e["end"].isoformat(),
            "user_name": e["user_name"],
        }

    return {
        "event_a": event_to_json(conflict["event_a"]),
        "event_b": event_to_json(conflict["event_b"]),
        "overlap_start": conflict["overlap_start"].isoformat(),
        "overlap_end": conflict["overlap_end"].isoformat(),
        "severity": conflict["severity"],
    }


def _get_users():
    return session.get("users", {})


_STOPWORDS = {"the", "and", "for", "with", "from", "this", "that", "have", "will"}


def _extract_keyword(title):
    """Extract a short representative keyword from an event title."""
    for word in title.lower().split():
        clean = word.strip(string.punctuation)
        if len(clean) > 3 and clean not in _STOPWORDS:
            return clean
    return title.lower()[:20].strip(string.punctuation + " ")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    people = list(_get_users().keys())
    failed = session.get("failed_users", [])
    return render_template("index.html", people=people, failed_users=failed)


@app.route("/auth/login")
def auth_login():
    name = request.args.get("name", "").strip()
    if not name:
        flash("Please enter a name before adding a calendar.", "error")
        return redirect(url_for("index"))

    session["pending_name"] = name

    # Generate PKCE code verifier and challenge
    code_verifier = secrets.token_urlsafe(96)
    code_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode()).digest()
    ).rstrip(b"=").decode()
    session["code_verifier"] = code_verifier

    flow = get_oauth_flow()
    authorization_url, state = flow.authorization_url(
        access_type="offline",
        prompt="consent",
        code_challenge=code_challenge,
        code_challenge_method="S256",
    )
    session["oauth_state"] = state
    return redirect(authorization_url)


@app.route("/auth/callback")
def auth_callback():
    pending_name = session.get("pending_name")
    if not pending_name:
        flash("Authorization session expired. Please try again.", "error")
        return redirect(url_for("index"))

    if "error" in request.args:
        flash("Authorization failed or was denied.", "error")
        session.pop("pending_name", None)
        return redirect(url_for("index"))

    try:
        flow = get_oauth_flow(state=session.get("oauth_state"))
        flow.fetch_token(
            authorization_response=request.url,
            code_verifier=session.get("code_verifier"),
        )
        credentials = flow.credentials

        if "users" not in session:
            session["users"] = {}

        users = session["users"]
        users[pending_name] = credentials_to_dict(credentials)
        session["users"] = users  # re-assign to mark session dirty
        session.pop("pending_name", None)
        session.pop("oauth_state", None)
        session.pop("code_verifier", None)
        flash(f"Successfully added {pending_name}'s calendar.", "success")
    except Exception as exc:
        logger.error("OAuth callback error: %s", exc)
        flash("Authorization failed or was denied.", "error")
        session.pop("pending_name", None)

    return redirect(url_for("index"))


@app.route("/auth/remove/<name>", methods=["POST"])
def auth_remove(name):
    users = session.get("users", {})
    users.pop(name, None)
    session["users"] = users
    return jsonify({"ok": True})


@app.route("/dashboard")
def dashboard():
    users = _get_users()
    if not users:
        flash("Add at least one person first.", "error")
        return redirect(url_for("index"))

    events, failed_users = fetch_all_events(users)
    session["failed_users"] = failed_users

    conflicts = find_conflicts(events, keywords=session.get("keywords", []))
    now = datetime.now(timezone.utc)

    return render_template(
        "dashboard.html",
        conflicts=conflicts,
        people=list(users.keys()),
        failed_users=failed_users,
        fetched_at=now,
    )


@app.route("/api/conflicts")
def api_conflicts():
    users = _get_users()
    keywords = session.get("keywords", [])
    if not users:
        return jsonify({
            "conflicts": [], "people": [],
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "keywords": keywords, "ignored_count": 0,
        })

    events, failed_users = fetch_all_events(users)
    session["failed_users"] = failed_users
    events = tag_events(events, keywords)
    ignored_count = sum(1 for e in events if e.get("ignored", False))
    conflicts = find_conflicts(events, keywords=keywords)
    now = datetime.now(timezone.utc)

    return jsonify(
        {
            "conflicts": [_conflict_to_json(c) for c in conflicts],
            "people": list(users.keys()),
            "fetched_at": now.isoformat(),
            "failed_users": failed_users,
            "keywords": keywords,
            "ignored_count": ignored_count,
        }
    )


@app.route("/api/refresh")
def api_refresh():
    # Reserved for cache invalidation; currently re-fetches live on every call.
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Calendar view helpers
# ---------------------------------------------------------------------------

_CALENDAR_COLORS = ["blue", "rose", "emerald", "amber", "violet", "cyan", "orange"]
_GRID_START_MIN = 7 * 60    # 420  (7:00 AM)
_GRID_END_MIN   = 21 * 60   # 1260 (9:00 PM)


def _build_time_labels():
    """Generate time-label dicts for the 30-min grid slots from 7 AM to 9 PM."""
    labels = []
    for slot in range(29):  # slots 0–28 → 7:00 AM to 9:00 PM
        total_min = _GRID_START_MIN + slot * 30
        h = total_min // 60
        m = total_min % 60
        if m == 0:
            if h == 12:
                label = "12 PM"
            elif h > 12:
                label = f"{h - 12} PM"
            else:
                label = f"{h} AM"
        else:
            label = f":{m:02d}"
        labels.append({"top_px": slot * 30, "label": label, "is_hour": m == 0})
    return labels


def _assign_columns(day_events):
    """
    For events in one day column, assign left_pct / width_pct so overlapping
    events share the column width side-by-side (capped at 2 simultaneous slots).
    """
    events = sorted(day_events, key=lambda e: e["local_start"])
    slot_end = [None, None]

    for ev in events:
        assigned = None
        for s in range(2):
            if slot_end[s] is None or slot_end[s] <= ev["local_start"]:
                slot_end[s] = ev["local_end"]
                ev["_slot"] = s
                assigned = s
                break
        if assigned is None:
            ev["_slot"] = 0
            slot_end[0] = max(slot_end[0], ev["local_end"])

    for ev in events:
        has_neighbor = any(
            other is not ev
            and ev["local_start"] < other["local_end"]
            and ev["local_end"] > other["local_start"]
            for other in events
        )
        if has_neighbor:
            ev["left_pct"] = ev["_slot"] * 50
            ev["width_pct"] = 50
        else:
            ev["left_pct"] = 0
            ev["width_pct"] = 100

    return events


@app.route("/calendar")
def calendar_view():
    users = _get_users()
    offset = request.args.get("offset", 0, type=int)

    local_tz = datetime.now().astimezone().tzinfo
    today = datetime.now(local_tz).date()

    week_start = today + timedelta(days=offset * 7)
    week_days = [week_start + timedelta(days=i) for i in range(7)]

    week_days_display = []
    for d in week_days:
        label_day = d.strftime("%a")
        label_date = re.sub(r"\b0(\d)", r"\1", d.strftime("%b %d"))
        week_days_display.append({
            "date": d,
            "label_day": label_day,
            "label_date": label_date,
            "is_today": d == today,
        })

    time_labels = _build_time_labels()

    if not users:
        return render_template(
            "calendar.html",
            people=[],
            week_days_display=week_days_display,
            events_by_day={},
            people_colors={},
            conflict_ids=set(),
            failed_users=[],
            offset=offset,
            time_labels=time_labels,
        )

    # Fetch events for the displayed week
    week_start_dt = datetime(
        week_start.year, week_start.month, week_start.day, 0, 0, 0, tzinfo=local_tz
    ).astimezone(timezone.utc)

    keywords = session.get("keywords", [])
    events, failed_users = fetch_all_events(users, days=7, time_min=week_start_dt)
    session["failed_users"] = failed_users
    events = tag_events(events, keywords)
    conflicts = find_conflicts(events, keywords=keywords)

    # Build conflict_ids and per-event tooltip info
    conflict_ids = set()
    conflict_map = {}
    for c in conflicts:
        ea, eb = c["event_a"], c["event_b"]
        conflict_ids.add(ea["id"])
        conflict_ids.add(eb["id"])
        conflict_map.setdefault(ea["id"], []).append(
            {"person": eb["user_name"], "title": eb["title"]}
        )
        conflict_map.setdefault(eb["id"], []).append(
            {"person": ea["user_name"], "title": ea["title"]}
        )

    people_list = list(users.keys())
    people_colors = {
        name: _CALENDAR_COLORS[i % len(_CALENDAR_COLORS)]
        for i, name in enumerate(people_list)
    }

    # Group events by local date with pre-computed positioning
    events_by_day_raw = {}
    grid_total = _GRID_END_MIN - _GRID_START_MIN  # 840

    for event in events:
        local_start = event["start"].astimezone(local_tz)
        local_end = event["end"].astimezone(local_tz)
        start_min = local_start.hour * 60 + local_start.minute
        end_min = local_end.hour * 60 + local_end.minute

        # Skip events fully outside the visible grid
        if end_min <= _GRID_START_MIN or start_min >= _GRID_END_MIN:
            continue

        clamped_start = max(start_min, _GRID_START_MIN)
        clamped_end = min(end_min, _GRID_END_MIN)
        top_px = clamped_start - _GRID_START_MIN
        height_px = max(clamped_end - clamped_start, 20)

        tooltip = ""
        if event["id"] in conflict_map:
            parts = [
                f"{x['person']}'s \"{x['title']}\""
                for x in conflict_map[event["id"]]
            ]
            tooltip = "Conflicts with " + ", ".join(parts)

        ev_dict = {
            "id": event["id"],
            "title": event["title"],
            "user_name": event["user_name"],
            "local_start": local_start,
            "local_end": local_end,
            "top_px": top_px,
            "height_px": height_px,
            "clipped_top": start_min < _GRID_START_MIN,
            "clipped_bottom": end_min > _GRID_END_MIN,
            "tooltip": tooltip,
            "color": people_colors.get(event["user_name"], "blue"),
            "is_conflict": event["id"] in conflict_ids,
            "ignored": event.get("ignored", False),
        }

        day = local_start.date()
        events_by_day_raw.setdefault(day, []).append(ev_dict)

    events_by_day = {
        day: _assign_columns(evs) for day, evs in events_by_day_raw.items()
    }

    return render_template(
        "calendar.html",
        people=people_list,
        week_days_display=week_days_display,
        events_by_day=events_by_day,
        people_colors=people_colors,
        conflict_ids=conflict_ids,
        failed_users=failed_users,
        offset=offset,
        time_labels=time_labels,
    )


# ---------------------------------------------------------------------------
# Settings routes
# ---------------------------------------------------------------------------
# NOTE: keywords are stored in the Flask session (filesystem-backed via Flask-Session).
# They persist across page reloads for the same browser session but reset on server
# restart or session expiry. A SQLite database (e.g. via Flask-SQLAlchemy) would be
# the next step for durable persistence.

@app.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        kw = request.form.get("keyword", "").strip().lower()
        if kw:
            keywords = session.get("keywords", [])
            if kw not in keywords:
                keywords.append(kw)
                session["keywords"] = keywords
        return redirect(url_for("settings"))
    return render_template(
        "settings.html",
        keywords=session.get("keywords", []),
        people=list(_get_users().keys()),
    )


@app.route("/settings/remove", methods=["POST"])
def settings_remove():
    kw = request.form.get("keyword", "").strip().lower()
    keywords = session.get("keywords", [])
    if kw in keywords:
        keywords.remove(kw)
        session["keywords"] = keywords
    return redirect(url_for("settings"))


@app.route("/api/event/ignore", methods=["POST"])
def api_event_ignore():
    data = request.get_json(silent=True) or {}
    title = data.get("title", "")
    keyword = _extract_keyword(title)
    keywords = session.get("keywords", [])
    if keyword and keyword not in keywords:
        keywords.append(keyword)
        session["keywords"] = keywords
    return jsonify({"ok": True, "keyword_added": keyword})


@app.route("/api/event/unignore", methods=["POST"])
def api_event_unignore():
    data = request.get_json(silent=True) or {}
    title = data.get("title", "")
    keywords = session.get("keywords", [])
    removed = [kw for kw in keywords if kw.lower() in title.lower()]
    session["keywords"] = [kw for kw in keywords if kw not in removed]
    return jsonify({"ok": True, "keywords_removed": removed})


if __name__ == "__main__":
    app.run(debug=True)
