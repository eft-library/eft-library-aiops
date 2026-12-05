"""Real PostgreSQL tests; opt in to an ephemeral Unix-socket cluster."""

import json
import os
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
import yaml
from test_reporting import FakeProvider, add_batch

from aiops.cli import main
from aiops.config import Settings
from aiops.providers.base import AnalysisRequest, ErrorKind, ProviderError
from aiops.providers.codex import CodexProvider
from aiops.reporting.periods import SEOUL
from aiops.reporting.service import ReportingService
from aiops.storage.import_sqlite import import_sqlite
from aiops.storage.jobs import JobQueue, submit
from aiops.storage.postgres import CODEX_LOCK, advisory_lock, doctor, initialize
from aiops.storage.reports import PostgresReportStore
from aiops.worker import Worker

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(
        os.getenv("AIOPS_RUN_POSTGRES_TESTS") != "1",
        reason="explicit PostgreSQL opt-in required",
    ),
]


@pytest.fixture(scope="session")
def postgres_url():
    binary = Path(
        os.getenv("AIOPS_POSTGRES_BIN", "/opt/homebrew/opt/postgresql@17/bin")
    )
    if not (binary / "initdb").is_file():
        pytest.fail("Set AIOPS_POSTGRES_BIN to a PostgreSQL 17 bin directory")
    with tempfile.TemporaryDirectory(prefix="aiops-pg-", dir="/tmp") as temp:
        root = Path(temp)
        data, sockets = root / "db", root / "sockets"
        sockets.mkdir()
        subprocess.run(
            [
                str(binary / "initdb"),
                "-D",
                str(data),
                "-A",
                "trust",
                "-U",
                "postgres",
                "--no-locale",
                "-E",
                "UTF8",
            ],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                str(binary / "pg_ctl"),
                "-D",
                str(data),
                "-l",
                str(root / "server.log"),
                "-w",
                "start",
                "-o",
                f"-h '' -k {sockets} -p 5432",
            ],
            check=True,
            capture_output=True,
        )
        try:
            base = f"postgresql://postgres@/postgres?host={sockets}&port=5432"
            with psycopg.connect(base, autocommit=True) as conn:
                conn.execute("CREATE DATABASE aiops_test")
            yield f"postgresql://postgres@/aiops_test?host={sockets}&port=5432"
        finally:
            subprocess.run(
                [
                    str(binary / "pg_ctl"),
                    "-D",
                    str(data),
                    "-m",
                    "immediate",
                    "-w",
                    "stop",
                ],
                check=True,
                capture_output=True,
            )


@pytest.fixture
def pg_setup(postgres_url, tmp_path):
    # This is exclusively the fixture-created database, never a production DSN.
    with psycopg.connect(postgres_url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS aiops CASCADE")
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    settings = Settings(data_dir=tmp_path / "data", database_url=postgres_url)
    initialize(settings)
    config = tmp_path / "sources.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "sources": {"fastapi": {"type": "file", "path": "app.log"}},
                "system": {"enabled": False},
            }
        )
    )
    service = ReportingService(settings, sources_config=config, interval_minutes=1440)
    return settings, service, config


def seed(service, day="2020-01-01", suffix="one"):
    stamp = datetime.fromisoformat(day + "T12:00:00").replace(tzinfo=SEOUL)
    add_batch(service, "batch-" + suffix, [stamp], collected_at=stamp)
    return service.execute("daily", day)


def test_migration_is_explicit_idempotent_and_scoped(pg_setup):
    settings, _, _ = pg_setup
    initialize(settings)
    assert doctor(settings)["migration"] == 4
    with psycopg.connect(settings.database_url) as conn:
        rows = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename LIKE 'aiops_%'"
        ).fetchall()
        assert {row[0] for row in rows} == {
            "aiops_schema_migrations",
            "aiops_batches",
            "aiops_reports",
            "aiops_report_versions",
            "aiops_report_dependencies",
            "aiops_analysis_jobs",
            "aiops_job_attempts",
            "aiops_investigations",
            "aiops_investigation_attempts",
            "aiops_finding_evaluations",
        }


def test_prepare_persists_batch_reference_and_version(pg_setup):
    settings, service, _ = pg_setup
    first = seed(service)
    second = service.execute("daily", "2020-01-01")
    assert first["report_id"] == second["report_id"] and second["reused"]
    store = PostgresReportStore(settings.data_dir / "aiops_reports", settings)
    try:
        assert store.row(first["report_id"])["status"] == "PREPARED"
        assert (
            store.db.execute(
                "SELECT count(*) AS n FROM public.aiops_batches"
            ).fetchone()["n"]
            == 1
        )
        assert (
            store.db.execute(
                "SELECT count(*) AS n FROM public.aiops_report_dependencies"
            ).fetchone()["n"]
            == 1
        )
    finally:
        store.close()


def test_queue_is_idempotent_and_worker_saves_result(pg_setup):
    settings, service, config = pg_setup
    prepared = seed(service)
    first = submit(
        settings, "daily", "2020-01-01", config=config, interval_minutes=1440
    )
    second = submit(
        settings, "daily", "2020-01-01", config=config, interval_minutes=1440
    )
    assert first["job_id"] == second["job_id"]
    provider = FakeProvider()
    with Worker(settings, provider=provider) as worker:
        result = worker.once()
        assert result["status"] == "COMPLETED"
        assert worker.once()["status"] == "idle"
    assert len(provider.calls) == 1
    assert service.list()[0]["status"] == "COMPLETED"
    assert Path(prepared["input"]).with_name("result.json").is_file()
    assert (
        submit(settings, "daily", "2020-01-01", config=config, interval_minutes=1440)[
            "status"
        ]
        == "COMPLETED"
    )


def test_priority_then_completed_lower_report_dependency(pg_setup):
    settings, service, _ = pg_setup
    normal = seed(service)
    critical = seed(service, "2020-01-02", "two")
    queue = JobQueue(settings)
    try:
        queue.enqueue(normal["report_id"])
        queue.enqueue(critical["report_id"], priority="critical")
        with Worker(settings, provider=FakeProvider()) as worker:
            assert worker.once()["report_id"] == critical["report_id"]
            assert worker.once()["report_id"] == normal["report_id"]
    finally:
        queue.close()
    week = service.execute("weekly", "2019-12-30")
    assert (
        json.loads(Path(week["manifest"]).read_text())["daily_report_ids"]["2020-01-01"]
        == normal["report_id"]
    )


def test_second_worker_is_rejected(pg_setup):
    settings, _, _ = pg_setup
    with Worker(settings, provider=FakeProvider()):
        with pytest.raises(ProviderError) as error:
            with Worker(settings, provider=FakeProvider()):
                pass
        assert error.value.kind == ErrorKind.BUSY


def test_direct_codex_and_worker_share_database_execution_gate(pg_setup):
    settings, _, _ = pg_setup
    with advisory_lock(settings, CODEX_LOCK):
        with pytest.raises(ProviderError) as error:
            CodexProvider(settings).analyze(AnalysisRequest("{}"))
        assert error.value.kind == ErrorKind.BUSY


def test_network_retry_has_backoff_and_attempt_history(pg_setup):
    settings, service, _ = pg_setup
    report = seed(service)
    queue = JobQueue(settings)
    provider = FakeProvider()
    provider.fail = True
    try:
        job = queue.enqueue(report["report_id"], max_attempts=2)
        with Worker(settings, provider=provider) as worker:
            failed = worker.once()
            assert failed["status"] == "PENDING" and failed["error"] == "network"
            assert worker.once()["status"] == "idle"
            queue.db.execute(
                "UPDATE public.aiops_analysis_jobs SET available_at=now() WHERE job_id=%s",
                (job["job_id"],),
            )
            provider.fail = False
            assert worker.once()["status"] == "COMPLETED"
        attempts = queue.db.execute(
            "SELECT status FROM public.aiops_job_attempts ORDER BY attempt"
        ).fetchall()
        assert [row["status"] for row in attempts] == ["FAILED", "COMPLETED"]
        assert queue.list()[0]["attempt_count"] == 2
    finally:
        queue.close()


@pytest.mark.parametrize("kind", [ErrorKind.AUTH, ErrorKind.RATE_LIMIT])
def test_auth_and_rate_limits_do_not_loop(pg_setup, kind):
    settings, service, _ = pg_setup
    report = seed(service)

    class Failing(FakeProvider):
        def analyze(self, request):
            raise ProviderError(kind)

    queue = JobQueue(settings)
    try:
        queue.enqueue(report["report_id"])
        with Worker(settings, provider=Failing()) as worker:
            result = worker.once()
            assert result["status"] == "FAILED" and result["attempt_count"] == 1
            assert worker.once()["status"] == "idle"
    finally:
        queue.close()


def test_retry_budget_terminal_timeout_and_manual_retry(pg_setup):
    settings, service, _ = pg_setup
    report = seed(service)

    class Timeout(FakeProvider):
        def analyze(self, request):
            raise ProviderError(ErrorKind.TIMEOUT)

    queue = JobQueue(settings)
    try:
        job = queue.enqueue(report["report_id"], max_attempts=1)
        with Worker(settings, provider=Timeout()) as worker:
            result = worker.once()
            assert result["status"] == "TIMEOUT"
        queue.retry(job["job_id"])
        with Worker(settings, provider=FakeProvider()) as worker:
            assert worker.once()["status"] == "COMPLETED"
    finally:
        queue.close()


def test_new_worker_recovers_interruption_and_fences_old_owner(pg_setup):
    settings, service, _ = pg_setup
    report = seed(service)
    queue = JobQueue(settings)
    try:
        queue.enqueue(report["report_id"])
        old_owner = uuid4()
        claimed = queue.claim(old_owner)
        with Worker(settings, provider=FakeProvider()) as worker:
            assert worker.recovered == 1
            assert queue.list()[0]["status"] == "PENDING"
            assert queue.finish(claimed, old_owner, error="execution") is None
    finally:
        queue.close()


def test_stale_job_cancelled_without_codex(pg_setup):
    settings, service, _ = pg_setup
    report = seed(service)
    queue = JobQueue(settings)
    provider = FakeProvider()
    try:
        queue.enqueue(report["report_id"])
        seed(service, suffix="late")
        with Worker(settings, provider=provider) as worker:
            result = worker.once()
            assert result["status"] == "CANCELLED" and result["error"] == "stale_input"
        assert not provider.calls
    finally:
        queue.close()


def test_pending_cancellation(pg_setup):
    settings, service, _ = pg_setup
    report = seed(service)
    queue = JobQueue(settings)
    try:
        job = queue.enqueue(report["report_id"])
        assert queue.cancel(job["job_id"])["status"] == "CANCELLED"
        with Worker(settings, provider=FakeProvider()) as worker:
            assert worker.once()["status"] == "idle"
    finally:
        queue.close()


def test_sqlite_import_preserves_id_result_and_source(pg_setup):
    from dataclasses import replace

    settings, service, config = pg_setup
    local = ReportingService(
        replace(settings, database_url=None),
        provider=FakeProvider(),
        sources_config=config,
        interval_minutes=1440,
    )
    seed(local)
    old = local.execute("daily", "2020-01-01", analyze=True)
    sqlite_path = settings.data_dir / "reports" / "reports.sqlite3"
    before = sqlite_path.read_bytes()
    assert import_sqlite(settings)["imported"] == 1
    assert import_sqlite(settings)["imported"] == 0
    assert sqlite_path.read_bytes() == before
    assert service.list()[0]["report_id"] == old["report_id"]
    assert service.list()[0]["status"] == "COMPLETED"


def test_report_run_cli_enqueues_instead_of_calling_codex(
    pg_setup, monkeypatch, capsys
):
    settings, service, config = pg_setup
    seed(service)
    monkeypatch.setenv("AIOPS_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("AIOPS_DATABASE_URL", settings.database_url)
    provider = FakeProvider()
    assert (
        main(
            [
                "report",
                "run",
                "--type",
                "daily",
                "--date",
                "2020-01-01",
                "--config",
                str(config),
                "--interval-minutes",
                "1440",
            ],
            provider=provider,
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["status"] == "PENDING"
    assert not provider.calls


def test_migration_rollback_only_removes_aiops_objects(pg_setup):
    from importlib.resources import files

    settings, _, _ = pg_setup
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute("CREATE TABLE public.must_survive(id integer)")
        conn.execute(
            files("aiops.storage").joinpath("sql/001_rollback.sql").read_text(),
            prepare=False,
        )
        assert (
            conn.execute("SELECT to_regclass('public.must_survive')").fetchone()[0]
            == "must_survive"
        )
        conn.execute("DROP TABLE public.must_survive")


def test_sync_registers_unreferenced_batches_without_raw_logs(pg_setup):
    from aiops.storage.import_sqlite import sync_batches

    settings, service, _ = pg_setup
    add_batch(
        service,
        "batch-not-analyzed",
        [datetime(2020, 1, 1, 12, tzinfo=SEOUL)],
        collected_at=datetime(2020, 1, 1, 12, tzinfo=SEOUL),
    )
    assert sync_batches(settings)["registered"] == 1
    assert sync_batches(settings)["registered"] == 0
    store = PostgresReportStore(settings.data_dir / "aiops_reports", settings)
    try:
        row = store.db.execute("SELECT * FROM public.aiops_batches").fetchone()
        assert row["relative_path"] == "collection/batches/batch-not-analyzed"
        assert "message" not in row
    finally:
        store.close()


def test_sqlite_weekly_and_monthly_import_preserves_deferred_dependencies(pg_setup):
    from dataclasses import replace

    settings, service, config = pg_setup
    local = ReportingService(
        replace(settings, database_url=None),
        provider=FakeProvider(),
        sources_config=config,
        interval_minutes=1440,
    )
    seed(local)
    local.execute("daily", "2020-01-01", analyze=True)
    local.execute("weekly", "2019-12-30", analyze=True)
    local.execute("monthly", "2020-01-01", analyze=True)
    assert import_sqlite(settings)["imported"] == 3
    assert all(row["status"] == "COMPLETED" for row in service.list())
    assert len(service.list()) == 3


def test_completion_is_atomic_if_report_update_fails(pg_setup):
    settings, service, _ = pg_setup
    report = seed(service)
    queue = JobQueue(settings)
    try:
        queue.enqueue(report["report_id"])
        owner = uuid4()
        job = queue.claim(owner)
        queue.db.execute("""CREATE FUNCTION public.reject_completion() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN IF NEW.status='COMPLETED' THEN RAISE EXCEPTION 'test failure'; END IF; RETURN NEW; END $$""")
        queue.db.execute(
            "CREATE TRIGGER reject_completion BEFORE UPDATE ON public.aiops_report_versions FOR EACH ROW EXECUTE FUNCTION public.reject_completion()"
        )
        result = FakeProvider().analyze(AnalysisRequest("{}")).model_dump()
        with pytest.raises(psycopg.Error):
            queue.finish(job, owner, result=result)
        assert queue.list()[0]["status"] == "RUNNING"
        assert (
            queue.db.execute("SELECT status FROM public.aiops_job_attempts").fetchone()[
                "status"
            ]
            == "RUNNING"
        )
        assert (
            queue.db.execute(
                "SELECT status FROM public.aiops_report_versions"
            ).fetchone()["status"]
            == "RUNNING"
        )
        queue.db.execute(
            "DROP TRIGGER reject_completion ON public.aiops_report_versions"
        )
        assert queue.finish(job, owner, result=result)["status"] == "COMPLETED"
    finally:
        queue.close()


def test_report_list_never_resets_a_running_worker_job(pg_setup):
    settings, service, _ = pg_setup
    report = seed(service)
    queue = JobQueue(settings)
    try:
        queue.enqueue(report["report_id"])
        queue.claim(uuid4())
        assert service.list()[0]["status"] == "RUNNING"
        assert queue.list()[0]["status"] == "RUNNING"
    finally:
        queue.close()


def test_actual_provider_path_uses_global_gate_inside_worker(pg_setup, monkeypatch):
    import sys
    from dataclasses import replace

    from test_phase1 import events

    from aiops.providers import codex

    settings, service, _ = pg_setup
    settings = replace(settings, codex_bin=sys.executable)
    report = seed(service)
    queue = JobQueue(settings)
    try:
        queue.enqueue(report["report_id"])
        calls = []

        def fake_run(*args, **kwargs):
            calls.append(1)
            with pytest.raises(ProviderError) as error:
                CodexProvider(settings).analyze(AnalysisRequest("{}"))
            assert error.value.kind == ErrorKind.BUSY
            assert "PGPASSWORD" not in kwargs["env"]
            assert "AIOPS_DATABASE_URL" not in kwargs["env"]
            return 0, events(FakeProvider().analyze(AnalysisRequest("{}")).report.model_dump()), ""

        monkeypatch.setattr(codex, "run", fake_run)
        with Worker(settings) as worker:
            assert worker.once()["status"] == "COMPLETED"
        assert len(calls) == 1
    finally:
        queue.close()


def test_null_dependency_is_rejected(pg_setup):
    settings, service, _ = pg_setup
    report = seed(service)
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "INSERT INTO public.aiops_report_dependencies(report_id,dependency_type,dependency_id) VALUES (%s,'batch','missing')",
                (report["report_id"],),
            )


def test_worker_pins_requested_model_from_submission(pg_setup, monkeypatch):
    from dataclasses import replace

    from aiops import worker as worker_module

    settings, service, _ = pg_setup
    service.settings = replace(settings, model="submitted-model")
    report = seed(service)
    queue = JobQueue(settings)
    selected = []

    class Capturing(FakeProvider):
        def __init__(self, settings):
            super().__init__()
            selected.append(settings.model)

    monkeypatch.setattr(worker_module, "CodexProvider", Capturing)
    try:
        queue.enqueue(report["report_id"])
        with Worker(replace(settings, model="changed-worker-default")) as worker:
            assert worker.once()["status"] == "COMPLETED"
        assert selected == ["submitted-model"]
    finally:
        queue.close()


def test_invalid_evidence_fails_without_storing_success(pg_setup):
    from aiops.providers.base import Finding

    settings, service, _ = pg_setup
    report = seed(service)

    class Invalid(FakeProvider):
        def analyze(self, request):
            result = super().analyze(request)
            result.report.findings = [
                Finding(
                    issue="test",
                    hypothesis="test",
                    evidence_ids=["fabricated"],
                    recommended_checks=[],
                )
            ]
            return result

    queue = JobQueue(settings)
    try:
        queue.enqueue(report["report_id"])
        with Worker(settings, provider=Invalid()) as worker:
            result = worker.once()
            assert result["status"] == "FAILED" and result["error"] == "invalid_output"
        assert service.list()[0]["status"] == "FAILED"
    finally:
        queue.close()


def test_migration_runs_as_non_superuser_database_owner(pg_setup):
    from dataclasses import replace

    from psycopg.conninfo import make_conninfo

    settings, _, _ = pg_setup
    with psycopg.connect(settings.database_url, autocommit=True) as admin:
        admin.execute(
            "CREATE ROLE aiops_test_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE"
        )
        admin.execute("CREATE DATABASE aiops_test_role OWNER aiops_test_app")
        try:
            role_settings = replace(
                settings,
                database_url=make_conninfo(
                    settings.database_url,
                    user="aiops_test_app",
                    dbname="aiops_test_role",
                ),
            )
            initialize(role_settings)
            assert doctor(role_settings)["status"] == "ready"
            queue = JobQueue(role_settings)
            try:
                assert queue.list() == []
                assert (
                    queue.db.execute(
                        "SELECT rolsuper FROM pg_roles WHERE rolname=current_user"
                    ).fetchone()["rolsuper"]
                    is False
                )
            finally:
                queue.close()
        finally:
            admin.execute("DROP DATABASE aiops_test_role")
            admin.execute("DROP ROLE aiops_test_app")


def make_legacy_schema(settings, *, keep_unrelated=False):
    from importlib.resources import files


    names = (
        "schema_migrations",
        "batches",
        "reports",
        "report_versions",
        "report_dependencies",
        "analysis_jobs",
        "job_attempts",
    )
    legacy = files("aiops.storage").joinpath("sql/001_initial.sql").read_text()
    for name in names:
        legacy = legacy.replace("public.aiops_" + name, "aiops." + name)
    legacy = legacy.replace("aiops_analysis_jobs_pending", "analysis_jobs_pending")
    legacy = legacy.replace("VALUES (1),(2)", "VALUES (1)")
    legacy = legacy.replace("BEGIN;", "BEGIN; CREATE SCHEMA aiops;", 1)
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public", prepare=False)
        conn.execute(legacy, prepare=False)
        # Intentionally collide with generic old index/sequence names in public.
        conn.execute(
            "CREATE TABLE public.reports(period_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY)"
        )
        conn.execute("INSERT INTO public.reports DEFAULT VALUES")
        period_id = conn.execute(
            "INSERT INTO aiops.reports(kind,period_start,period_end) VALUES ('daily','2020-01-01','2020-01-02') RETURNING period_id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO aiops.report_versions(report_id,period_id,revision,fingerprint,status,input_json,manifest_json,coverage_complete) VALUES ('preserved-version',%s,1,%s,'PREPARED','{}','{}',false)",
            (period_id, "a" * 64),
        )
        conn.execute(
            "INSERT INTO aiops.analysis_jobs(job_id,report_id,status) VALUES (%s,'preserved-version','PENDING')",
            (uuid4(),),
        )
        if keep_unrelated:
            conn.execute("CREATE TABLE aiops.unrelated_table(id integer)")
    return period_id


@pytest.mark.parametrize("keep_unrelated", [False, True])
def test_legacy_upgrade_preserves_data_foreign_keys_and_identity(
    pg_setup, keep_unrelated
):
    settings, _, _ = pg_setup
    previous_id = make_legacy_schema(settings, keep_unrelated=keep_unrelated)
    assert initialize(settings)["schema"] == "public"
    assert doctor(settings)["migration"] == 4
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        assert (
            conn.execute("SELECT report_id FROM public.aiops_analysis_jobs").fetchone()[
                0
            ]
            == "preserved-version"
        )
        assert conn.execute("SELECT count(*) FROM public.reports").fetchone()[0] == 1
        new_id = conn.execute(
            "INSERT INTO public.aiops_reports(kind,period_start,period_end) VALUES ('daily','2020-01-02','2020-01-03') RETURNING period_id"
        ).fetchone()[0]
        assert new_id > previous_id
        assert (
            conn.execute("SELECT to_regnamespace('aiops') IS NOT NULL").fetchone()[0]
            == keep_unrelated
        )
    initialize(settings)
    store = PostgresReportStore(settings.data_dir / "reports", settings)
    try:
        assert store.row("preserved-version")["fingerprint"] == "a" * 64
    finally:
        store.close()


def test_legacy_upgrade_collision_rolls_back_without_overwriting(pg_setup):
    settings, _, _ = pg_setup
    make_legacy_schema(settings)
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute("CREATE TABLE public.aiops_reports(original_value text)")
        conn.execute("INSERT INTO public.aiops_reports VALUES ('keep-existing-data')")
    with pytest.raises(psycopg.Error):
        initialize(settings)
    with psycopg.connect(settings.database_url) as conn:
        assert (
            conn.execute("SELECT original_value FROM public.aiops_reports").fetchone()[
                0
            ]
            == "keep-existing-data"
        )
        assert (
            conn.execute("SELECT count(*) FROM aiops.report_versions").fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT to_regclass('public.aiops_schema_migrations')"
            ).fetchone()[0]
            is None
        )


def test_simple_flow_setup_collect_status_and_registration_recovery(
    pg_setup, monkeypatch, capsys
):
    from aiops.storage import import_sqlite as imports

    settings, _, config = pg_setup
    monkeypatch.setenv("AIOPS_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("AIOPS_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("AIOPS_SOURCES_CONFIG", str(config))
    # Repeated setup is safe and needs no separate import or sync commands.
    assert main(["setup"]) == 0
    assert main(["setup"]) == 0
    capsys.readouterr()
    real_sync = imports.sync_batches

    def unavailable(settings):
        raise psycopg.OperationalError("private server details")

    monkeypatch.setattr(imports, "sync_batches", unavailable)
    assert main(["collect", "--all"]) == 11
    failed = capsys.readouterr().out
    assert "private server details" not in failed
    first = json.loads(failed)
    assert first["database_registration"]["status"] == "pending"
    assert Path(first["snapshot"]).is_file()
    monkeypatch.setattr(imports, "sync_batches", real_sync)
    # A later collection catches up both the old and the new durable batches.
    assert main(["collect", "--all"]) in (0, 10)
    collected = json.loads(capsys.readouterr().out)
    assert collected["database_registration"]["registered"] == 2
    assert main(["status"]) == 0
    overview = json.loads(capsys.readouterr().out)
    assert overview["collection"]["batches"] == 2
    assert overview["registered_batches"] == 2


def test_missing_report_input_has_actionable_safe_error(pg_setup, monkeypatch, capsys):
    settings, _, config = pg_setup
    monkeypatch.setenv("AIOPS_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("AIOPS_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("AIOPS_SOURCES_CONFIG", str(config))
    assert main(["report", "run", "--type", "daily", "--date", "2020-01-01"]) == 2
    error = json.loads(capsys.readouterr().err)
    assert error["error"] == "no_report_input"
    assert "전날" in error["message"]
    assert settings.database_url not in error["message"]


def test_monthly_api_accepts_oversized_november_input(pg_setup):
    from fastapi.testclient import TestClient

    from aiops.api import create_app
    from aiops.reporting.store import encoded

    settings, service, config = pg_setup
    report = FakeProvider().analyze(AnalysisRequest("{}")).model_dump(mode="json")
    health_probes = {
        "status": "observed",
        "services": [
            {"service": f"service-{index}", "current": {"samples": 288, "mean_ms": 50}}
            for index in range(50)
        ],
    }
    expected = {}
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        for day in range(1, 31):
            date = f"2026-11-{day:02d}"
            prepared = seed(service, day=date, suffix=date)
            report_id = prepared["report_id"]
            expected[date] = report_id
            source = json.loads(Path(prepared["input"]).read_text())
            source["scheduled_health_probes"] = health_probes
            conn.execute(
                """UPDATE public.aiops_report_versions
                   SET status='COMPLETED', result_json=%s, input_json=%s
                   WHERE report_id=%s""",
                (psycopg.types.json.Jsonb(report), psycopg.types.json.Jsonb(source), report_id),
            )

    with TestClient(create_app(settings, token="test-key", sources_config=config)) as client:
        response = client.post(
            "/v1/reports",
            headers={"X-AIOps-Key": "test-key"},
            json={"type": "monthly", "date": "2026-11-01"},
        )
    assert response.status_code == 202
    job = response.json()
    assert job["job_id"] and job["status"] == "PENDING"
    store = PostgresReportStore(settings.data_dir / "reports", settings)
    try:
        row = store.row(job["report_id"])
    finally:
        store.close()
    snapshot = json.loads(row["input_json"])
    assert len(encoded(snapshot).encode()) <= 90_000
    assert len(snapshot["daily_reports"]) == 30
    assert all("scheduled_health_probes" not in child for child in snapshot["daily_reports"])
    assert {child["date"]: child["report_id"] for child in snapshot["daily_reports"]} == expected
    assert json.loads(row["manifest_json"])["daily_report_ids"] == expected


def test_http_api_enqueues_executes_and_exposes_result_without_airflow_files(pg_setup):
    from fastapi.testclient import TestClient

    from aiops.api import create_app

    settings, service, config = pg_setup
    seed(service)
    provider = FakeProvider()
    with TestClient(create_app(
        settings, token="test-only-key", sources_config=config, provider=provider,
    )) as client:
        assert client.post("/v1/worker/run-once").status_code == 401
        client.headers["X-AIOps-Key"] = "wrong"
        assert client.get("/v1/status").status_code == 401
        client.headers["X-AIOps-Key"] = "test-only-key"
        assert client.post("/v1/reports", json={
            "type": "daily", "date": "2020-01-01", "config": "/etc/passwd",
        }).status_code == 422
        response = client.post("/v1/reports", json={"type": "daily", "date": "2020-01-01"})
        assert response.status_code == 202
        job = response.json()
        assert job["status"] == "PENDING"
        assert not provider.calls
        repeated = client.post("/v1/reports", json={"type": "daily", "date": "2020-01-01"})
        assert repeated.json()["job_id"] == job["job_id"]
        outcome = client.post("/v1/worker/run-once")
        assert outcome.status_code == 200
        assert outcome.json()["status"] == "COMPLETED"
        assert client.get("/v1/jobs/" + job["job_id"]).json()["status"] == "COMPLETED"
        report = client.get("/v1/reports/" + job["report_id"]).json()
        assert report["status"] == "COMPLETED"
        assert report["result"]["report"]["summary"]
        assert client.post("/v1/worker/run-once").json()["status"] == "idle"
        assert client.get("/v1/jobs/" + str(uuid4())).status_code == 404
        assert client.post("/v1/reports", json={"type": "daily", "date": "1999-01-01"}).json()["error"] == "no_report_input"
        with Worker(settings, provider=provider):
            assert client.post("/v1/worker/run-once").status_code == 409
        collected = client.post("/v1/collect", json={})
        assert collected.status_code == 200
        assert collected.json()["database_registration"]["status"] == "synced"


def test_readonly_website_queries_filter_page_and_preserve_versions(pg_setup):
    from fastapi.testclient import TestClient

    from aiops.api import create_app
    from aiops.storage import views

    settings, service, config = pg_setup
    seed(service, day="2020-01-01")
    first = submit(settings, "daily", "2020-01-01", config=config, interval_minutes=1440)
    with Worker(settings, provider=FakeProvider()) as worker:
        worker.once()
    seed(service, day="2020-01-02", suffix="two")
    seed(service, day="2020-01-01", suffix="revision-two")
    with TestClient(create_app(settings, token="key", sources_config=config)) as client:
        client.headers["X-AIOps-Key"] = "key"
        latest = client.get("/v1/reports").json()
        assert latest["total"] == 2
        assert latest["items"][0]["period"]["start"] == "2020-01-02"
        assert latest["items"][1]["revision"] == 2
        history = client.get("/v1/reports?history=true&page_size=1&page=2").json()
        assert history["total"] == 3 and len(history["items"]) == 1
        filtered = client.get("/v1/reports?history=true&severity=WARNING&status=COMPLETED").json()
        assert filtered["total"] == 1
        assert client.get("/v1/reports?start=2020-01-02&end=2020-01-02").json()["total"] == 1
        assert client.get("/v1/reports?page=100").json()["total"] == 2
        assert client.get("/v1/reports?start=2020-01-03&end=2020-01-01").status_code == 422
        assert client.get("/v1/reports?page_size=101").status_code == 422
        assert client.get("/v1/reports?type=invalid").status_code == 422
        detail = client.get("/v1/reports/" + first["report_id"]).json()
        assert detail["result"]["report"]["summary"]
        assert detail["evidence"]
        assert "input_json" not in detail
        assert client.get("/v1/reports/not-existing").status_code == 404
        assert client.get("/v1/jobs?status=COMPLETED").json()["total"] == 1
        assert client.get("/v1/collections").json()["total"] == 3
    # Queries use a read-only session: an accidental write cannot succeed.
    with views.connection(settings) as db:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            db.execute("DELETE FROM public.aiops_analysis_jobs")
    assert views.reports(settings, history=True)["total"] == 3


def test_daily_specialist_sections_survive_worker_storage_api_and_weekly_summary(pg_setup):
    from fastapi.testclient import TestClient

    from aiops.api import create_app
    from aiops.providers.base import AnalysisSection, Finding
    from aiops.reporting.service import brief
    from aiops.storage import views

    settings, service, config = pg_setup
    seed(service)

    class SpecialistProvider(FakeProvider):
        def analyze(self, request):
            result = super().analyze(request)
            source = json.loads(request.snapshot)
            result.report.incident_analysis = AnalysisSection(
                status="ISSUES_OBSERVED", summary="오류는 관측됐지만 영향 범위는 확인되지 않았습니다.",
                findings=[Finding(issue="FastAPI 오류 관측", hypothesis="원인 확정 불가",
                    evidence_ids=[source["events"][0]["event_id"]], recommended_checks=["운영자 검토용: 같은 시각 DB 로그 확인"])],
                limitations=["요청 영향 자료 없음"],
            )
            return result

    job = submit(settings, "daily", "2020-01-01", config=config, interval_minutes=1440)
    with Worker(settings, provider=SpecialistProvider()) as worker:
        assert worker.once()["status"] == "COMPLETED"
    with TestClient(create_app(settings, token="key", sources_config=config)) as client:
        response = client.get("/v1/reports/" + job["report_id"], headers={"X-AIOps-Key": "key"})
        assert response.status_code == 200
        report = response.json()["result"]["report"]
        assert report["incident_analysis"]["status"] == "ISSUES_OBSERVED"
        assert report["performance_analysis"]["status"] == "INSUFFICIENT_DATA"
    store = PostgresReportStore(settings.data_dir / "reports", settings)
    try:
        child = brief(store.row(job["report_id"]))
        assert child["specialist_analysis"]["incident_analysis"]["summary"]
    finally:
        store.close()
    assert views.reports(settings)["total"] == 1


def test_streaming_worker_preserves_auth_lock_validation_and_final_status(pg_setup):
    from fastapi.testclient import TestClient

    from aiops.api import create_app

    settings, service, config = pg_setup
    seed(service)
    job = submit(settings, "daily", "2020-01-01", config=config, interval_minutes=1440)

    class StreamingProvider(FakeProvider):
        def analyze_stream(self, request, emit, *, cancel=None):
            emit({"event": "codex.message", "message": "공개 메시지 private-param-key"})
            result = self.analyze(request)
            result.report.summary = "완료 요약 private-param-key"
            return result

    provider = StreamingProvider()
    with TestClient(create_app(settings, token="private-param-key", sources_config=config, provider=provider)) as client:
        assert client.post("/v1/worker/run-once/stream").status_code == 401
        client.headers["X-AIOps-Key"] = "private-param-key"
        with Worker(settings):
            assert client.post("/v1/worker/run-once/stream").status_code == 409
        response = client.post("/v1/worker/run-once/stream")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["x-accel-buffering"] == "no"
        assert "private-param-key" not in response.text
        frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        assert frames[-1]["event"] == "worker.finished"
        assert frames[-1]["job"]["status"] == "COMPLETED"
        assert frames[-1]["job"]["job_id"] == job["job_id"]
        assert any(frame["event"] == "codex.message" for frame in frames)
        assert any(frame["event"] == "worker.report" for frame in frames)
        assert [frame["sequence"] for frame in frames] == sorted(frame["sequence"] for frame in frames)
        assert len(provider.calls) == 1
        assert client.get("/v1/jobs/" + job["job_id"]).json()["status"] == "COMPLETED"
        idle = client.post("/v1/worker/run-once/stream")
        assert '"status": "idle"' in idle.text


@pytest.mark.parametrize("kind,expected", [(ErrorKind.AUTH, "FAILED"), (ErrorKind.NETWORK, "PENDING")])
def test_streamed_model_failure_is_not_reported_as_success(pg_setup, kind, expected):
    from fastapi.testclient import TestClient

    from aiops.api import create_app

    settings, service, config = pg_setup
    seed(service)
    job = submit(settings, "daily", "2020-01-01", config=config, interval_minutes=1440)

    class FailedProvider:
        def analyze_stream(self, request, emit, *, cancel=None):
            raise ProviderError(kind)

    with TestClient(create_app(settings, token="key", sources_config=config, provider=FailedProvider())) as client:
        response = client.post("/v1/worker/run-once/stream", headers={"X-AIOps-Key": "key"})
        frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        assert frames[-1]["event"] == "worker.finished"
        assert frames[-1]["job"]["status"] == expected
        assert frames[-1]["job"]["error"] == kind.value
        assert frames[-1]["job"]["job_id"] == job["job_id"]


def test_live_stream_emits_before_completion_and_disconnect_requeues_job(pg_setup, tmp_path, monkeypatch):
    import socket
    import sys
    import threading
    import time
    from dataclasses import replace

    import httpx
    import uvicorn

    from aiops.api import create_app

    monkeypatch.setattr("aiops.streaming.HEARTBEAT_SECONDS", 0.1)

    settings, service, config = pg_setup
    pid_file = tmp_path / "fake-codex.pid"
    fake = tmp_path / "fake-codex"
    fake.write_text(f'''#!{sys.executable}
import json,os,time
from pathlib import Path
Path({str(pid_file)!r}).write_text(str(os.getpid()))
print(json.dumps({{"type":"thread.started","thread_id":"fake-thread"}}),flush=True)
print(json.dumps({{"type":"turn.started"}}),flush=True)
print(json.dumps({{"type":"item.completed","item":{{"type":"agent_message","text":"public progress before completion"}}}}),flush=True)
time.sleep(30)
''')
    fake.chmod(0o755)
    settings = replace(settings, codex_bin=str(fake), timeout=15)
    service.settings = settings
    seed(service)
    job = submit(settings, "daily", "2020-01-01", config=config, interval_minutes=1440)
    app = create_app(settings, token="key", sources_config=config)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    listener.listen()
    server = uvicorn.Server(uvicorn.Config(app, log_level="critical"))
    thread = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
    thread.start()
    queue = JobQueue(settings)
    try:
        deadline = time.monotonic() + 5
        while not server.started and time.monotonic() < deadline:
            time.sleep(.02)
        assert server.started
        url = f"http://127.0.0.1:{port}/v1/worker/run-once/stream"
        started = time.monotonic()
        with httpx.stream("POST", url, headers={"X-AIOps-Key": "key"}, timeout=5) as response:
            assert response.status_code == 200
            lines = response.iter_lines()
            for line in lines:
                if line.startswith("data: ") and json.loads(line[6:]).get("event") == "codex.message":
                    break
            else:
                pytest.fail("No public progress was streamed before completion")
            assert time.monotonic() - started < 5
            for line in lines:
                if line.startswith("data: ") and json.loads(line[6:]).get("event") == "heartbeat":
                    heartbeat = json.loads(line[6:])
                    assert heartbeat["job_id"] == job["job_id"]
                    break
            else:
                pytest.fail("No keepalive heartbeat")
            assert queue.list()[0]["status"] == "RUNNING"
            assert httpx.post(url, headers={"X-AIOps-Key": "key"}).status_code == 409
        # Closing the real HTTP stream must cancel the CLI and persist retry state.
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            row = queue.list()[0]
            if row["status"] == "PENDING" and row["error"] == "interrupted":
                break
            time.sleep(.05)
        assert row["job_id"] == job["job_id"]
        assert row["status"] == "PENDING" and row["error"] == "interrupted"
        assert row["attempt_count"] == 1
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)
    finally:
        queue.close()
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
        assert not thread.is_alive()


def test_daily_investigation_queue_api_and_parent_preservation(pg_setup):
    from fastapi.testclient import TestClient
    from test_investigation import GuideProvider
    from aiops.api import create_app
    from aiops.investigation.service import run_once
    from aiops.investigation.store import InvestigationStore
    from aiops.storage import views

    settings, service, config = pg_setup
    parent = seed(service)
    queue = JobQueue(settings)
    queue.enqueue(parent['report_id'])
    queue.close()
    with Worker(settings, provider=FakeProvider()) as worker:
        assert worker.once()['status'] == 'COMPLETED'
    provider = GuideProvider()
    client = TestClient(create_app(settings,token='secret',sources_config=config,investigation_provider=provider))
    headers={'X-AIOps-Key':'secret'}
    payload={'report_id':parent['report_id']}
    first = client.post('/v1/investigations',headers=headers,json=payload)
    assert first.status_code == 202
    job = first.json()
    assert client.post('/v1/investigations',headers=headers,json=payload).json()['job_id'] == job['job_id']
    result = run_once(settings,config,investigation_id=job['investigation_id'],provider=provider,
                      probes=lambda *args: [{'observation_id':'obs-1','probe':'system_metrics','data':{},'started_at':'2026-10-30T00:00:00Z'}])
    assert result['status'] == 'COMPLETED'
    assert run_once(settings,config,investigation_id=job['investigation_id'],provider=provider)['status'] == 'idle'
    detail = client.get('/v1/investigations/'+job['investigation_id'],headers=headers).json()
    assert detail['result']['report']['automatic_changes_performed'] is False
    assert detail['input']['report_id'] == parent['report_id']
    report = views.report_detail(settings,parent['report_id'])
    assert report['status'] == 'COMPLETED'
    assert report['investigations'][0]['status'] == 'COMPLETED'
    assert len(provider.requests) == 1
    follow = client.post('/v1/investigations',headers=headers,json={**payload,'request_key':'next-observation'}).json()
    assert follow['job_id'] != job['job_id']
    actual = client.post('/v1/investigations/worker/run-once',headers=headers,
                         json={'investigation_id':follow['investigation_id']})
    assert actual.status_code == 200 and actual.json()['status'] == 'COMPLETED'
    assert len(provider.requests) == 2
    assert client.post('/v1/investigations',headers=headers,json={'report_id':'daily-2099-01-01-v0001'}).status_code == 422
    assert client.get('/v1/investigations/'+str(uuid4()),headers=headers).status_code == 404


def test_investigation_failure_retry_fencing_and_shared_worker_lock(pg_setup):
    from test_investigation import GuideProvider, guide
    from aiops.investigation.service import run_once
    from aiops.investigation.store import InvestigationStore
    from aiops.storage.postgres import WORKER_LOCK

    settings, service, config = pg_setup
    parent=seed(service)
    queue=JobQueue(settings)
    queue.enqueue(parent['report_id'])
    queue.close()
    store=InvestigationStore(settings)
    with pytest.raises(ValueError):
        store.enqueue(parent['report_id'],'before-complete',None)
    with Worker(settings,provider=FakeProvider()) as worker:
        worker.once()
    job=store.enqueue(parent['report_id'],'default',None)
    with advisory_lock(settings, WORKER_LOCK):
        with pytest.raises(ProviderError) as error:
            run_once(settings,config,provider=GuideProvider())
        assert error.value.kind == ErrorKind.BUSY
    owner=uuid4()
    claimed=store.claim(owner)
    assert store.finish(claimed,uuid4(),result=guide(parent['report_id']).model_dump()) is None
    failed=store.finish(claimed,owner,error='network')
    assert failed['status'] == 'PENDING'
    store.db.execute('UPDATE public.aiops_investigations SET available_at=now()')
    new=store.claim(uuid4())
    store.recover()
    assert store.get(job['job_id'])['status'] == 'PENDING'
    store.db.execute('UPDATE public.aiops_investigations SET available_at=now()')
    new=store.claim(owner)
    terminal=store.finish(new,owner,error='authentication')
    assert terminal['status'] == 'FAILED'
    assert store.parent(parent['report_id'])['status'] == 'COMPLETED'
    attempts=store.db.execute('SELECT count(*) AS count FROM public.aiops_investigation_attempts').fetchone()
    assert attempts['count']==3
    store.close()


def test_weekly_uses_completed_investigation_and_invalidates_when_changed(pg_setup):
    from test_investigation import GuideProvider
    from aiops.investigation.service import run_once
    from aiops.investigation.store import InvestigationStore

    settings,service,config=pg_setup
    parent=seed(service,day='2020-01-01')
    queue=JobQueue(settings);queue.enqueue(parent['report_id']);queue.close()
    with Worker(settings,provider=FakeProvider()) as worker:worker.once()
    first=service.execute('weekly','2020-01-01')
    store=InvestigationStore(settings)
    job=store.enqueue(parent['report_id'],'default',None)
    assert run_once(settings,config,provider=GuideProvider(),probes=lambda *args:[])['status']=='COMPLETED'
    assert not service.is_current(first['report_id'])
    second=service.execute('weekly','2020-01-01')
    assert second['report_id'] != first['report_id']
    snapshot=json.loads(Path(second['input']).read_text())
    assert snapshot['daily_reports'][0]['investigation']['investigation_id']==job['job_id']
    assert service.is_current(second['report_id'])
    # Monthly also consumes saved summaries; it never calls the probe collector.
    monthly=service.execute('monthly','2020-01-01')
    assert json.loads(Path(monthly['input']).read_text())['daily_reports'][0]['investigation']['investigation_id']==job['job_id']
    store.close()


def test_postgres_probe_uses_read_only_transaction_and_no_query_text(pg_setup):
    from aiops.investigation.probes import postgres_statistics
    settings,_,_=pg_setup
    result=postgres_statistics(settings)
    assert 'Configured AIOps database only' in result['scope']
    assert 'database' in result and 'locks' in result
    assert 'query' not in json.dumps(result,default=str)


def test_investigation_busy_and_invalid_output_do_not_change_daily(pg_setup):
    from test_investigation import GuideProvider, guide
    from aiops.investigation.service import run_once
    from aiops.investigation.store import InvestigationStore

    settings,service,config=pg_setup
    parent=seed(service)
    queue=JobQueue(settings);queue.enqueue(parent['report_id']);queue.close()
    with Worker(settings,provider=FakeProvider()) as worker:worker.once()
    store=InvestigationStore(settings)
    job=store.enqueue(parent['report_id'],'default',None)
    class Busy(GuideProvider):
        def analyze(self,request):raise ProviderError(ErrorKind.BUSY)
    result=run_once(settings,config,provider=Busy(),probes=lambda *args:[])
    assert result['status']=='PENDING' and result['attempt_count']==0
    assert store.db.execute('SELECT count(*) AS count FROM public.aiops_investigation_attempts').fetchone()['count']==0
    store.db.execute('UPDATE public.aiops_investigations SET available_at=now()')
    class Bad(GuideProvider):
        def analyze(self,request):return guide('unknown-evidence')
    result=run_once(settings,config,provider=Bad(),probes=lambda *args:[])
    assert result['status']=='FAILED' and result['error']=='invalid_output'
    assert store.get(job['job_id'])['result'] is None
    assert store.parent(parent['report_id'])['status']=='COMPLETED'
    store.close()


def test_planned_probes_are_executed_and_audited_before_handoff(pg_setup,monkeypatch):
    from test_investigation import GuideProvider, empty_plan
    from aiops.investigation.service import run_once
    from aiops.investigation.store import InvestigationStore

    settings,service,config=pg_setup
    parent=seed(service)
    queue=JobQueue(settings);queue.enqueue(parent['report_id']);queue.close()
    with Worker(settings,provider=FakeProvider()) as worker:worker.once()
    store=InvestigationStore(settings)
    job=store.enqueue(parent['report_id'],'default',None)
    calls=[]
    class Provider(GuideProvider):
        def plan(self,request):
            self.planning_input=json.loads(request.snapshot)
            calls.append('plan')
            return empty_plan([{'tool':'historical_logs','target':'fastapi','anchor':None,'reason':'과거 원인 확인'}])
        def analyze(self,request):
            snapshot=json.loads(request.snapshot)
            assert snapshot['stage']=='operator_handoff'
            assert snapshot['probe_execution'][0]['status']=='observed'
            assert snapshot['observations'][0]['observation_id']=='extra-1'
            calls.append('handoff')
            result=super().analyze(request)
            result.report.findings[0].evidence_ids.append('extra-1')
            return result
    def dispatch(*args):
        calls.append('probe')
        return {'events':[], 'scope':'test'}
    monkeypatch.setattr('aiops.investigation.tools.dispatch',dispatch)
    provider=Provider()
    outcome=run_once(settings,config,provider=provider,probes=lambda *args:[])
    assert outcome['status']=='COMPLETED' and calls==['plan','probe','handoff']
    detail=store.get(job['job_id'])
    assert detail['input']['planning_run']['job_id']=='plan-test'
    assert detail['input']['investigation_plan']['requests'][0]['target']=='fastapi'
    assert detail['result']['report']['operator_handoff']['first_actions']
    attempts=store.db.execute('SELECT input_json FROM public.aiops_investigation_attempts').fetchone()
    assert attempts['input_json']['probe_execution'][0]['probe']=='historical_logs'
    store.close()


def test_invalid_plan_executes_no_requested_probe_or_final_model(pg_setup,monkeypatch):
    from test_investigation import GuideProvider, empty_plan
    from aiops.investigation.service import run_once
    from aiops.investigation.store import InvestigationStore
    settings,service,config=pg_setup
    parent=seed(service)
    queue=JobQueue(settings);queue.enqueue(parent['report_id']);queue.close()
    with Worker(settings,provider=FakeProvider()) as worker:worker.once()
    store=InvestigationStore(settings);store.enqueue(parent['report_id'],'default',None)
    def no_dispatch(*args):raise AssertionError('invalid plan must never execute')
    monkeypatch.setattr('aiops.investigation.tools.dispatch',no_dispatch)
    class Invalid(GuideProvider):
        def plan(self,request):return empty_plan([
            {'tool':'historical_logs','target':'fastapi','anchor':None,'reason':'valid first'},
            {'tool':'recent_logs','target':'/etc/passwd','anchor':None,'reason':'invalid second'}])
        def analyze(self,request):raise AssertionError('invalid plan must not reach handoff')
    result=run_once(settings,config,provider=Invalid(),probes=lambda *args:[])
    assert result['status']=='FAILED' and result['error']=='invalid_output'
    assert store.parent(parent['report_id'])['status']=='COMPLETED'
    store.close()


def test_automatic_investigation_uses_two_isolated_codex_calls(pg_setup,monkeypatch):
    import sys
    from dataclasses import replace
    from test_investigation import guide,empty_plan
    from aiops.investigation.service import run_once
    from aiops.investigation.store import InvestigationStore
    settings,service,config=pg_setup
    parent=seed(service)
    queue=JobQueue(settings);queue.enqueue(parent['report_id']);queue.close()
    with Worker(settings,provider=FakeProvider()) as worker:worker.once()
    store=InvestigationStore(settings);job=store.enqueue(parent['report_id'],'default',None)
    calls=[]
    def fake_run(command,**kwargs):
        schema=json.loads(Path(command[command.index('--output-schema')+1]).read_text())
        assert command[command.index('--sandbox')+1]=='read-only'
        assert 'AIOPS_DATABASE_URL' not in kwargs['env'] and 'PGPASSWORD' not in kwargs['env']
        if 'requests' in schema['properties']:
            assert schema['$defs']['ProbeRequest']['required']==['tool','target','anchor','identifiers','search_terms','reason']
            payload=empty_plan().report.model_dump_json()
            calls.append('plan')
        else:
            assert 'operator_handoff' in schema['required']
            payload=guide(parent['report_id']).report.model_dump_json()
            calls.append('handoff')
        return 0,'\n'.join(json.dumps(e) for e in [
            {'type':'thread.started','thread_id':'fake-'+calls[-1]},
            {'type':'item.completed','item':{'type':'agent_message','text':payload}},
            {'type':'turn.completed'}]),''
    monkeypatch.setattr('aiops.providers.codex.run',fake_run)
    result=run_once(replace(settings,codex_bin=sys.executable),config,probes=lambda *args:[])
    assert result['status']=='COMPLETED' and calls==['plan','handoff']
    stored=store.get(job['job_id'])
    assert stored['input']['planning_run']['thread_id']=='fake-plan'
    assert stored['result']['thread_id']=='fake-handoff'
    store.close()


def test_investigation_idempotency_is_scoped_to_policy_version(pg_setup,monkeypatch):
    from aiops.investigation.store import InvestigationStore
    settings,service,_=pg_setup
    parent=seed(service)
    queue=JobQueue(settings);queue.enqueue(parent['report_id']);queue.close()
    with Worker(settings,provider=FakeProvider()) as worker:worker.once()
    store=InvestigationStore(settings)
    old=store.enqueue(parent['report_id'],'default',None)
    assert store.enqueue(parent['report_id'],'default',None)['job_id']==old['job_id']
    monkeypatch.setattr('aiops.investigation.store.POLICY_HASH','f'*64)
    new=store.enqueue(parent['report_id'],'default',None)
    assert new['job_id']!=old['job_id']
    assert store.get(old['job_id'])['status']=='PENDING'
    assert store.enqueue(parent['report_id'],'default',None)['job_id']==new['job_id']
    store.close()


def test_health_probe_utc_boundaries_seconds_percentiles_and_nulls(pg_setup):
    from dataclasses import replace
    from aiops.reporting.health_metrics import scheduled_health_metrics
    from aiops.reporting.periods import for_period
    settings,_,_=pg_setup
    with psycopg.connect(settings.database_url,autocommit=True) as db:
        db.execute('CREATE TABLE public.response_time(id serial primary key,service_name text,response_ms numeric,checked_time timestamptz)')
        for name,value,stamp in [('FastAPI',.04,'2026-10-31T14:59:59Z'),('FastAPI',.1,'2026-10-31T15:00:00Z'),
            ('FastAPI',.3,'2026-11-01T14:59:59Z'),('FastAPI',None,'2026-11-01T00:00:00Z'),
            ('FastAPI',9,'2026-11-01T15:00:00Z'),('Next.js',.2,'2026-11-01T12:00:00+09:00')]:
            db.execute('INSERT INTO public.response_time(service_name,response_ms,checked_time) VALUES (%s,%s,%s)',(name,value,stamp))
    period=for_period('daily','2026-11-01',now=datetime(2026,11,2,tzinfo=SEOUL))
    summary=scheduled_health_metrics(replace(settings,metrics_database_url=settings.database_url),period)
    assert summary['status']=='observed'
    api=summary['services'][0]['current']
    assert api['samples']==2 and api['mean_ms']==200 and api['max_ms']==300
    assert api['p95_ms']==pytest.approx(290) and api['p99_ms']==pytest.approx(298)
    assert api['failed_measurements']==1 and api['missing_slots']==285
    assert summary['services'][0]['previous_day']['mean_ms']==40
    assert summary['services'][1]['current']['mean_ms']==200


def test_health_metrics_refuse_naive_timestamp_without_guessing_timezone(pg_setup):
    from dataclasses import replace
    from aiops.reporting.health_metrics import scheduled_health_metrics
    from aiops.reporting.periods import for_period
    settings,_,_=pg_setup
    with psycopg.connect(settings.database_url,autocommit=True) as db:
        db.execute('CREATE TABLE public.response_time(service_name text,response_ms numeric,checked_time timestamp)')
    period=for_period('daily','2026-11-01',now=datetime(2026,11,2,tzinfo=SEOUL))
    assert scheduled_health_metrics(replace(settings,metrics_database_url=settings.database_url),period)['status']=='unavailable'


def test_health_metrics_are_attached_to_daily_and_exposed_as_evidence(pg_setup):
    from dataclasses import replace
    from aiops.storage.views import report_detail
    settings,service,config=pg_setup
    with psycopg.connect(settings.database_url,autocommit=True) as db:
        db.execute('CREATE TABLE public.response_time(service_name text,response_ms numeric,checked_time timestamptz)')
        db.execute("INSERT INTO public.response_time VALUES ('FastAPI',.04,'2020-01-01T10:00:00+09:00')")
    configured=replace(settings,metrics_database_url=settings.database_url)
    source=ReportingService(configured,sources_config=config)
    prepared=seed(source)
    snapshot=json.loads(Path(prepared['input']).read_text())
    assert snapshot['scheduled_health_probes']['services'][0]['current']['mean_ms']==40
    assert snapshot['scheduled_health_probes']['services'][0]['hourly_kst'][0]['hour']==10
    assert any(m['name']=='scheduled_health_response_time' for m in snapshot['metrics'])
    detail=report_detail(configured,prepared['report_id'])
    assert detail['scheduled_health_probes']['status']=='observed'
    assert 'health-probe-fastapi-2020-01-01' in detail['evidence']
    # A late measurement creates a new version on explicit preparation.
    with psycopg.connect(settings.database_url,autocommit=True) as db:
        db.execute("INSERT INTO public.response_time VALUES ('FastAPI',.08,'2020-01-01T10:05:00+09:00')")
    again=source.execute('daily','2020-01-01')
    assert again['report_id']!=prepared['report_id']


def test_evaluation_history_validation_and_conflict(pg_setup):
    from aiops.storage.evaluations import EvaluationInput, read_evaluations, save_evaluation
    settings, service, _ = pg_setup
    report_id = seed(service)['report_id']
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute("UPDATE public.aiops_report_versions SET status='COMPLETED', result_json=%s WHERE report_id=%s",
                     (psycopg.types.json.Jsonb({'report': {'findings': [{'issue': 'failure', 'hypothesis': 'network'}]}}), report_id))
    data = read_evaluations(settings, report_id)
    assert data['items'][0]['latest'] is None
    body = EvaluationInput(finding_key='report:findings:0', expected_revision=0,
                           verdict='unconfirmed', reviewer='operator', actual_result='not yet confirmed')
    first = save_evaluation(settings, report_id, body)
    assert first['revision'] == 1
    assert first['finding_snapshot']['issue'] == 'failure'
    with pytest.raises(FileExistsError):
        save_evaluation(settings, report_id, body)
    with pytest.raises(LookupError):
        save_evaluation(settings, report_id, body.model_copy(update={'finding_key': 'report:findings:999'}))
    second = save_evaluation(settings, report_id, body.model_copy(update={
        'expected_revision': 1, 'verdict': 'correct', 'actual_result': 'confirmed', 'evidence': 'task retry succeeded'}))
    assert second['revision'] == 2
    item = read_evaluations(settings, report_id)['items'][0]
    assert item['latest']['verdict'] == 'correct'
    assert [row['verdict'] for row in item['history']] == ['correct', 'unconfirmed']
    assert item['history'][1]['actual_result'] == 'not yet confirmed'
    with pytest.raises(LookupError):
        read_evaluations(settings, 'missing')


def test_weekly_monthly_pin_latest_evaluations_and_revise_on_edits(pg_setup, monkeypatch):
    from aiops.storage.evaluations import EvaluationInput, save_evaluation
    from aiops.storage import views
    from psycopg.types.json import Jsonb
    settings, service, _ = pg_setup
    parent = seed(service)
    queue = JobQueue(settings)
    queue.enqueue(parent['report_id'])
    queue.close()
    with Worker(settings, provider=FakeProvider()) as worker:
        worker.once()
    with psycopg.connect(settings.database_url, autocommit=True) as db:
        result = db.execute('SELECT result_json FROM public.aiops_report_versions WHERE report_id=%s',
                            (parent['report_id'],)).fetchone()[0]
        result['report']['findings'] = [
            {'issue': f'issue-{i}', 'hypothesis': 'network', 'recommended_checks': [], 'evidence_ids': []}
            for i in range(3)]
        db.execute('UPDATE public.aiops_report_versions SET result_json=%s WHERE report_id=%s',
                   (Jsonb(result), parent['report_id']))
    empty = service.execute('weekly', '2019-12-30')
    empty_snapshot = json.loads(Path(empty['input']).read_text())['operator_evaluations']
    assert empty_snapshot['status'] == 'no_evaluations'
    assert empty_snapshot['total_findings'] == 3
    monkeypatch.setenv('TEST_PASSWORD', 'private-evaluation-secret')
    body = EvaluationInput(finding_key='report:findings:0', expected_revision=0,
                           verdict='unconfirmed', reviewer='operator', actual_result='private-evaluation-secret')
    save_evaluation(settings, parent['report_id'], body)
    first = service.execute('weekly', '2019-12-30')
    first_source = json.loads(Path(first['input']).read_text())
    value = first_source['operator_evaluations']
    assert value['evaluated_findings'] == 1
    assert value['unevaluated_findings'] == 2
    assert value['evaluation_coverage_percent'] == 33.33
    assert value['verdict_counts']['unconfirmed'] == 1
    assert value['verdict_counts']['incorrect'] == 0
    assert value['confirmed_findings'] == 0
    assert 'private-evaluation-secret' not in json.dumps(value)
    assert service.execute('weekly', '2019-12-30')['reused'] is True
    save_evaluation(settings, parent['report_id'], body.model_copy(update={
        'expected_revision': 1, 'verdict': 'correct', 'actual_result': 'retry succeeded', 'usefulness': 'helpful'}))
    assert service.is_current(first['report_id']) is False
    second = service.execute('weekly', '2019-12-30')
    assert second['revision'] == first['revision'] + 1
    value = json.loads(Path(second['input']).read_text())['operator_evaluations']
    assert value['verdict_counts']['correct'] == 1
    assert value['verdict_counts']['unconfirmed'] == 0
    assert value['items'][0]['revision'] == 2
    assert json.loads(Path(first['input']).read_text())['operator_evaluations']['items'][0]['revision'] == 1
    detail = views.report_detail(settings, second['report_id'])
    assert detail['operator_evaluations']['usefulness_counts']['helpful'] == 1
    # Complete the week so it also becomes monthly context; its labels must not be added again.
    queue = JobQueue(settings); queue.enqueue(second['report_id']); queue.close()
    with Worker(settings, provider=FakeProvider()) as worker:
        worker.once()
    month = service.execute('monthly', '2020-01-01')
    source = json.loads(Path(month['input']).read_text())
    assert len(source['weekly_context']) == 1
    assert source['operator_evaluations']['evaluated_findings'] == 1
    assert source['operator_evaluations']['total_findings'] == 3


def test_queued_weekly_job_survives_late_raw_collection(pg_setup):
    settings, service, _ = pg_setup
    daily = seed(service)
    queue = JobQueue(settings)
    queue.enqueue(daily['report_id']); queue.close()
    with Worker(settings, provider=FakeProvider()) as worker:
        assert worker.once()['status'] == 'COMPLETED'
    week = service.execute('weekly', '2019-12-30')
    queue = JobQueue(settings)
    queue.enqueue(week['report_id']); queue.close()
    stamp = datetime(2020, 1, 1, 15, tzinfo=SEOUL)
    add_batch(service, 'batch-after-weekly-submission', [stamp], collected_at=stamp)
    assert service.is_current(week['report_id']) is True
    provider = FakeProvider()
    with Worker(settings, provider=provider) as worker:
        result = worker.once()
    assert result['status'] == 'COMPLETED'
    assert len(provider.calls) == 1
    assert provider.calls[0]['daily_reports'][0]['report_id'] == daily['report_id']
    refreshed = service.execute('weekly', '2019-12-30')
    source = json.loads(Path(refreshed['input']).read_text())
    assert source['data_quality']['available_daily_reports'] == 1
    assert '2020-01-01' not in source['data_quality']['missing_dates']
    assert source['data_quality']['outdated_report_ids'] == [daily['report_id']]


def test_incident_logs_and_source_review_persist_without_human_labels(pg_setup):
    from test_investigation import guide, empty_plan
    from aiops.investigation.store import InvestigationStore
    from aiops.investigation.service import run_once
    settings, service, config = pg_setup
    parent = seed(service)
    queue = JobQueue(settings);queue.enqueue(parent['report_id']);queue.close()
    with Worker(settings, provider=FakeProvider()) as worker:
        worker.once()
    root = config.parent.resolve()
    logs = root / 'daily-logs'; logs.mkdir()
    (logs / '2020-01-01.out').write_text('2020-01-01 11:15:13 - INFO - "GET /api/user/v3/user-info" 503 - 0.06s\n')
    code = root / 'app-source';code.mkdir()
    (code / 'user.py').write_text('def verify_token():\n    raise RuntimeError("test only; never execute")\n')
    config.write_text(yaml.safe_dump({'sources': {'fastapi': {'type':'directory','path':str(logs),
        'pattern':'*.out', 'daily_filename':'%Y-%m-%d.out'}}, 'system':{'enabled':False},
        'code_sources':{'fastapi_user': {'root':str(code),'files':['user.py'],'description':'user token'}}}))
    store = InvestigationStore(settings)
    job = store.enqueue(parent['report_id'], 'incident-test', None)
    class Provider:
        def plan(self, request):
            return empty_plan([
                {'tool':'incident_logs','target':'fastapi','anchor':'2020-01-01T11:15:13+09:00',
                 'search_terms':['user-info'],'reason':'request context'},
                {'tool':'source_code','target':'fastapi_user','anchor':None,
                 'search_terms':['verify_token'],'reason':'code branch'}])
        def analyze(self, request):
            snapshot = json.loads(request.snapshot)
            observations = snapshot['observations']
            assert observations[0]['probe'] == 'incident_logs'
            assert observations[0]['data']['events'][0]['http_status'] == 503
            assert observations[1]['probe'] == 'source_code'
            assert observations[1]['data']['deployment_match'] == 'unverified'
            assert 'def verify_token' in observations[1]['data']['text']
            result = guide(parent['report_id'])
            result.report.findings[0].evidence_ids = ['extra-1', 'extra-2']
            result.report.findings[0].automatic_review.status = 'hypothesis_only'
            return result
    try:
        assert run_once(settings, config, provider=Provider(), probes=lambda *args:[])['status'] == 'COMPLETED'
        saved = store.get(job['investigation_id'])
        assert saved['result']['report']['findings'][0]['automatic_review']['status'] == 'hypothesis_only'
        assert saved['input']['probe_execution'][0]['probe'] == 'incident_logs'
        assert store.db.execute('SELECT count(*) AS n FROM public.aiops_finding_evaluations').fetchone()['n'] == 0
    finally:
        store.close()
