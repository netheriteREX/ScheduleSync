from datetime import timezone
from filter_engine import filter_events


def find_conflicts(events, keywords=None):
    """
    Sweep-line conflict detection across multiple users' events.

    Rules:
    - Two events from the same user are never a conflict.
    - Skip events where start >= end (malformed).
    - Deduplicates (a, b) and (b, a) pairs.

    Returns a list of conflict dicts sorted by overlap_start ascending.
    """
    if keywords:
        events = filter_events(events, keywords)

    # Defensive sort by start time
    sorted_events = sorted(
        [e for e in events if e["start"] < e["end"]],
        key=lambda e: e["start"],
    )

    seen_pairs = set()
    conflicts = []

    # open_events: events that have started but not yet ended relative to current position
    open_events = []

    for event in sorted_events:
        current_start = event["start"]

        # Evict events that have already ended before this event starts
        open_events = [e for e in open_events if e["end"] > current_start]

        # Compare the current event against all still-open events
        for open_event in open_events:
            # Only flag cross-user conflicts
            if open_event["user_name"] == event["user_name"]:
                continue

            pair_key = tuple(sorted([open_event["id"], event["id"]]))
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)

            overlap_start = max(open_event["start"], event["start"])
            overlap_end = min(open_event["end"], event["end"])

            if overlap_start >= overlap_end:
                continue

            # Determine severity
            a_start, a_end = open_event["start"], open_event["end"]
            b_start, b_end = event["start"], event["end"]
            if (a_start <= b_start and a_end >= b_end) or (b_start <= a_start and b_end >= a_end):
                severity = "full"
            else:
                severity = "partial"

            conflicts.append(
                {
                    "event_a": open_event,
                    "event_b": event,
                    "overlap_start": overlap_start,
                    "overlap_end": overlap_end,
                    "severity": severity,
                }
            )

        open_events.append(event)

    conflicts.sort(key=lambda c: c["overlap_start"])
    return conflicts
