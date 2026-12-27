import hashlib
import copy
import json
import math
from pathlib import Path

from aiops.collectors.config import load_config
from aiops.collectors.store import BatchStore, collector_lock
from aiops.data_permissions import data_directory
from aiops.providers.base import AnalysisRequest, ErrorKind, ProviderError
from aiops.providers.validation import analyze_validated
from aiops.reporting.daily import daily_input
from aiops.reporting.next_memory import trim_memory
from aiops.reporting.periods import for_period
from aiops.reporting.selection import trim_daily_detail
from aiops.reporting.store import encoded, open_report_store


def fit_input(snapshot, limit):
    """Keep every primary daily report ID while trimming optional detail."""
    if len(encoded(snapshot).encode()) <= limit:
        return snapshot
    snapshot["limitations"].append(
        "Input size cap omitted representative detail; manifest.json retains complete batch/report lineage."
    )
    while len(encoded(snapshot).encode()) > limit:
        if snapshot.get("analysis_type") == "daily" and trim_daily_detail(snapshot):
            continue
        if snapshot.get("events"):
            snapshot["events"].pop()
        elif snapshot.get("error_groups"):
            snapshot["error_groups"].pop()
        elif snapshot.get("metrics"):
            snapshot["metrics"].pop()
        elif snapshot.get("api_performance", {}).get("routes"):
            performance = snapshot["api_performance"]
            performance["omitted_requests"] += performance["routes"].pop()["request_count"]
        elif trim_memory(snapshot.get("next_memory")):
            continue
        elif snapshot.get("operator_evaluations", {}).get("items"):
            evaluation = snapshot["operator_evaluations"]
            evaluation["items"].pop()
            evaluation["omitted_details"] += 1
        elif snapshot.get("weekly_context"):
            snapshot["weekly_context"].pop()
        else:
            children = snapshot.get("daily_reports", [])
            followups = [child["investigation"] for child in children if child.get("investigation")]
            detailed_followups = [value for value in followups if value.get("findings")]
            if detailed_followups:
                max(detailed_followups, key=lambda value: len(encoded(value)))["findings"].pop()
                continue
            long_followups = [value for value in followups if len(value["summary"]) > 160]
            if long_followups:
                value = max(long_followups, key=lambda value: len(value["summary"]))
                value["summary"] = value["summary"][:max(160, len(value["summary"]) // 2)]
                continue
            detailed = [child for child in children if child["findings"]]
            if detailed:
                max(detailed, key=lambda item: len(encoded(item)))["findings"].pop()
            else:
                sections = [section for child in children for section in child.get("specialist_analysis", {}).values()]
                detailed_section = next((section for section in sections if section.get("limitations")), None)
                if detailed_section:
                    detailed_section["limitations"].pop()
                    continue
                long_section = [section for section in sections if len(section["summary"]) > 120]
                if long_section:
                    section = max(long_section, key=lambda item: len(item["summary"]))
                    section["summary"] = section["summary"][:max(120, len(section["summary"]) // 2)]
                    continue
                long = [child for child in children if len(child["summary"]) > 160]
                if not long:
                    if children and snapshot.get("analysis_type") == "monthly":
                        return fit_monthly_daily_reports(snapshot, limit)
                    raise ValueError("report metadata exceeds configured input limit")
                child = max(long, key=lambda item: len(item["summary"]))
                child["summary"] = child["summary"][
                    : max(160, len(child["summary"]) // 2)
                ]
    return snapshot


def fit_monthly_daily_reports(snapshot, limit):
    """Keep a compact brief for each day, falling back to report references."""
    for child in snapshot["daily_reports"]:
        child["summary"] = child["summary"][:80]
    for fields in (
        (
            "report_id", "date", "severity", "coverage_complete",
            "additional_collected_data", "observed_totals", "summary",
        ),
        ("report_id", "date", "severity", "summary"),
        ("report_id", "date"),
    ):
        snapshot["daily_reports"] = [
            {key: child[key] for key in fields if key in child}
            for child in snapshot["daily_reports"]
        ]
        if len(encoded(snapshot).encode()) <= limit:
            return snapshot
    raise ValueError("report metadata exceeds configured input limit")


def has_input(snapshot):
    return bool(snapshot.get("source_batch_count") or snapshot.get("daily_reports") or any(
        service.get("current", {}).get("measurements", 0)
        for service in snapshot.get("scheduled_health_probes", {}).get("services", [])
    ))


def validate_references(result, snapshot):
    allowed = set()

    def visit(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"event_id", "metric_id", "report_id"} and isinstance(
                    item, str
                ):
                    allowed.add(item)
                elif key == "evidence_ids" and isinstance(item, list):
                    allowed.update(value for value in item if isinstance(value, str))
                else:
                    visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(snapshot)
    sections = [result.report.incident_analysis, result.report.performance_analysis]
    if snapshot.get("analysis_type") == "daily" and snapshot.get("analysis_sections"):
        if any(section is None for section in sections):
            raise ProviderError(ErrorKind.OUTPUT, "Daily analysis requires incident_analysis and performance_analysis.")
    findings = list(result.report.findings)
    for section in sections:
        if section is None:
            continue
        if section.status == "ISSUES_OBSERVED" and not section.findings:
            raise ProviderError(ErrorKind.OUTPUT, "ISSUES_OBSERVED requires at least one finding.")
        if section.status == "NO_ISSUES_OBSERVED":
            probes = snapshot.get("scheduled_health_probes")
            if section is result.report.performance_analysis and probes and (
                probes.get("status") != "observed" or any(
                    service["current"].get("samples", 0) < 2
                    or service["current"].get("missing_slots", 0)
                    or service["current"].get("failed_measurements", 0)
                    or service["current"].get("invalid_measurements", 0)
                    for service in probes.get("services", [])
                )
            ):
                raise ProviderError(ErrorKind.OUTPUT, "Performance NO_ISSUES_OBSERVED requires complete scheduled health samples.")
            if not snapshot.get("data_quality", {}).get("complete"):
                raise ProviderError(ErrorKind.OUTPUT, "NO_ISSUES_OBSERVED requires complete data quality.")
            if snapshot.get("analysis_type") == "daily" and section is result.report.performance_analysis and not (
                any(
                    value.get("samples", 0) >= 2 and any(
                        isinstance(value.get(key), (int, float)) and not isinstance(value.get(key), bool)
                        and math.isfinite(value[key]) for key in ("min", "max", "mean")
                    ) for value in snapshot.get("metrics", [])
                ) or any(
                    value.get("latency_samples", 0) >= 2 and any(
                        isinstance(value.get(key), (int, float)) and not isinstance(value.get(key), bool)
                        and math.isfinite(value[key])
                        for key in ("max_response_time_ms", "mean_response_time_ms")
                    ) for value in snapshot.get("http_summary", {}).values()
                ) or any(
                    route["request_count"] >= 2
                    for route in snapshot.get("api_performance", {}).get("routes", [])
                ) or any(
                    process["samples"] >= 2
                    for process in snapshot.get("next_memory", {}).get("processes", [])
                )
            ):
                raise ProviderError(ErrorKind.OUTPUT, "Performance NO_ISSUES_OBSERVED requires sufficient measured performance data.")
        if any(not finding.evidence_ids for finding in section.findings):
            raise ProviderError(ErrorKind.OUTPUT, "Every section finding requires evidence_ids.")
        findings.extend(section.findings)
    if any(evidence not in allowed for finding in findings for evidence in finding.evidence_ids):
        raise ProviderError(ErrorKind.OUTPUT, "All evidence_ids must be present in the supplied snapshot.")


def brief(row):
    from aiops.reporting.health_metrics import health_brief

    result = json.loads(row["result_json"])["report"]
    source = json.loads(row["input_json"])
    if row["kind"] == "daily":
        levels = source["level_counts"].values()
        observed = {
            "events": source["totals"]["events"],
            "warning_events": sum(value.get("WARNING", 0) for value in levels),
            "error_events": sum(
                sum(value.get(level, 0) for level in ("ERROR", "FATAL", "CRITICAL"))
                for value in source["level_counts"].values()
            ),
            "http_4xx": sum(value["4xx"] for value in source["http_summary"].values()),
            "http_5xx": sum(value["5xx"] for value in source["http_summary"].values()),
        }
    else:
        observed = source.get("observed_totals", {})
    findings = []
    for finding in result["findings"][:3]:
        findings.append(
            {"issue": finding["issue"][:300], "hypothesis": finding["hypothesis"][:300]}
        )
    return {
        "report_id": row["report_id"],
        "observed_totals": observed,
        "date": row["period_start"],
        "revision": row["revision"],
        "coverage_complete": bool(row["coverage_complete"]),
        "summary": result["summary"][:800],
        "severity": result["severity"],
        "findings": findings,
        "specialist_analysis": {
            key: {
                "status": result[key]["status"],
                "summary": result[key]["summary"][:300],
                "limitations": [value[:160] for value in result[key]["limitations"][:2]],
            }
            for key in ("incident_analysis", "performance_analysis") if result.get(key)
        },
        "scheduled_health_probes": health_brief(source.get("scheduled_health_probes")),
        "limitations": [value[:200] for value in result["limitations"][:3]],
    }


class ReportingService:
    def __init__(
        self,
        settings,
        *,
        provider=None,
        sources_config=Path("config/log_sources.fixture.yaml"),
        interval_minutes=5,
        now=None,
    ):
        if not 1 <= interval_minutes <= 1440:
            raise ValueError("interval_minutes must be between 1 and 1440")
        self.settings, self.provider = settings, provider
        self.sources_config, self.interval = sources_config, interval_minutes
        self.now = now
        self.root = settings.data_dir.resolve()
        data_directory(self.root)
        self.reports = None

    def execute(self, kind, date=None, *, analyze=False):
        if analyze and self.settings.database_url:
            raise ValueError(
                "PostgreSQL analysis is executed through jobs and the single Worker"
            )
        period = for_period(kind, date, now=self.now)
        with collector_lock(self.root / "reports"):
            self.reports = open_report_store(self.root / "reports", self.settings)
            try:
                with collector_lock(self.root / "collection"):
                    collection = BatchStore(self.root / "collection")
                    try:
                        collection.recover()
                        collection.index_existing()
                        snapshot, manifest = self._input(period, collection)
                    finally:
                        collection.close()
                from aiops.providers.instructions import INSTRUCTIONS
                from aiops.reporting.health_metrics import attach_health_metrics

                if kind == "daily":
                    attach_health_metrics(snapshot, manifest, self.settings, period)
                manifest["analysis_policy"] = {
                    "provider": "codex-cli",
                    "model": self.settings.model,
                    "instructions_sha256": hashlib.sha256(
                        INSTRUCTIONS.encode()
                    ).hexdigest(),
                    "input_contract": 3,
                }
                manifest["max_input_bytes"] = min(90000, self.settings.max_input_bytes)
                fingerprint = hashlib.sha256(encoded(manifest).encode()).hexdigest()
                snapshot["input_fingerprint"] = fingerprint
                snapshot = fit_input(snapshot, manifest["max_input_bytes"])
                row, reused = self.reports.save_prepared(
                    period,
                    fingerprint,
                    snapshot,
                    manifest,
                    snapshot["data_quality"]["complete"],
                )
                analysis_reused = bool(analyze and row["status"] == "COMPLETED")
                if analyze and row["status"] != "COMPLETED":
                    if not has_input(snapshot):
                        raise ValueError(
                            "no collected data or valid daily reports for analysis"
                        )
                    if self.provider is None:
                        raise ValueError("analysis provider required")
                    self.reports.status(row["report_id"], "RUNNING")
                    try:
                        from aiops.providers.codex import CodexProvider

                        def analyze(request, timeout):
                            provider = self.provider
                            if isinstance(provider, CodexProvider):
                                provider = provider.with_timeout(timeout)
                            return provider.analyze(request)

                        result = analyze_validated(
                            self.settings, AnalysisRequest(row["input_json"], report_id=row["report_id"]),
                            analyze, validate_references,
                        )
                        row = self.reports.status(
                            row["report_id"], "COMPLETED", result=result.model_dump()
                        )
                    except ProviderError as exc:
                        row = self.reports.status(
                            row["report_id"], "FAILED", error=exc.kind.value
                        )
                        self.reports.export(row)
                        raise
                    except BaseException:
                        # Persist interruption without copying exception text or log contents.
                        row = self.reports.status(
                            row["report_id"], "FAILED", error="interrupted"
                        )
                        self.reports.export(row)
                        raise
                directory = self.reports.export(row)
                return {
                    "report_id": row["report_id"],
                    "type": period.kind,
                    "period": period.as_dict(),
                    "revision": row["revision"],
                    "status": row["status"],
                    "reused": reused,
                    "analysis_reused": analysis_reused,
                    "coverage_complete": bool(row["coverage_complete"]),
                    "input": str(directory / "input.json"),
                    "manifest": str(directory / "manifest.json"),
                    "result": str(directory / "result.json")
                    if row["status"] == "COMPLETED"
                    else None,
                    "data_quality": json.loads(row["input_json"])["data_quality"],
                }
            finally:
                self.reports.close()

    def list(self, kind=None):
        with collector_lock(self.root / "reports"):
            self.reports = open_report_store(self.root / "reports", self.settings)
            try:
                with collector_lock(self.root / "collection"):
                    collection = BatchStore(self.root / "collection")
                    try:
                        collection.recover()
                        collection.index_existing()
                        rows = self.reports.list(kind)
                        for row in rows:
                            full = self.reports.row(row["report_id"])
                            row["coverage_complete"] = bool(row["coverage_complete"])
                            row["stale"] = not self._current(full, collection)
                            self.reports.export(full)
                        return rows
                    finally:
                        collection.close()
            finally:
                self.reports.close()

    def _daily_sources(self, period, collection):
        available, missing, outdated = [], [], []
        for day in period.days:
            row = self.reports.latest_completed("daily", day)
            if row is None:
                missing.append(day)
            else:
                # A completed daily report remains evidence even if late logs
                # were collected later. Flag its coverage; do not erase the day.
                available.append(row)
                if not self._current(row, collection):
                    outdated.append(row["report_id"])
        return available, missing, outdated

    def _weekly_context(self, period, collection):
        rows = self.reports.completed_overlapping(
            "weekly", period.label, period.end.date().isoformat()
        )
        selected = {}
        for value in rows:
            row = dict(value)
            if row["period_start"] not in selected and self._current(row, collection):
                selected[row["period_start"]] = row
        return list(selected.values())

    def _current(self, row, collection):
        manifest = json.loads(row["manifest_json"])
        if row["kind"] == "daily":
            return all(
                collection.day_version(day) == generation
                for day, generation in manifest["day_versions"].items()
            )
        period = for_period(row["kind"], row["period_start"], now=self.now)
        available, missing, outdated = self._daily_sources(period, collection)
        if manifest["daily_report_ids"] != {
            value["period_start"]: value["report_id"] for value in available
        }:
            return False
        if manifest["missing_dates"] != missing:
            return False
        # Later raw collection does not change the pinned report inputs.
        # A newer completed daily version still invalidates daily_report_ids.
        if (manifest.get('daily_source_policy') != 'completed_versions_with_late_data_warning'
                and manifest["outdated_report_ids"] != outdated):
            return False
        from aiops.investigation.store import completed_summaries

        investigations = completed_summaries(self.settings, [value["report_id"] for value in available])
        if manifest.get("investigation_ids", {}) != {
            report_id: value["investigation_id"] for report_id, value in investigations.items()
        }:
            return False
        if 'operator_evaluations' in manifest:
            from aiops.reporting.evaluations import evaluation_rollup
            if manifest['operator_evaluations']['signature'] != evaluation_rollup(self.settings, available)['signature']:
                return False
        if row["kind"] == "monthly":
            context = self._weekly_context(period, collection)
            return manifest["weekly_context_ids"] == [
                value["report_id"] for value in context
            ]
        return True

    def _input(self, period, collection):
        if period.kind == "daily":
            config = load_config(self.sources_config)
            expected = [
                name for name, source in config.sources.items() if source.enabled
            ]
            expected += ["system"] if config.system.enabled else []
            expected += ["docker"] if config.docker.enabled else []
            return daily_input(collection, period, expected, self.interval)
        available, missing, outdated = self._daily_sources(period, collection)
        context = (
            self._weekly_context(period, collection) if period.kind == "monthly" else []
        )
        incomplete = [
            row["report_id"] for row in available if not row["coverage_complete"]
        ]
        manifest = {
            "schema_version": 1,
            "period": period.as_dict(),
            "daily_source_policy": "completed_versions_with_late_data_warning",
            "daily_report_ids": {
                row["period_start"]: row["report_id"] for row in available
            },
            "missing_dates": missing,
            "outdated_report_ids": outdated,
            "weekly_context_ids": [row["report_id"] for row in context],
        }
        from aiops.investigation.store import completed_summaries

        investigations = completed_summaries(self.settings, [row["report_id"] for row in available])
        manifest["investigation_ids"] = {
            report_id: value["investigation_id"] for report_id, value in investigations.items()
        }
        from aiops.reporting.evaluations import evaluation_rollup

        evaluations = evaluation_rollup(self.settings, available)
        manifest['operator_evaluations'] = copy.deepcopy(evaluations)
        daily_briefs = [brief(row) for row in available]
        for child in daily_briefs:
            child['additional_collected_data'] = child['report_id'] in outdated
            if child["report_id"] in investigations:
                child["investigation"] = investigations[child["report_id"]]
        snapshot = {
            "schema_version": 1,
            "analysis_type": period.kind,
            "period": period.as_dict(),
            "data_quality": {
                "complete": not missing and not incomplete and not outdated,
                "daily_source_policy": "completed_versions_with_late_data_warning",
                "expected_daily_reports": len(period.days),
                "available_daily_reports": len(available),
                "missing_dates": missing,
                "outdated_report_ids": outdated,
                "incomplete_daily_reports": incomplete,
            },
            "daily_reports": daily_briefs,
            "operator_evaluations": evaluations,
            "observed_totals": {
                key: sum(value["observed_totals"].get(key, 0) for value in daily_briefs)
                for key in (
                    "events",
                    "warning_events",
                    "error_events",
                    "http_4xx",
                    "http_5xx",
                )
            },
            "weekly_context": [brief(row) for row in context],
            "limitations": [
                "Daily reports are the primary evidence. Weekly context is supplemental; never add its counts again.",
                "Completed daily reports remain included when later raw logs exist. outdated_report_ids marks included reports that do not cover all later collection; only missing_dates are absent days.",
                "Totals describe the selected report snapshots, not all currently stored raw logs. Do not infer healthy days from missing reports or complete coverage from included older reports.",
                "Only supplied report IDs are valid evidence references for this summary.",
                "Each source report is summarized; full results and lineage remain in the report catalogue.",
            ],
        }
        return snapshot, manifest

    def is_current(self, report_id):
        with collector_lock(self.root / "reports"):
            self.reports = open_report_store(self.root / "reports", self.settings)
            try:
                row = self.reports.row(report_id)
                if row is None:
                    raise ValueError("unknown report")
                with collector_lock(self.root / "collection"):
                    collection = BatchStore(self.root / "collection")
                    try:
                        collection.recover()
                        collection.index_existing()
                        return self._current(row, collection)
                    finally:
                        collection.close()
            finally:
                self.reports.close()
