import fcntl
import json
import os
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from aiops.config import Settings
from aiops.data_permissions import data_directory, data_file
from aiops.process import run, run_streamed
from aiops.providers.base import (
    AnalysisRequest,
    AnalysisResult,
    ErrorKind,
    ProviderError,
    Report,
)
from aiops.providers.instructions import INSTRUCTIONS, classify
from aiops.providers.validation import record_invalid_output


@contextmanager
def execution_lock(directory):
    data_directory(directory)
    with os.fdopen(
        data_file(directory / "codex.lock", os.O_WRONLY | os.O_CREAT | os.O_APPEND), "a"
    ) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ProviderError(ErrorKind.BUSY) from None
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def executable(settings: Settings) -> str:
    path = shutil.which(settings.codex_bin)
    if path is None:
        raise ProviderError(ErrorKind.CONFIG)
    return str(os.path.realpath(path))


def doctor(settings: Settings) -> dict:
    binary = executable(settings)
    code, version, _ = run([binary, "--version"], timeout=15)
    if code:
        raise ProviderError(ErrorKind.CONFIG)
    code, _, _ = run([binary, "login", "status"], timeout=15)
    if code:
        raise ProviderError(ErrorKind.AUTH)
    return {
        "python": sys.version.split()[0],
        "codex_version": version.strip(),
        "authentication": "configured",
        "provider": "codex-cli",
        "note": "Local login status only; remote access and quota are not checked.",
    }


class CodexProvider:
    def __init__(self, settings: Settings, *, instructions=INSTRUCTIONS, report_type=Report, result_type=AnalysisResult):
        self.settings = settings
        self.instructions = instructions
        self.report_type = report_type
        self.result_type = result_type
        data_directory(settings.data_dir)

    def with_timeout(self, timeout):
        return CodexProvider(replace(self.settings, timeout=timeout),
                             instructions=self.instructions, report_type=self.report_type,
                             result_type=self.result_type)

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        return self._analyze(request)

    def analyze_stream(self, request: AnalysisRequest, emit, *, cancel=None) -> AnalysisResult:
        return self._analyze(request, emit=emit, cancel=cancel)

    def _analyze(self, request: AnalysisRequest, *, emit=None, cancel=None) -> AnalysisResult:
        if len(request.snapshot.encode("utf-8")) > self.settings.max_input_bytes:
            raise ProviderError(ErrorKind.CONFIG)
        job_id = str(uuid4())
        started = time.monotonic()
        if self.settings.database_url:
            from aiops.storage.postgres import CODEX_LOCK, advisory_lock

            gate = advisory_lock(self.settings, CODEX_LOCK)
        else:
            gate = nullcontext()
        with gate, execution_lock(self.settings.data_dir):
            status = "FAILED"
            error = None
            thread_id = None
            candidate = None
            validation_detail = None
            try:
                binary = executable(self.settings)
                # Invoke without a shell or user MCP configuration.
                # Keep auth in the user's normal Codex credential store.
                env = {
                    key: value
                    for key, value in os.environ.items()
                    if key
                    in {
                        "PATH",
                        "HOME",
                        "USER",
                        "TMPDIR",
                        "LANG",
                        "LC_ALL",
                        "CODEX_HOME",
                        "SSL_CERT_FILE",
                        "SSL_CERT_DIR",
                        "CODEX_CA_CERTIFICATE",
                        "HTTPS_PROXY",
                        "HTTP_PROXY",
                        "NO_PROXY",
                    }
                }
                with tempfile.TemporaryDirectory(
                    prefix="snapshot-", dir=self.settings.data_dir.resolve()
                ) as workspace:
                    data_directory(Path(workspace))
                    schema = os.path.join(workspace, "report.schema.json")
                    with os.fdopen(
                        data_file(Path(schema), os.O_WRONLY | os.O_CREAT | os.O_TRUNC),
                        "w",
                    ) as stream:
                        output_schema = self.report_type.model_json_schema()
                        # Require explicit nullable values on the wire, including nested plans/handoffs.
                        def explicit_schema(node):
                            if isinstance(node, dict):
                                node.pop("default", None)
                                if "properties" in node:
                                    node["required"] = list(node["properties"])
                                for value in node.values():
                                    explicit_schema(value)
                            elif isinstance(node, list):
                                for value in node:
                                    explicit_schema(value)
                        explicit_schema(output_schema)
                        json.dump(output_schema, stream)
                    command = [
                        binary,
                        "--ask-for-approval",
                        "never",
                        "exec",
                        "--ignore-user-config",
                        "--ignore-rules",
                        "--ephemeral",
                        "--sandbox",
                        "read-only",
                        "--skip-git-repo-check",
                        "--json",
                        "--config",
                        'web_search="disabled"',
                        "--config",
                        "project_doc_max_bytes=0",
                        "--output-schema",
                        schema,
                        "-",
                    ]
                    if self.settings.model:
                        command[
                            command.index("exec") + 1 : command.index("exec") + 1
                        ] = ["--model", self.settings.model]
                    options = {}
                    runner = run
                    if emit is not None:
                        from aiops.providers.progress import PublicProgress

                        progress = PublicProgress(self.settings, emit)
                        options = {"on_stdout_line": progress.line, "cancel": cancel}
                        runner = run_streamed
                    code, stdout, stderr = runner(
                        command,
                        timeout=self.settings.timeout,
                        cwd=workspace,
                        env=env,
                        stdin=self.instructions
                        + ("\nPrevious output was rejected. Regenerate the full report and correct: " + request.correction
                           if request.correction else "")
                        + "\n<untrusted_snapshot>\n"
                        + request.snapshot
                        + "\n</untrusted_snapshot>",
                        **options,
                    )
                try:
                    events = [
                        json.loads(line) for line in stdout.splitlines() if line.strip()
                    ]
                    errors = [
                        event
                        for event in events
                        if event.get("type") in ("error", "turn.failed")
                    ]
                    if code or errors:
                        raise ProviderError(classify(json.dumps(errors) + stderr))
                    if not any(
                        event.get("type") == "turn.completed" for event in events
                    ):
                        raise ProviderError(ErrorKind.OUTPUT, "Missing completed turn.")
                    messages = [
                        event["item"]["text"]
                        for event in events
                        if event.get("type") == "item.completed"
                        and event.get("item", {}).get("type") == "agent_message"
                    ]
                    thread_id = next(
                        (
                            event["thread_id"]
                            for event in events
                            if event.get("type") == "thread.started"
                        ),
                        None,
                    )
                    if not messages:
                        raise ProviderError(ErrorKind.OUTPUT, "Missing final report message.")
                    candidate = messages[-1]
                    result = self.result_type(
                        job_id=job_id,
                        provider="codex-cli",
                        model=self.settings.model,
                        thread_id=thread_id,
                        report=self.report_type.model_validate_json(candidate),
                    )
                except ValidationError as exc:
                    # Show declared field paths without allowing arbitrary model-provided keys
                    # or rejected values to enter logs or correction instructions.
                    schema = self.report_type.model_json_schema()
                    fields = set(schema.get("properties", {}))
                    for definition in schema.get("$defs", {}).values():
                        fields.update(definition.get("properties", {}))
                    errors = []
                    for error in exc.errors(include_input=False)[:20]:
                        path = ".".join(str(item) if isinstance(item, int) or item in fields
                                        else "<unknown>" for item in error["loc"])
                        errors.append(f"{path or 'report'}: {error['type']}")
                    raise ProviderError(ErrorKind.OUTPUT, "Report schema validation: " + ", ".join(errors)) from None
                except (ValueError, TypeError, KeyError, AttributeError):
                    raise ProviderError(ErrorKind.OUTPUT, "Malformed Codex JSON event or report.") from None
                thread_id = result.thread_id
                status = "COMPLETED"
                return result
            except OSError:
                error = ErrorKind.CONFIG.value
                raise ProviderError(ErrorKind.CONFIG) from None
            except ProviderError as exc:
                error = exc.kind.value
                if exc.kind == ErrorKind.OUTPUT:
                    validation_detail = exc.detail or "Codex output rejected."
                    record_invalid_output(self.settings, validation_detail, job_id=job_id,
                                          response=candidate, report_id=request.report_id)
                status = "TIMEOUT" if exc.kind == ErrorKind.TIMEOUT else "FAILED"
                raise
            finally:
                metadata = {
                    "job_id": job_id,
                    "status": status,
                    "error": error,
                    "validation_detail": validation_detail,
                    "thread_id": thread_id,
                    "provider": "codex-cli",
                    "model": self.settings.model,
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                    "duration_seconds": round(time.monotonic() - started, 3),
                }
                path = self.settings.data_dir / f"{job_id}.json"
                descriptor = data_file(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
                with os.fdopen(descriptor, "w") as stream:
                    json.dump(metadata, stream)
