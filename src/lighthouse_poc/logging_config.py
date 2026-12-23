"""Minimal structured JSON logging for Databricks driver logs."""

import json
import logging
from datetime import datetime, timezone


class JsonFormatter(logging.Formatter):
    """Format standard records and approved diagnostic context as JSON."""

    FIELDS = (
        "case_id",
        "trace_id",
        "run_id",
        "prompt_name",
        "prompt_version",
        "model_service",
        "model_key",  # a catalog key (medium, alt-qwen-next); never a person or text
        "register_id",  # an entry of the model register (rg-...); never a person or text
        "judge_model",
        "dataset_version",
        "application_version",
        "duration_ms",
        "error_type",
        "error_category",
        "kpi_name",
        "kpi_value",
        "environment",
        "gateway",
        "model_alias",
        "gateway_route",
        "served_model",
        "correlation_id",
        "prompt_tokens",
        "completion_tokens",
        "judge_model_uri",
        "judge_base_url",
        "reason",  # a sentence the code builds (revisions, the fix); never user data
        # access control (ADR-028): ids and labels only, never e-mail or tokens
        "principal_id",
        "org_id",
        "agent_id",
        "permission",
        "access_rule",
        "access_mode",
        "access_outcome",
        # request timing (PF0): the route template, counts and milliseconds; never a path with IDs, a cookie or SQL text
        "request_id",
        "route",
        "method",
        "status",
        "ttfb_ms",
        "total_ms",
        "access_ms",
        "sql_statements",
        "sql_ms",
        "cache_hits",
        "cache_misses",
        "cache_evicted",
        "cache_evict_reasons",
    )

    def format(self, record):
        event = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in self.FIELDS:
            if hasattr(record, field):
                event[field] = getattr(record, field)
        if record.exc_info:
            event["exception"] = self.formatException(record.exc_info)
        return json.dumps(event, ensure_ascii=False, default=str)


def configure_logging(level=logging.INFO):
    logger = logging.getLogger("lighthouse_poc")
    logger.setLevel(level)
    if not any(
        isinstance(h.formatter, JsonFormatter) for h in logger.handlers
    ):  # other handlers (request capture) do not print
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
    logger.propagate = False
    return logger
