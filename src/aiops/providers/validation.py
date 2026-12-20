"""Diagnostics and bounded regeneration for rejected model output."""

import json
import logging
import tempfile
import time
from pathlib import Path

from aiops.providers.base import AnalysisRequest, ErrorKind, ProviderError
from aiops.providers.progress import PublicProgress

logger = logging.getLogger(__name__)


def record_invalid_output(settings, detail, *, job_id, response=None, report_id=None):
    """Save only the masked final candidate, never raw CLI events or reasoning."""
    sanitizer = PublicProgress(settings, lambda event: None)
    diagnostic = {
        'job_id': sanitizer.mask_text(str(job_id)),
        'report_id': sanitizer.mask_text(str(report_id)) if report_id else None,
        'detail': sanitizer.mask_text(detail),
    }
    if response is not None:
        # Decode JSON first so JSON-escaped credentials are masked as well.
        try:
            decoded = json.loads(response)
        except (ValueError, TypeError):
            masked = sanitizer.mask_text(str(response))
        else:
            def clean(value):
                if isinstance(value, str):
                    return sanitizer.mask_text(value)
                if isinstance(value, list):
                    return [clean(item) for item in value]
                if isinstance(value, dict):
                    return {sanitizer.mask_text(key): clean(item) for key, item in value.items()}
                return value
            masked = sanitizer.mask_text(json.dumps(clean(decoded), ensure_ascii=False))
        diagnostic['response'] = masked[:300000]
        diagnostic['truncated'] = len(masked) > 300000
    try:
        directory = settings.data_dir / 'invalid-output'
        directory.mkdir(parents=True, exist_ok=True)
        # NamedTemporaryFile creates a private file (0600).
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', suffix='.json',
                                         prefix='failure-', dir=directory, delete=False) as stream:
            json.dump(diagnostic, stream, ensure_ascii=False)
            filename = Path(stream.name).name
    except OSError:
        filename = 'unavailable'
    logger.warning('Model output rejected: job=%s report=%s detail=%s diagnostic=%s',
                   diagnostic['job_id'], diagnostic['report_id'], diagnostic['detail'], filename)


def analyze_validated(settings, request, analyze, validate, *, deadline=None):
    """Generate at most twice within the original time budget."""
    deadline = deadline if deadline is not None else time.monotonic() + settings.timeout
    snapshot = json.loads(request.snapshot)
    report_id = request.report_id or snapshot.get('report_id')
    request = AnalysisRequest(request.snapshot, request.correction, report_id)
    for attempt in range(2):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ProviderError(ErrorKind.TIMEOUT)
        result = None
        try:
            result = analyze(request, remaining)
            validate(result, snapshot)
            return result
        except ProviderError as exc:
            if exc.kind != ErrorKind.OUTPUT:
                raise
            detail = PublicProgress(settings, lambda event: None).mask_text(
                exc.detail or 'Return a complete JSON report matching the supplied schema.'
            )
            if result is not None:
                record_invalid_output(settings, detail, job_id=result.job_id,
                                      report_id=report_id, response=result.report.model_dump_json())
            if attempt == 1 or time.monotonic() >= deadline:
                raise
            logger.warning('Regenerating rejected model output once: report=%s',
                           PublicProgress(settings, lambda event: None).mask_text(str(report_id)))
            request = AnalysisRequest(request.snapshot, detail, report_id)
