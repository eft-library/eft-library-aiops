from collections import defaultdict

TRAFFIC_GROUPS = ("image", "static", "other")


def point(event):
    sample = event.metadata["next_memory"]
    return {
        "at": event.timestamp.isoformat(),
        "uptimeSeconds": sample["uptimeSeconds"],
        "rss": sample["rss"],
        "eventLoopP99Ms": sample.get("eventLoopP99Ms"),
        "heapTotal": sample["heapTotal"],
        "native": sample.get("native"),
        "heapUsed": sample["heapUsed"],
        "heapUsedAfterMajorGc": sample["heapUsedAfterMajorGc"],
        "external": sample["external"],
        "arrayBuffers": sample["arrayBuffers"],
        "traffic": sample["traffic"],
        "event_id": event.event_id,
    }


def comparison_point(event):
    sample = event.metadata["next_memory"]
    native = sample.get("native") or {}
    glibc = native.get("glibc") or {}
    smaps = native.get("smaps") or {}
    return {
        "at": event.timestamp.isoformat(),
        "event_id": event.event_id,
        "allocator": native.get("allocator"),
        "rss": sample["rss"],
        "eventLoopP99Ms": sample.get("eventLoopP99Ms"),
        "heapTotal": sample["heapTotal"],
        "arrayBuffers": sample["arrayBuffers"],
        "freeBytes": glibc.get("freeBytes"),
        "mmapBytes": glibc.get("mmapBytes"),
        "rssBytes": smaps.get("rssBytes"),
        "anonymousBytes": smaps.get("anonymousBytes"),
        "privateDirtyBytes": smaps.get("privateDirtyBytes"),
        "swapBytes": smaps.get("swapBytes"),
    }


def compare_buffer_drop(events):
    # Keep the highest idle sample so far to find the largest drop in one pass.
    highest = None
    best_drop = 0
    pair = None
    for event in events:
        sample = event.metadata["next_memory"]
        if any(sample["traffic"][group]["active"] for group in TRAFFIC_GROUPS):
            continue
        buffers = sample["arrayBuffers"]
        if highest is None or buffers > highest:
            highest = buffers
            peak = event
        elif event.timestamp > peak.timestamp and highest - buffers > best_drop:
            best_drop = highest - buffers
            pair = (peak, event)

    if pair is None:
        return {"status": "unavailable"}
    before, after = map(comparison_point, pair)
    delta = {
        key: after[key] - value if value is not None and after[key] is not None else None
        for key, value in before.items()
        if key not in ("at", "event_id", "allocator")
    }
    retention = None
    if (
        "jemalloc" not in (before["allocator"], after["allocator"])
        and delta["freeBytes"] is not None
        and delta["anonymousBytes"] is not None
    ):
        retention = delta["freeBytes"] > 0 and delta["anonymousBytes"] == 0
    return {
        "status": "compared",
        "before": before,
        "after": after,
        "delta": delta,
        "possible_glibc_retention": retention,
    }


def summarize_process(events):
    samples = [event.metadata["next_memory"] for event in events]
    gc_events = [event for event in events if event.metadata["next_memory"]["majorGcCount"]]
    peak = max(events, key=lambda event: event.metadata["next_memory"]["rss"])
    summary = {
        "pid": samples[0]["pid"],
        "samples": len(samples),
        "first": point(events[0]),
        "last": point(events[-1]),
        "max_sampled_rss": point(peak),
        "array_buffers_drop": compare_buffer_drop(events),
        "lifetime_peak_rss": max(sample["peakRss"] for sample in samples),
        "major_gc_count": sum(sample["majorGcCount"] for sample in samples),
        "post_gc_samples": len(gc_events),
        "traffic": {
            group: {
                "requests": sum(sample["traffic"][group]["requests"] for sample in samples),
                "peakActive": max(sample["traffic"][group]["peakActive"] for sample in samples),
            }
            for group in TRAFFIC_GROUPS
        },
    }
    if gc_events:
        summary["first_post_gc"] = point(gc_events[0])
        summary["last_post_gc"] = point(gc_events[-1])
    return summary


def summarize_memory(events, invalid):
    # Late batches can arrive out of order. A reused PID can have a new uptime.
    runs = defaultdict(list)
    for event in sorted(events, key=lambda event: event.timestamp):
        sample = event.metadata["next_memory"]
        processes = runs[sample["pid"]]
        previous = processes[-1][-1].metadata["next_memory"] if processes else None
        if previous is None or sample["uptimeSeconds"] < previous["uptimeSeconds"]:
            processes.append([])
        processes[-1].append(event)
    processes = [
        summarize_process(run) for by_pid in runs.values() for run in by_pid
    ]
    processes.sort(key=lambda process: process["max_sampled_rss"]["rss"], reverse=True)
    return {
        "unit": "bytes",
        "invalid_events": invalid,
        "processes": processes,
        "omitted_processes": 0,
    }


def trim_memory(memory):
    if not memory or not memory["processes"]:
        return False
    memory["processes"].pop()
    memory["omitted_processes"] += 1
    return True
