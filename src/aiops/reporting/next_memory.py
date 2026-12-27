from collections import defaultdict


def point(event):
    sample = event.metadata["next_memory"]
    return {
        "at": event.timestamp.isoformat(),
        "uptimeSeconds": sample["uptimeSeconds"],
        "rss": sample["rss"],
        "heapUsed": sample["heapUsed"],
        "heapUsedAfterMajorGc": sample["heapUsedAfterMajorGc"],
        "external": sample["external"],
        "arrayBuffers": sample["arrayBuffers"],
        "traffic": sample["traffic"],
        "event_id": event.event_id,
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
        "lifetime_peak_rss": max(sample["peakRss"] for sample in samples),
        "major_gc_count": sum(sample["majorGcCount"] for sample in samples),
        "post_gc_samples": len(gc_events),
        "traffic": {
            group: {
                "requests": sum(sample["traffic"][group]["requests"] for sample in samples),
                "peakActive": max(sample["traffic"][group]["peakActive"] for sample in samples),
            }
            for group in ("image", "static", "other")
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
