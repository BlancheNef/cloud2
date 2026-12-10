"""Short, chronological app stays derived solely from the v2 request prefix."""


def summarize_prefix(observation):
    current = observation["current"]
    prev_id = current["visit_id"]
    suffix = []
    for v in reversed(observation["trajectory"]):
        if v["visit_id"] + 1 != prev_id:
            break
        suffix.append(v)
        prev_id = v["visit_id"]
    runs = []
    for v in [*reversed(suffix), current]:
        if not runs or runs[-1]["bundle"] != v["bundle"]:
            runs.append(dict(bundle=v["bundle"], completed_pages=0, observed_ms=0))
        if v is not current:
            runs[-1]["completed_pages"] += 1
            runs[-1]["observed_ms"] += v["observed_duration_ms"]
    since = 0
    ages = {}
    for run in reversed(runs):
        b = run["bundle"]
        if b != current["bundle"] and b not in ages:
            ages[b] = round(since/1000, 1)
        since += run["observed_ms"]
    return {"app_stays": runs, "observed_seconds_since_last_exit": ages}
