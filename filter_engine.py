def is_ignored(event, keywords):
    title = event.get("title", "").lower()
    return any(kw.lower() in title for kw in keywords)


def filter_events(events, keywords):
    return [e for e in events if not is_ignored(e, keywords)]


def tag_events(events, keywords):
    for e in events:
        e["ignored"] = is_ignored(e, keywords)
    return events
