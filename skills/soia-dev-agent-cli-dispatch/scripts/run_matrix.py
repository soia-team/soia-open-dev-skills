#!/usr/bin/env python3
# @created_by unknown
# @created_at unknown
# @modified_by grok 4.6
# @modified_at 2026-12-02 21:30:00
# @version 0.8.3
# @description Run resumable external AI dispatch matrices with usage, integrity evidence, and user-owned state storage.
# @changelog 0.8.3: refuse string cmd_template argv with command substitution, variable expansion, or standalone shell operators; add case prompt_file and cwd. 0.8.2: run cmd_template as argv (shlex.split / list) without shell=True. 0.8.1: drop agy from VERSION_COMMANDS and slot selftests after Owner disabled agy CLI dispatch. 0.8.0: optional account slot per case (`slot` / --slot) applies the slot's env overrides and scopes quota per slot. 0.7.0: Block quota by the real quota scope (declared bucket, else executor:model) instead of by provider, so an exhausted bucket no longer defers the same provider's other buckets.
"""Resumable, strictly-serial executor for a model/executor dispatch matrix.

Phase 1 scope: this script is built and self-tested against mock commands
only. It does not itself decide when to run real executor CLIs -- that is
a later phase. Concurrency is fixed at 1 (cases run one at a time, in the
order given) because interleaved provider CLIs make quota/downgrade
attribution ambiguous.

Usage:
    python3 run_matrix.py --cases cases.json --run-id my-run
    python3 run_matrix.py --cases cases.json --run-id my-run --manifest-dir <user-state-dir> --resume
    python3 run_matrix.py --selftest

cases.json shape (array):
    [{"case_id": "c1", "provider": "openai", "executor": "codex",
      "model": "gpt-5.6-sol", "reasoning": "medium",
      "quota_scope_key": "codex_bengalfox",
      "cmd_template": ["codex", "exec", "-m", "gpt-5.6-sol"],
      "prompt_file": "<prompt-file>",
      "cwd": "<project-path>"}, ...]

`cmd_template` is argv: a string is split with shlex (posix, comments), a
list is used as-is. The child is started without a shell. A string template
whose argv still contains command substitution (`$(`, backticks), variable
expansion (`$NAME`, `${`), or a standalone shell operator (`|`, `||`, `&&`,
`;`, `>`, `>>`, `<`, `2>&1`, ...) is recorded as failed and is not executed.
List templates are already expanded and skip that check.

`prompt_file` is optional. Its UTF-8 contents are appended as the last argv
element as-is (the script does not insert `--`). A missing or empty file
fails the case without executing.

`cwd` is optional and is the child working directory. If it is set but is
not an existing directory, the case fails without executing.

`quota_scope_key` is optional and names the live quota bucket the case bills
against (copy it from the precheck's `quota_observations[].bucket` /
`quota_scope_key`). When omitted, the scope falls back to `executor:model`.
Quota blocking is per scope -- never per provider -- so an exhausted bucket
does not defer the same provider's other buckets.

`slot` is optional and names an account slot declared in the private config
(scripts/account_slots.py, references/account-slots.md); `--slot` sets it for
cases that do not carry one, and omitting both uses the default login. The
case runs with that slot's env overrides, the manifest records only the slot
name, and a non-default slot scopes the quota key as `<key>@<slot>` because
each account has its own quota.

Manifest is written atomically to
    <state>/soia-skills/soia-dev-agent-cli-dispatch/runs/<run-id>/manifest.json
by default, or to an explicit --manifest-dir, after every single case (spec
requirement). It contains redacted status/usage/model fields only; a killed
run can be inspected and resumed without writing raw prompt or response text.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import account_slots  # noqa: E402
import catalog_lib  # noqa: E402
import estimate_cost  # noqa: E402
import resolve_storage  # noqa: E402


# ---------------------------------------------------------------------------
# Status enum and classification
# ---------------------------------------------------------------------------

ALL_STATUSES = {
    "pending",
    "running",
    "passed",
    "failed",
    "unsupported",
    "blocked_auth",
    "blocked_quota",
    "blocked_paid_api",
    # Set by the dispatcher, not by this script: route_model.py's reviewer
    # Independence Gate refused the executor/reviewer pair, so no call ran.
    "blocked_independence",
    "pending_quota",
    "timeout",
    "fallback_or_downgrade",
    "actual_model_unverified",
    "interrupted",
    "not_tested",
}

# Statuses whose outcome would not change on retry: skip these on --resume.
TERMINAL_ON_RESUME = {
    "passed",
    "unsupported",
    "blocked_paid_api",
    "fallback_or_downgrade",
    "actual_model_unverified",
}


def _terminal_count(records: list[dict]) -> int:
    """Count records whose status will not be retried by a future --resume.

    Used to compute remaining_cases: a case that merely has a record (e.g. a
    pending_quota placeholder written without ever executing) still counts
    as "remaining" work, since --resume is expected to retry it later.
    """
    return sum(1 for r in records if r.get("status") in TERMINAL_ON_RESUME)


QUOTA_RE = re.compile(r"usage limit|usage_limit|quota", re.IGNORECASE)
UNSUPPORTED_RE = re.compile(r"not supported|invalid model|unknown model", re.IGNORECASE)
CODEX_MODEL_LINE_RE = re.compile(r"^model:\s*(\S+)", re.IGNORECASE | re.MULTILINE)
CODEX_TOKENS_USED_RE = re.compile(r"tokens used", re.IGNORECASE)

# claude Model Integrity Gate (P4, 2026-07-10): only a `--output-format json`
# (or `--output-format=json`) invocation can be parsed for a verifiable model
# echo. Plain-text-mode claude output has no reliable echo and keeps falling
# back to actual_model_unverified -- see detect_actual_model() below.
CLAUDE_OUTPUT_FORMAT_JSON_RE = re.compile(
    r"--output-format[=\s]+(?:stream-)?json\b", re.IGNORECASE
)
# 2026-09-02 (CLI 2.1.257): an unknown --model value makes the CLI exit 1 and
# print this stderr marker before any model is reached. Distinct from
# UNSUPPORTED_RE's wordings, so it needs its own pattern.
CLAUDE_UNRECOGNIZED_MODEL_RE = re.compile(
    r"^.*\[claude-code:unrecognized_model\].*$", re.MULTILINE
)
# 2026-09-02 (CLI 2.1.257): every --output-format json result carried the CLI's
# own helper model in modelUsage alongside the model that served the request
# (10/10 probe calls). Mirrors providers.anthropic.auxiliary_models in
# references/model-catalog.yml; prefix-matched so a future date suffix on the
# same family still excludes. See reports/claude-model-probe-2026-09-02.md.
CLAUDE_AUXILIARY_MODEL_PREFIXES = ("claude-haiku-4-5",)
# Two decoration patterns confirmed against a live `claude` 2.1.206 CLI on
# 2026-07-10 (see reports/benchmark-2026-07-10.md for the raw payloads):
#   - no --model flag (session/account default): modelUsage key came back
#     bracketed, e.g. "claude-opus-4-8[1m]" (most likely a 1M-context-window
#     execution-mode annotation).
#   - --model <short alias> (e.g. "haiku"): modelUsage key came back dated,
#     e.g. "claude-haiku-4-5-20251001".
# --model <full catalog model_id> came back with no decoration at all.
CLAUDE_MODEL_BRACKET_SUFFIX_RE = re.compile(r"\[[^\[\]]*\]$")

VERSION_COMMANDS = {
    "codex": ["codex", "--version"],
    "claude": ["claude", "--version"],
    "gemini": ["gemini", "--version"],
    "kimi": ["kimi", "--version"],
    "opencode": ["opencode", "--version"],
    "qwen": ["qwen", "--version"],
    "pi": ["pi", "--version"],
    "deepcode": ["deepcode", "--version"],
}

DEFAULT_TIMEOUT_SECONDS = 600


def command_argv(cmd: str | Sequence[str]) -> list[str]:
    """Turn cmd_template into argv. Does not invoke a shell or expand $()/env."""
    if isinstance(cmd, str):
        argv = shlex.split(cmd, posix=True, comments=True)
    elif isinstance(cmd, (list, tuple)):
        argv = [str(part) for part in cmd]
    else:
        raise TypeError(
            f"cmd_template must be a string or a sequence of strings, got {type(cmd).__name__}"
        )
    if not argv:
        raise ValueError("cmd_template produced an empty argv")
    return argv


def command_text(cmd: str | Sequence[str]) -> str:
    """Original cmd_template text for regex / model-integrity classification."""
    if isinstance(cmd, str):
        return cmd
    return shlex.join(str(part) for part in cmd)


_SHELL_CONTROL_TOKENS = frozenset(
    {
        "|",
        "||",
        "&&",
        ";",
        "&",
        ">",
        ">>",
        "<",
        "<<",
        ">&",
        "&>",
        "<&",
        "2>&1",
        "1>&2",
        "2>",
        "2>>",
        ">&1",
        ">&2",
        "|&",
    }
)
_COMMAND_SUBST_RE = re.compile(r"\$\(|`")
_VAR_EXPAND_RE = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*|\{)")
_SHELL_REFUSAL_HINT = (
    "cmd_template is executed as argv without a shell. "
    "Put prompt file contents in prompt_file and the child working directory in cwd."
)


def string_argv_shell_reason(argv: Sequence[str]) -> str | None:
    """If a string-template argv still asks for a shell, return a failure reason."""
    for arg in argv:
        if _COMMAND_SUBST_RE.search(arg):
            return (
                "string cmd_template argv contains command substitution "
                "('$(...)' or backticks); " + _SHELL_REFUSAL_HINT
            )
        if _VAR_EXPAND_RE.search(arg):
            return (
                "string cmd_template argv contains shell variable expansion "
                "('$NAME' or '${...}'); " + _SHELL_REFUSAL_HINT
            )
        if arg in _SHELL_CONTROL_TOKENS:
            return (
                "string cmd_template argv contains a standalone shell operator "
                f"({arg!r}); " + _SHELL_REFUSAL_HINT
            )
    return None


def _fail_without_running(
    record: dict[str, Any], start: float, reason: str
) -> dict[str, Any]:
    record["completed_at"] = now_iso()
    record["duration_seconds"] = round(time.monotonic() - start, 3)
    record["status"] = "failed"
    record["notes"].append(reason)
    return record


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Token / model-echo parsing
# ---------------------------------------------------------------------------


def _pi_assistant_message_end(stdout: str) -> dict[str, Any] | None:
    """Return Pi's final structured assistant message from --mode json JSONL."""
    result = None
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        message = event.get("message") if isinstance(event, dict) else None
        if (
            event.get("type") == "message_end"
            and isinstance(message, dict)
            and message.get("role") == "assistant"
        ):
            result = message
    return result


def parse_usage(executor: str, stdout: str) -> dict[str, Any]:
    """Extract structured usage without inventing an input/output split."""
    empty = {
        "input_tokens": None,
        "cached_input_tokens": None,
        "cache_write_tokens": None,
        "output_tokens": None,
        "total_tokens": None,
        "usage_status": "unavailable",
        "usage_source": "unavailable",
        "provider_reported_cost_usd": None,
    }
    if executor == "codex":
        lines = stdout.splitlines()
        for i, line in enumerate(lines):
            if CODEX_TOKENS_USED_RE.search(line):
                for candidate in lines[i + 1 : i + 3]:
                    match = re.search(r"\d[\d,]*", candidate)
                    if match:
                        total = int(match.group(0).replace(",", ""))
                        return {
                            **empty,
                            "total_tokens": total,
                            "usage_status": "partial",
                            "usage_source": "codex_stdout_total",
                        }
        return empty
    if executor == "claude":
        try:
            payload = json.loads(stdout)
        except (json.JSONDecodeError, ValueError):
            payload = None
        if isinstance(payload, dict):
            usage = payload.get("usage")
            if isinstance(usage, dict):
                has_primary = "input_tokens" in usage or "output_tokens" in usage
                if has_primary:
                    input_t = int(usage.get("input_tokens", 0) or 0)
                    output_t = int(usage.get("output_tokens", 0) or 0)
                    cached_t = int(usage.get("cache_read_input_tokens", 0) or 0)
                    cache_write_t = int(
                        usage.get("cache_creation_input_tokens", 0) or 0
                    )
                    reported = payload.get("total_cost_usd")
                    if not isinstance(reported, (int, float)) or isinstance(
                        reported, bool
                    ):
                        reported = None
                    return {
                        "input_tokens": input_t,
                        "cached_input_tokens": cached_t,
                        "cache_write_tokens": cache_write_t,
                        "output_tokens": output_t,
                        "total_tokens": input_t + cached_t + cache_write_t + output_t,
                        "usage_status": "measured",
                        "usage_source": "claude_json_usage",
                        "provider_reported_cost_usd": reported,
                    }
        match = re.search(r"(\d[\d,]*)\s*tokens", stdout, re.IGNORECASE)
        if match:
            total = int(match.group(1).replace(",", ""))
            return {
                **empty,
                "total_tokens": total,
                "usage_status": "partial",
                "usage_source": "claude_text_total",
            }
        return empty
    if executor == "pi":
        message = _pi_assistant_message_end(stdout)
        usage = message.get("usage") if isinstance(message, dict) else None
        if isinstance(usage, dict):
            fields = {
                "input_tokens": usage.get("input"),
                "cached_input_tokens": usage.get("cacheRead"),
                "cache_write_tokens": usage.get("cacheWrite"),
                "output_tokens": usage.get("output"),
                "total_tokens": usage.get("totalTokens"),
            }
            if all(
                isinstance(value, int) and not isinstance(value, bool)
                for value in fields.values()
            ):
                cost = usage.get("cost")
                reported = cost.get("total") if isinstance(cost, dict) else None
                if not isinstance(reported, (int, float)) or isinstance(reported, bool):
                    reported = None
                return {
                    **fields,
                    "usage_status": "measured",
                    "usage_source": "pi_jsonl_message_end_usage",
                    "provider_reported_cost_usd": reported,
                }
        return empty
    # gemini/kimi/opencode/qwen: no confirmed parsing rule in Phase 1 scope.
    return empty


def parse_tokens(executor: str, stdout: str) -> int | None:
    """Backward-compatible aggregate accessor used by older callers/tests."""
    total = parse_usage(executor, stdout)["total_tokens"]
    return total if isinstance(total, int) else None


def _normalize_claude_model_id(value: str) -> str:
    """Strip decorations a real `claude --output-format json` payload attaches
    to a modelUsage key, so it can be compared against a plain catalog
    model_id/requested_model string.

    Verified directly against a live `claude` 2.1.206 CLI on 2026-07-10 (not
    guessed -- see reports/benchmark-2026-07-10.md for the raw payloads):
    a bracketed execution-mode suffix (e.g. "[1m]") and/or a trailing 8-digit
    date suffix (e.g. "-20251001") may appear depending on how --model was
    (or was not) specified; requesting the full catalog model_id directly
    came back with neither decoration.
    """
    return CLAUDE_MODEL_BRACKET_SUFFIX_RE.sub("", value.strip())


def claude_auxiliary_prefixes(catalog_data: dict | None = None) -> tuple[str, ...]:
    """Model-id prefixes that identify the CLI's own helper turns.

    Read from the catalog's providers.anthropic.auxiliary_models when a
    catalog is available (so the fact lives in one place), otherwise the
    module constant. Entries are matched by prefix after stripping any
    trailing 8-digit date suffix in the catalog value, so the dated id
    "claude-haiku-4-5-20251001" yields the prefix "claude-haiku-4-5".
    """
    if isinstance(catalog_data, dict):
        provider = (catalog_data.get("providers") or {}).get("anthropic") or {}
        listed = provider.get("auxiliary_models")
        if isinstance(listed, list) and listed:
            prefixes = tuple(
                re.sub(r"-\d{8}$", "", str(item).strip())
                for item in listed
                if isinstance(item, str) and item.strip()
            )
            if prefixes:
                return prefixes
    return CLAUDE_AUXILIARY_MODEL_PREFIXES


def _is_claude_auxiliary_model(model_id: str, prefixes: tuple[str, ...]) -> bool:
    normalized = _normalize_claude_model_id(model_id)
    return any(normalized.startswith(prefix) for prefix in prefixes)


def _claude_json_documents(stdout: str) -> list[dict]:
    """Parse claude stdout as either one JSON object or JSONL stream events.

    `--output-format json` prints a single object; `--output-format stream-json`
    prints one JSON object per line. Returning a list covers both without the
    caller having to know which mode produced the text.
    """
    text = stdout.strip()
    if not text:
        return []
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        payload = None
    if isinstance(payload, dict):
        return [payload]
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    documents: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(event, dict):
            documents.append(event)
    return documents


def detect_claude_model_evidence(
    stdout: str, prefixes: tuple[str, ...] | None = None
) -> dict[str, Any]:
    """Derive claude actual-model evidence from json or stream-json stdout.

    Returns a dict with:
      actual_model     -- the id to report, or None when it cannot be derived
      fallback_model / original_model -- set only when the stream carried a
                          type=system fallback event (2026-09-02: subtype
                          model_refusal_fallback, original_model=claude-fable-5,
                          fallback_model=claude-opus-4-8)
      evidence_source  -- which shape produced actual_model
      ambiguous_model_keys -- the non-auxiliary modelUsage keys when there was
                          not exactly one; the caller must then report
                          actual_model_unverified rather than pick one.

    Auxiliary CLI helper models are removed from modelUsage before the unique
    key is taken, because the 2026-09-02 probe found them present in 10/10
    calls -- "first key in insertion order" is no longer a valid heuristic.
    """
    if prefixes is None:
        prefixes = CLAUDE_AUXILIARY_MODEL_PREFIXES
    evidence: dict[str, Any] = {
        "actual_model": None,
        "fallback_model": None,
        "original_model": None,
        "evidence_source": None,
        "ambiguous_model_keys": [],
    }
    documents = _claude_json_documents(stdout)
    if not documents:
        return evidence

    for event in documents:
        if event.get("type") != "system":
            continue
        fallback = event.get("fallback_model")
        if isinstance(fallback, str) and fallback:
            original = event.get("original_model")
            evidence["fallback_model"] = fallback
            evidence["original_model"] = (
                original if isinstance(original, str) and original else None
            )
            evidence["actual_model"] = fallback
            evidence["evidence_source"] = "stream_system_fallback_event"
            return evidence

    for event in reversed(documents):
        model = _extract_claude_model_from_json(event, prefixes)
        if model:
            evidence["actual_model"] = model
            evidence["evidence_source"] = "model_usage_or_model_field"
            return evidence
        keys = _claude_model_usage_keys(event, prefixes)
        if keys is not None and len(keys) != 1:
            evidence["ambiguous_model_keys"] = keys
            evidence["evidence_source"] = "model_usage_ambiguous"
            return evidence

    for event in reversed(documents):
        message = event.get("message")
        if event.get("type") == "assistant" and isinstance(message, dict):
            model = message.get("model")
            if isinstance(model, str) and model:
                evidence["actual_model"] = model
                evidence["evidence_source"] = "stream_assistant_message_model"
                return evidence
    return evidence


def _claude_model_usage_keys(
    payload: Any, prefixes: tuple[str, ...]
) -> list[str] | None:
    """Candidate modelUsage keys, or None when there is no modelUsage map.

    Auxiliary CLI helper models are excluded only when the map has more than
    one key. A single-key map is returned as-is: there the one key IS the
    served model, even when it belongs to the auxiliary family (dispatching
    to claude-haiku-4-5 itself is a legitimate case and must not be turned
    into "no evidence").
    """
    if not isinstance(payload, dict):
        return None
    model_usage = payload.get("modelUsage")
    if not isinstance(model_usage, dict) or not model_usage:
        return None
    keys = [key for key in model_usage if isinstance(key, str) and key]
    if len(keys) <= 1:
        return keys
    return [key for key in keys if not _is_claude_auxiliary_model(key, prefixes)]


def _extract_claude_model_from_json(
    payload: Any, prefixes: tuple[str, ...] | None = None
) -> str | None:
    """Extract the raw actual-model identifier from a parsed claude
    --output-format json payload. Two known shapes:
      - a top-level "model" string field (defensive fallback only -- not
        observed in the live 2026-07-10 verification calls, kept in case a
        future CLI version or subcommand adds one)
      - a "modelUsage" mapping keyed by the served model id, e.g.
        {"claude-sonnet-5": {...}} -- this is the shape actually observed
        live and in the skill's 2026-07-10 smoke-claude-json matrix
        (run_id smoke-claude-json-20260710).
    Returns the RAW key/value (decorations included, if any); normalization
    for comparison purposes happens separately in
    _normalize_claude_model_id, so the record's actual_model field stays a
    faithful, undoctored echo of what the CLI actually printed.
    2026-09-02 update (CLI 2.1.257): modelUsage always also carries the CLI's
    own auxiliary helper model, so in a MULTI-key modelUsage map the
    auxiliary keys are removed first (a single-key map is left alone) and the
    result is returned only when EXACTLY ONE non-auxiliary key remains.
    Zero or several remaining keys return None, which the caller reports as
    actual_model_unverified -- never a guess.
    """
    if prefixes is None:
        prefixes = CLAUDE_AUXILIARY_MODEL_PREFIXES
    if not isinstance(payload, dict):
        return None
    model = payload.get("model")
    if isinstance(model, str) and model and payload.get("type") != "system":
        return model
    keys = _claude_model_usage_keys(payload, prefixes)
    if keys and len(keys) == 1:
        return keys[0]
    return None


def _claude_model_matches(
    requested: str, actual: str, catalog_data: dict | None = None
) -> bool:
    """True if a claude modelUsage-echoed actual model id refers to the same
    model as requested_model, after stripping known decorations (bracket /
    date suffix -- see _normalize_claude_model_id). Exact string equality is
    checked first so an already-clean echo never depends on the stripping
    heuristics at all.
    """
    if requested == actual or requested == _normalize_claude_model_id(actual):
        return True
    if catalog_data is None:
        return False
    resolution = catalog_lib.find_model(catalog_data, requested)
    entry = resolution.get("model")
    if not isinstance(entry, dict):
        return False
    allowed = {entry.get("model_id")}
    allowed.update(entry.get("actual_model_aliases") or [])
    return _normalize_claude_model_id(actual) in allowed


def detect_actual_model(
    executor: str, stdout: str, cmd: str | None = None, catalog_data: dict | None = None
) -> str | None:
    """Best-effort actual-model echo detection.

    codex: scans stdout for a leading "model: xxx" line (unchanged from
    Phase 1).
    claude: only attempts detection when `cmd` shows the call used
    `--output-format json`/`=json` or `--output-format stream-json`; see
    detect_claude_model_evidence for the three shapes handled (stream
    fallback event, modelUsage after auxiliary-model exclusion, stream
    assistant message model). Plain-text-mode claude calls (no cmd given, or
    cmd without an output-format flag) return None -- the caller keeps
    reporting actual_model_unverified for those, per the Model Integrity Gate.
    """
    if executor == "codex":
        match = CODEX_MODEL_LINE_RE.search(stdout[:2000])
        return match.group(1) if match else None
    if executor == "claude":
        if not cmd or not CLAUDE_OUTPUT_FORMAT_JSON_RE.search(cmd):
            return None
        return detect_claude_model_evidence(
            stdout, claude_auxiliary_prefixes(catalog_data)
        )["actual_model"]
    if executor == "pi":
        message = _pi_assistant_message_end(stdout)
        model = message.get("model") if isinstance(message, dict) else None
        return model if isinstance(model, str) and model else None
    return None


# ---------------------------------------------------------------------------
# CLI version probing
# ---------------------------------------------------------------------------


def probe_cli_version(executor: str) -> str:
    cmd = VERSION_COMMANDS.get(executor)
    if not cmd or shutil.which(cmd[0]) is None:
        return "unavailable"
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        output = (proc.stdout or proc.stderr or "").strip().splitlines()
        return output[0] if output else "unavailable"
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable"


# ---------------------------------------------------------------------------
# Manifest I/O
# ---------------------------------------------------------------------------


def atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.parent.chmod(0o700)
    except OSError:
        pass
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=".manifest-", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp_name, path)
        try:
            path.chmod(0o600)
        except OSError:
            pass
    finally:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)


def build_resume_command(
    cases_path: Path, run_id: str, manifest_dir: Path, default_slot: str | None = None
) -> str:
    # Keep private case/state paths out of the persisted manifest. The caller
    # can reconstruct them from its original invocation or configured roots.
    slot_arg = f"--slot {default_slot} " if default_slot else ""
    return (
        f"python3 {Path(__file__).name} --cases <cases.json> --run-id {run_id} {slot_arg}"
        "--resume  # reuse the same --manifest-dir or configured state root"
    )


# ---------------------------------------------------------------------------
# Quota scope
# ---------------------------------------------------------------------------


def quota_scope_key(case: dict) -> str:
    """Return the live quota scope a case is blocked by.

    Prefer the bucket/model key the dispatcher declared (`quota_scope_key`,
    copied from the precheck's quota observation, e.g. `codex_bengalfox`).
    Otherwise fall back to `executor:model`. Provider is deliberately NOT the
    scope: one exhausted bucket under a provider must not defer that provider's
    other buckets (bucket facts: references/codex-cli.md 额度分桶).
    """
    slot = case.get("slot")
    explicit = case.get("quota_scope_key")
    if isinstance(explicit, str) and explicit.strip():
        return account_slots.scoped_quota_key(explicit.strip(), slot)
    executor = case.get("executor") or case.get("provider") or "unknown"
    model = case.get("model")
    if isinstance(model, str) and model.strip():
        return account_slots.scoped_quota_key(f"{executor}:{model.strip()}", slot)
    return account_slots.scoped_quota_key(str(executor), slot)


# ---------------------------------------------------------------------------
# Core execution
# ---------------------------------------------------------------------------


def run_one_case(
    case: dict,
    catalog_data: dict | None,
    timeout_seconds: int,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Execute a single case's cmd_template and classify the result.

    Never raises for a subprocess failure/timeout; the outcome is encoded in
    the returned record's "status" field.
    """
    case_id = case["case_id"]
    provider = case.get("provider")
    executor = case.get("executor")
    model = case.get("model")
    reasoning = case.get("reasoning")
    cmd = case["cmd_template"]
    cmd_text = command_text(cmd)
    string_template = isinstance(cmd, str)

    record: dict[str, Any] = {
        "case_id": case_id,
        "provider": provider,
        "executor": executor,
        "slot": case.get("slot") or account_slots.DEFAULT_SLOT,
        "requested_model": model,
        "reasoning": reasoning,
        "requested_reasoning_effort": reasoning,
        "actual_reasoning_effort": None,
        "status": "running",
        "started_at": now_iso(),
        "completed_at": None,
        "duration_seconds": None,
        "exit_code": None,
        "tokens_used": None,
        "input_tokens": None,
        "cached_input_tokens": None,
        "cache_write_tokens": None,
        "output_tokens": None,
        "total_tokens": None,
        "usage_status": "unavailable",
        "usage_source": "unavailable",
        "api_equivalent_cost": None,
        "estimated_api_equivalent_usd": None,
        "provider_reported_cost_usd": None,
        "actual_charge_usd": None,
        "pricing_source": None,
        "pricing_date": None,
        "actual_model": None,
        "notes": [],
    }

    start = time.monotonic()
    timed_out = False
    stdout = ""
    stderr = ""
    exit_code = None
    argv = command_argv(cmd)
    if string_template:
        shell_reason = string_argv_shell_reason(argv)
        if shell_reason:
            return _fail_without_running(record, start, shell_reason)

    prompt_file = case.get("prompt_file")
    if prompt_file:
        prompt_path = Path(prompt_file)
        if not prompt_path.is_file():
            return _fail_without_running(
                record,
                start,
                f"prompt_file does not exist or is not a file: {prompt_path}. "
                + _SHELL_REFUSAL_HINT,
            )
        try:
            prompt_text = prompt_path.read_text(encoding="utf-8")
        except OSError as exc:
            return _fail_without_running(
                record,
                start,
                f"prompt_file could not be read: {prompt_path} ({exc}). "
                "The case was not executed.",
            )
        if prompt_text == "":
            return _fail_without_running(
                record,
                start,
                f"prompt_file is empty: {prompt_path}. The case was not executed.",
            )
        argv = list(argv)
        argv.append(prompt_text)

    cwd_value = case.get("cwd")
    if cwd_value:
        cwd_path = Path(cwd_value)
        if not cwd_path.is_dir():
            return _fail_without_running(
                record,
                start,
                f"cwd is not an existing directory: {cwd_path}. " + _SHELL_REFUSAL_HINT,
            )
        cwd_arg: str | None = str(cwd_path)
    else:
        cwd_arg = None

    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            env=env,
            cwd=cwd_arg,
        )
        stdout, stderr, exit_code = (
            proc.stdout or "",
            proc.stderr or "",
            proc.returncode,
        )
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        stderr = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
    except OSError as exc:
        return _fail_without_running(
            record,
            start,
            f"failed to execute argv {argv[0]!r}: {exc}",
        )
    duration = time.monotonic() - start

    combined = f"{stdout}\n{stderr}"
    record["completed_at"] = now_iso()
    record["duration_seconds"] = round(duration, 3)
    record["exit_code"] = exit_code

    usage = parse_usage(executor, stdout)
    for key, value in usage.items():
        record[key] = value
    record["tokens_used"] = (
        usage["total_tokens"] if isinstance(usage["total_tokens"], int) else "unknown"
    )

    can_price = all(
        isinstance(usage[key], int)
        for key in (
            "input_tokens",
            "cached_input_tokens",
            "cache_write_tokens",
            "output_tokens",
        )
    )
    if catalog_data is not None and can_price and model:
        priced_input = usage["input_tokens"] + usage["cached_input_tokens"]
        cost_result = estimate_cost.estimate(
            catalog_data,
            model,
            input_tokens=priced_input,
            output_tokens=usage["output_tokens"],
            cached_tokens=usage["cached_input_tokens"],
            cache_write_tokens=usage["cache_write_tokens"],
        )
        record["api_equivalent_cost"] = {
            "total_cost": cost_result["total_cost"],
            "confidence": cost_result["confidence"],
            "note": "computed from executor-reported input/cache/output fields",
        }
        record["estimated_api_equivalent_usd"] = (
            cost_result.get("total_cost_decimal") or cost_result["total_cost"]
        )
        record["pricing_source"] = cost_result.get("pricing_source")
        record["pricing_date"] = cost_result.get("pricing_effective_date")
    else:
        record["api_equivalent_cost"] = {
            "total_cost": None,
            "confidence": "unavailable",
            "note": "input/output split or catalog pricing unavailable; total tokens were not misclassified as output",
        }

    claude_evidence: dict[str, Any] | None = None
    if (
        executor == "claude"
        and cmd_text
        and CLAUDE_OUTPUT_FORMAT_JSON_RE.search(cmd_text)
    ):
        claude_evidence = detect_claude_model_evidence(
            stdout, claude_auxiliary_prefixes(catalog_data)
        )
        actual_model = claude_evidence["actual_model"]
    else:
        actual_model = detect_actual_model(executor, stdout, cmd_text, catalog_data)
    record["actual_model"] = actual_model

    unrecognized_match = (
        CLAUDE_UNRECOGNIZED_MODEL_RE.search(combined) if executor == "claude" else None
    )

    if timed_out:
        record["status"] = "timeout"
    elif QUOTA_RE.search(combined):
        record["status"] = "blocked_quota"
    elif UNSUPPORTED_RE.search(combined):
        record["status"] = "unsupported"
    elif unrecognized_match:
        record["status"] = "unsupported"
        record["notes"].append(
            "claude CLI rejected the requested model id before dispatch; verbatim stderr: "
            + unrecognized_match.group(0).strip()
        )
    elif exit_code == 0:
        if executor == "codex" and actual_model and model and actual_model != model:
            record["status"] = "fallback_or_downgrade"
            record["notes"].append(
                f"codex echoed model={actual_model!r}, requested {model!r}"
            )
        elif executor == "claude":
            if claude_evidence and claude_evidence.get("fallback_model"):
                record["status"] = "fallback_or_downgrade"
                record["notes"].append(
                    "claude stream-json carried a type=system fallback event: original_model="
                    f"{claude_evidence.get('original_model')!r}, fallback_model="
                    f"{claude_evidence['fallback_model']!r}; requested {model!r}. "
                    "actual_model is taken from fallback_model, not from the requested id."
                )
            elif (
                claude_evidence
                and claude_evidence.get("ambiguous_model_keys") is not None
                and claude_evidence.get("evidence_source") == "model_usage_ambiguous"
            ):
                record["status"] = "actual_model_unverified"
                record["notes"].append(
                    "claude modelUsage did not leave exactly one non-auxiliary model key after "
                    f"excluding CLI helper models; remaining keys={claude_evidence['ambiguous_model_keys']!r}. "
                    "No actual_model is inferred from an ambiguous map."
                )
            elif actual_model and model:
                if _claude_model_matches(model, actual_model, catalog_data):
                    record["status"] = "passed"
                    record["notes"].append(
                        f"claude --output-format json echoed modelUsage/model={actual_model!r}; "
                        f"matches requested {model!r} (Model Integrity Gate verified, not unverified)"
                    )
                else:
                    record["status"] = "fallback_or_downgrade"
                    record["notes"].append(
                        f"claude echoed model={actual_model!r} via --output-format json, "
                        f"requested {model!r} -- mismatch even after stripping known decorations"
                    )
            else:
                record["status"] = "actual_model_unverified"
                record["notes"].append(
                    "claude headless text-mode output does not reliably echo the served model id; "
                    "status is intentionally not reported as a clean pass (Model Integrity Gate). "
                    "Re-run with --output-format json for a verifiable modelUsage/model echo."
                )
        elif executor == "pi":
            requested_leaf = (
                model.rsplit("/", 1)[-1] if isinstance(model, str) else None
            )
            if actual_model and requested_leaf:
                if actual_model == requested_leaf:
                    record["status"] = "passed"
                    record["notes"].append(
                        f"pi --mode json echoed message.model={actual_model!r}; "
                        f"matches requested {model!r}"
                    )
                else:
                    record["status"] = "fallback_or_downgrade"
                    record["notes"].append(
                        f"pi echoed model={actual_model!r} via --mode json, requested {model!r}"
                    )
            else:
                record["status"] = "actual_model_unverified"
                record["notes"].append(
                    "pi text mode does not provide structured model evidence; re-run with "
                    "--mode json and retain the message_end event."
                )
        else:
            record["status"] = "passed"
            if executor not in ("codex", "claude", "pi"):
                record["notes"].append(
                    f"model-echo verification is not implemented for executor={executor!r} in Phase 1"
                )
    else:
        record["status"] = "failed"

    return record


def load_manifest(manifest_path: Path) -> dict | None:
    if not manifest_path.is_file():
        return None
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def run_matrix(
    cases: list[dict],
    run_id: str,
    manifest_dir: Path,
    cases_path: Path,
    resume: bool,
    host_ai: str,
    skill_source_path: str,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    catalog_data: dict | None = None,
    config: dict | None = None,
    default_slot: str | None = None,
) -> dict[str, Any]:
    # Resolve every case's account slot before anything runs: an undeclared or
    # mismatched slot is a contract error, never a silent fall back to default.
    cases = [dict(case) for case in cases]
    slot_envs: dict[str, dict[str, str] | None] = {}
    for case in cases:
        slot = case.get("slot") or default_slot
        if slot:
            resolved = account_slots.resolve_slot(
                config, case.get("executor") or "", slot
            )
            case["slot"] = resolved["slot"]
            slot_envs[case["case_id"]] = (
                account_slots.apply_env(None, resolved["env"])
                if resolved["env"]
                else None
            )
        else:
            slot_envs[case["case_id"]] = None

    manifest_dir.mkdir(parents=True, exist_ok=True)
    try:
        manifest_dir.chmod(0o700)
    except OSError:
        pass
    manifest_path = manifest_dir / "manifest.json"
    existing = load_manifest(manifest_path) if resume else None

    existing_cases_by_id: dict[str, dict] = {}
    if existing:
        for rec in existing.get("cases", []):
            existing_cases_by_id[rec["case_id"]] = rec

    executors_in_run = sorted({c.get("executor") for c in cases if c.get("executor")})
    cli_versions = {ex: probe_cli_version(ex) for ex in executors_in_run}

    if existing and resume:
        previous_versions = existing.get("cli_versions", {})
        for ex, version in cli_versions.items():
            if ex in previous_versions and previous_versions[ex] != version:
                print(
                    f"WARN: {ex} CLI version changed since last run "
                    f"({previous_versions[ex]!r} -> {version!r}); results may not be comparable",
                    file=sys.stderr,
                )

    manifest = {
        "run_id": run_id,
        "started_at": existing["started_at"] if existing else now_iso(),
        "updated_at": now_iso(),
        "host_ai": host_ai,
        "skill_name": "soia-dev-agent-cli-dispatch",
        "cli_versions": cli_versions,
        "pricing_version": (catalog_data or {}).get("updated_at"),
        "expected_cases": len(cases),
        "completed_cases": 0,
        "remaining_cases": len(cases),
        "current_provider": None,
        "blocked_quota_scopes": [],
        "status": "running",
        "stop_reason": None,
        "cases": [],
        "resume_command": build_resume_command(
            cases_path, run_id, manifest_dir, default_slot
        ),
        "manifest_storage": "configured_run_directory",
        "manifest_path": "<configured-run-directory>/manifest.json",
    }

    # A fresh invocation starts with no quota scope blocked. On --resume this
    # lets the previously blocked case retry immediately; if that bucket is
    # still exhausted, the retry re-adds the same scope and defers only the
    # remaining cases that share that quota bucket -- cases on other buckets of
    # the same provider keep running.
    blocked_quota_scopes: set[str] = set()

    final_records: list[dict] = []
    stop_reason = None

    for case in cases:
        case_id = case["case_id"]
        provider = case.get("provider")
        scope_key = quota_scope_key(case)
        prior = existing_cases_by_id.get(case_id)

        if prior and prior.get("status") in TERMINAL_ON_RESUME:
            final_records.append(prior)
            continue

        stale_running_evidence = None
        if prior and prior.get("status") == "running":
            print(
                f"WARN: case {case_id!r} was left 'running' by a previous run; marking interrupted and retrying",
                file=sys.stderr,
            )
            stale_running_evidence = dict(prior)
            stale_running_evidence["status"] = "interrupted"
            # Fall through and attempt a fresh run below; the interrupted
            # evidence is preserved on the fresh record (not discarded) so
            # the audit trail shows the crash instead of silently vanishing.

        if scope_key in blocked_quota_scopes:
            record = {
                "case_id": case_id,
                "provider": provider,
                "executor": case.get("executor"),
                "slot": case.get("slot") or account_slots.DEFAULT_SLOT,
                "requested_model": case.get("model"),
                "reasoning": case.get("reasoning"),
                "requested_reasoning_effort": case.get("reasoning"),
                "actual_reasoning_effort": None,
                "status": "pending_quota",
                "quota_scope_key": scope_key,
                "started_at": None,
                "completed_at": None,
                "duration_seconds": None,
                "exit_code": None,
                "tokens_used": None,
                "input_tokens": None,
                "cached_input_tokens": None,
                "cache_write_tokens": None,
                "output_tokens": None,
                "total_tokens": None,
                "usage_status": "unavailable",
                "usage_source": "unavailable",
                "api_equivalent_cost": None,
                "estimated_api_equivalent_usd": None,
                "provider_reported_cost_usd": None,
                "actual_charge_usd": None,
                "pricing_source": None,
                "pricing_date": None,
                "actual_model": None,
                "notes": [
                    f"skipped without executing: quota scope {scope_key!r} already blocked_quota this run"
                ],
                "previous_attempt": stale_running_evidence,
            }
            final_records.append(record)
            manifest["cases"] = final_records
            manifest["completed_cases"] = len(final_records)
            manifest["remaining_cases"] = len(cases) - _terminal_count(final_records)
            manifest["current_provider"] = provider
            manifest["blocked_quota_scopes"] = sorted(blocked_quota_scopes)
            manifest["updated_at"] = now_iso()
            atomic_write_json(manifest_path, manifest)
            continue

        manifest["current_provider"] = provider
        record = run_one_case(
            case, catalog_data, timeout_seconds, env=slot_envs.get(case_id)
        )
        record["quota_scope_key"] = scope_key
        record["previous_attempt"] = stale_running_evidence
        final_records.append(record)

        if record["status"] == "blocked_quota":
            blocked_quota_scopes.add(scope_key)

        manifest["cases"] = final_records
        manifest["completed_cases"] = len(final_records)
        manifest["remaining_cases"] = len(cases) - _terminal_count(final_records)
        manifest["blocked_quota_scopes"] = sorted(blocked_quota_scopes)
        manifest["updated_at"] = now_iso()
        atomic_write_json(manifest_path, manifest)

    if blocked_quota_scopes:
        stop_reason = "blocked_quota:" + ",".join(sorted(blocked_quota_scopes))

    manifest["cases"] = final_records
    manifest["completed_cases"] = len(final_records)
    manifest["remaining_cases"] = max(len(cases) - _terminal_count(final_records), 0)
    manifest["current_provider"] = None
    manifest["blocked_quota_scopes"] = sorted(blocked_quota_scopes)
    manifest["status"] = "done" if manifest["remaining_cases"] == 0 else "incomplete"
    manifest["stop_reason"] = stop_reason
    manifest["updated_at"] = now_iso()
    atomic_write_json(manifest_path, manifest)
    return manifest


# ---------------------------------------------------------------------------
# Self-test (mock commands only, no real executor CLI is invoked)
# ---------------------------------------------------------------------------


def run_selftest() -> int:
    checks: list[tuple[str, bool, str]] = []
    selftest_catalog_path = (
        Path(__file__).resolve().parents[1] / "references" / "model-catalog.yml"
    )
    selftest_catalog_data = catalog_lib.load_catalog(selftest_catalog_path)

    def check(name: str, condition: bool, detail: str = "") -> None:
        checks.append((name, condition, detail))

    with tempfile.TemporaryDirectory(prefix="run_matrix_selftest_") as tmp:
        tmp_path = Path(tmp)
        cases_path = tmp_path / "cases.json"
        manifest_dir = tmp_path / "manifest"

        pass_cmd = "printf 'model: gpt-5.6-sol\\nran ok\\ntokens used\\n12345\\n'"
        quota_cmd = "printf 'error: usage_limit reached for this account\\n'"
        would_run_cmd = "printf 'should not have run\\n'"

        cases = [
            {
                "case_id": "case-1-pass",
                "provider": "openai",
                "executor": "codex",
                "model": "gpt-5.6-sol",
                "reasoning": "medium",
                "cmd_template": pass_cmd,
            },
            {
                "case_id": "case-2-quota",
                "provider": "openai",
                "executor": "codex",
                "model": "gpt-5.6-sol",
                "reasoning": "medium",
                "cmd_template": quota_cmd,
            },
            {
                "case_id": "case-3-should-be-skipped",
                "provider": "openai",
                "executor": "codex",
                "model": "gpt-5.6-sol",
                "reasoning": "medium",
                "cmd_template": would_run_cmd,
            },
            {
                # Same provider and executor as case-2, different model/bucket.
                # A provider-level quota block must not skip this case.
                "case_id": "case-4-different-bucket",
                "provider": "openai",
                "executor": "codex",
                "model": "gpt-5.3-codex-spark",
                "reasoning": "medium",
                "cmd_template": "printf 'model: gpt-5.3-codex-spark\\nran ok\\ntokens used\\n777\\n'",
            },
        ]
        cases_path.write_text(json.dumps(cases), encoding="utf-8")

        manifest1 = run_matrix(
            cases=cases,
            run_id="selftest-run",
            manifest_dir=manifest_dir,
            cases_path=cases_path,
            resume=False,
            host_ai="selftest-host",
            skill_source_path=str(Path(__file__).resolve().parents[1]),
            timeout_seconds=30,
            catalog_data=None,
        )

        by_id = {c["case_id"]: c for c in manifest1["cases"]}
        check(
            "case-1 passed",
            by_id["case-1-pass"]["status"] == "passed",
            by_id["case-1-pass"]["status"],
        )
        check(
            "case-1 tokens_used parsed as 12345",
            by_id["case-1-pass"]["tokens_used"] == 12345,
            str(by_id["case-1-pass"]["tokens_used"]),
        )
        check(
            "case-2 classified blocked_quota",
            by_id["case-2-quota"]["status"] == "blocked_quota",
            by_id["case-2-quota"]["status"],
        )
        check(
            "case-3 skipped as pending_quota without executing",
            by_id["case-3-should-be-skipped"]["status"] == "pending_quota",
            by_id["case-3-should-be-skipped"]["status"],
        )
        check(
            "case-3 notes explain it was not executed",
            any(
                "without executing" in n
                for n in by_id["case-3-should-be-skipped"]["notes"]
            ),
        )
        check(
            "manifest marked incomplete (quota scope blocked)",
            manifest1["status"] == "incomplete",
        )
        check(
            "stop_reason names the blocked quota scope, not the whole provider",
            manifest1["stop_reason"] == "blocked_quota:codex:gpt-5.6-sol",
            str(manifest1["stop_reason"]),
        )
        check(
            "same provider, different bucket still runs after another bucket is exhausted",
            by_id["case-4-different-bucket"]["status"] == "passed",
            by_id["case-4-different-bucket"]["status"],
        )
        check(
            "manifest.json exists on disk (atomic write)",
            (manifest_dir / "manifest.json").is_file(),
        )

        # --- Resume: fix the quota case's command in cases.json (simulating
        # quota having recovered) and verify --resume retries only the
        # non-terminal cases, leaving case-1 untouched.
        cases_fixed = json.loads(cases_path.read_text(encoding="utf-8"))
        for case in cases_fixed:
            if case["case_id"] in {"case-2-quota", "case-3-should-be-skipped"}:
                case["cmd_template"] = (
                    "printf 'model: gpt-5.6-sol\\nrecovered\\ntokens used\\n999\\n'"
                )
        cases_path.write_text(json.dumps(cases_fixed), encoding="utf-8")

        manifest2 = run_matrix(
            cases=cases_fixed,
            run_id="selftest-run",
            manifest_dir=manifest_dir,
            cases_path=cases_path,
            resume=True,
            host_ai="selftest-host",
            skill_source_path=str(Path(__file__).resolve().parents[1]),
            timeout_seconds=30,
            catalog_data=None,
        )
        by_id2 = {c["case_id"]: c for c in manifest2["cases"]}
        check(
            "resume: case-1 untouched (still the original started_at)",
            by_id2["case-1-pass"]["started_at"] == by_id["case-1-pass"]["started_at"],
        )
        check(
            "resume: recovered quota case retried immediately in one resume",
            by_id2["case-2-quota"]["status"] == "passed",
            by_id2["case-2-quota"]["status"],
        )
        check(
            "resume: remaining same-provider case also runs",
            by_id2["case-3-should-be-skipped"]["status"] == "passed",
        )
        check(
            "resume: recovered run completes in one resume",
            manifest2["status"] == "done",
        )
        check(
            "resume: run_id stable across resume", manifest2["run_id"] == "selftest-run"
        )
        check(
            "resume: started_at preserved across resume",
            manifest2["started_at"] == manifest1["started_at"],
        )
        check(
            "resume_command field present and mentions --resume",
            "--resume" in manifest2["resume_command"],
        )

        # --- Quota scope keys (bucket-level): an exhausted bucket defers only
        # that bucket. Two cases declare the same bucket `codex-default` with
        # different models; a third case runs on the separate `codex_bengalfox`
        # bucket that still has quota (bucket facts: references/codex-cli.md).
        scope_dir = tmp_path / "manifest-quota-scope"
        scope_cases_path = tmp_path / "cases-quota-scope.json"
        scope_cases = [
            {
                "case_id": "scope-default-a",
                "quota_scope_key": "codex-default",
                "provider": "openai",
                "executor": "codex",
                "model": "gpt-5.6-terra",
                "reasoning": "medium",
                "cmd_template": quota_cmd,
            },
            {
                "case_id": "scope-default-b",
                "quota_scope_key": "codex-default",
                "provider": "openai",
                "executor": "codex",
                "model": "gpt-5.6-sol",
                "reasoning": "high",
                "cmd_template": would_run_cmd,
            },
            {
                "case_id": "scope-bengalfox",
                "quota_scope_key": "codex_bengalfox",
                "provider": "openai",
                "executor": "codex",
                "model": "gpt-5.3-codex-spark",
                "reasoning": "medium",
                "cmd_template": "printf 'model: gpt-5.3-codex-spark\\nspark ran\\ntokens used\\n42\\n'",
            },
        ]
        scope_cases_path.write_text(json.dumps(scope_cases), encoding="utf-8")
        manifest_scope = run_matrix(
            cases=scope_cases,
            run_id="selftest-quota-scope",
            manifest_dir=scope_dir,
            cases_path=scope_cases_path,
            resume=False,
            host_ai="selftest-host",
            skill_source_path=str(Path(__file__).resolve().parents[1]),
            timeout_seconds=30,
            catalog_data=None,
        )
        scope_by_id = {c["case_id"]: c for c in manifest_scope["cases"]}
        check(
            "declared bucket case classified blocked_quota",
            scope_by_id["scope-default-a"]["status"] == "blocked_quota",
            scope_by_id["scope-default-a"]["status"],
        )
        check(
            "same declared bucket, different model is deferred by the bucket key",
            scope_by_id["scope-default-b"]["status"] == "pending_quota",
            scope_by_id["scope-default-b"]["status"],
        )
        check(
            "different bucket under the same provider still runs",
            scope_by_id["scope-bengalfox"]["status"] == "passed",
            scope_by_id["scope-bengalfox"]["status"],
        )
        check(
            "stop_reason names the declared bucket",
            manifest_scope["stop_reason"] == "blocked_quota:codex-default",
            str(manifest_scope["stop_reason"]),
        )

        # --- Timeout classification (mock a command that outlives the timeout).
        timeout_case = [
            {
                "case_id": "case-timeout",
                "provider": "geminiprovider",
                "executor": "gemini",
                "model": "gemini-2.5-flash",
                "reasoning": None,
                "cmd_template": "sleep 5",
            }
        ]
        timeout_dir = tmp_path / "manifest-timeout"
        timeout_cases_path = tmp_path / "cases-timeout.json"
        timeout_cases_path.write_text(json.dumps(timeout_case), encoding="utf-8")
        manifest3 = run_matrix(
            cases=timeout_case,
            run_id="selftest-timeout",
            manifest_dir=timeout_dir,
            cases_path=timeout_cases_path,
            resume=False,
            host_ai="selftest-host",
            skill_source_path=str(Path(__file__).resolve().parents[1]),
            timeout_seconds=1,
            catalog_data=None,
        )
        check(
            "timeout case classified as timeout",
            manifest3["cases"][0]["status"] == "timeout",
            manifest3["cases"][0]["status"],
        )

        # --- Stale 'running' recovery: simulate a manifest left behind by a
        # process that was killed mid-case (status stuck at "running"), then
        # verify --resume marks it interrupted, retries it fresh, and keeps
        # the interrupted evidence attached rather than silently discarding it.
        crash_dir = tmp_path / "manifest-crash"
        crash_cases_path = tmp_path / "cases-crash.json"
        crash_case = [
            {
                "case_id": "case-crash-recovery",
                "provider": "openai",
                "executor": "codex",
                "model": "gpt-5.6-sol",
                "reasoning": "medium",
                "cmd_template": "printf 'model: gpt-5.6-sol\\nrecovered after crash\\ntokens used\\n77\\n'",
            }
        ]
        crash_cases_path.write_text(json.dumps(crash_case), encoding="utf-8")
        crash_dir.mkdir(parents=True, exist_ok=True)
        stale_manifest = {
            "run_id": "selftest-crash",
            "started_at": "2026-07-10T00:00:00Z",
            "updated_at": "2026-07-10T00:00:01Z",
            "host_ai": "selftest-host",
            "skill_source_path": str(Path(__file__).resolve().parents[1]),
            "cli_versions": {},
            "pricing_version": None,
            "expected_cases": 1,
            "completed_cases": 1,
            "remaining_cases": 1,
            "current_provider": "openai",
            "status": "incomplete",
            "stop_reason": None,
            "cases": [
                {
                    "case_id": "case-crash-recovery",
                    "provider": "openai",
                    "executor": "codex",
                    "requested_model": "gpt-5.6-sol",
                    "reasoning": "medium",
                    "status": "running",
                    "started_at": "2026-07-10T00:00:00Z",
                    "completed_at": None,
                    "duration_seconds": None,
                    "exit_code": None,
                    "tokens_used": None,
                    "api_equivalent_cost": None,
                    "actual_model": None,
                    "notes": [],
                }
            ],
            "resume_command": "unused-in-this-fixture",
        }
        (crash_dir / "manifest.json").write_text(
            json.dumps(stale_manifest), encoding="utf-8"
        )

        manifest4 = run_matrix(
            cases=crash_case,
            run_id="selftest-crash",
            manifest_dir=crash_dir,
            cases_path=crash_cases_path,
            resume=True,
            host_ai="selftest-host",
            skill_source_path=str(Path(__file__).resolve().parents[1]),
            timeout_seconds=30,
            catalog_data=None,
        )
        recovered = manifest4["cases"][0]
        check(
            "stale running case is retried fresh, not left stuck",
            recovered["status"] == "passed",
            recovered["status"],
        )
        check(
            "stale running case's crash evidence is preserved, not discarded",
            isinstance(recovered.get("previous_attempt"), dict)
            and recovered["previous_attempt"]["status"] == "interrupted",
            str(recovered.get("previous_attempt")),
        )

        # --- Claude Model Integrity Gate (P4, 2026-07-10): --output-format
        # json mode should verify modelUsage/model against requested_model
        # instead of always reporting actual_model_unverified. The mock
        # stdout payloads below mirror the real shape captured from a live
        # `claude` 2.1.206 CLI on 2026-07-10 (see
        # reports/benchmark-2026-07-10.md), including the two decoration
        # patterns actually observed there: a bracketed mode suffix and a
        # dated model id.
        claude_json_dir = tmp_path / "manifest-claude-json"
        claude_json_cases_path = tmp_path / "cases-claude-json.json"
        claude_sonnet_stdout = (
            '{"type":"result","subtype":"success","is_error":false,"result":"4",'
            '"total_cost_usd":0.0445,"usage":{"input_tokens":4,"output_tokens":22},'
            '"modelUsage":{"claude-sonnet-5":{"inputTokens":4,"outputTokens":22,"costUSD":0.0445}}}'
        )
        claude_dated_haiku_stdout = (
            '{"type":"result","subtype":"success","is_error":false,"result":"4",'
            '"total_cost_usd":0.0273,"usage":{"input_tokens":10,"output_tokens":78},'
            '"modelUsage":{"claude-haiku-4-5-20251001":{"inputTokens":10,"outputTokens":78,"costUSD":0.0273}}}'
        )
        claude_mismatch_stdout = (
            '{"type":"result","subtype":"success","is_error":false,"result":"4",'
            '"total_cost_usd":0.0677,"usage":{"input_tokens":4,"output_tokens":22},'
            '"modelUsage":{"claude-opus-4-8":{"inputTokens":4,"outputTokens":22,"costUSD":0.0677}}}'
        )
        # 2026-09-02 fixtures (CLI 2.1.257 probe shapes; see
        # reports/claude-model-probe-2026-09-02.md).
        claude_aux_pair_stdout = (
            '{"subtype":"success","is_error":false,'
            '"modelUsage":{"claude-haiku-4-5-20251001":{"inputTokens":900,"outputTokens":12},'
            '"claude-fable-5-1":{"inputTokens":2,"outputTokens":4}}}'
        )
        claude_ambiguous_stdout = (
            '{"subtype":"success","is_error":false,'
            '"modelUsage":{"claude-haiku-4-5-20251001":{"inputTokens":900,"outputTokens":12},'
            '"claude-sonnet-5":{"inputTokens":2,"outputTokens":4},'
            '"claude-opus-4-8":{"inputTokens":3,"outputTokens":5}}}'
        )
        claude_stream_fallback_lines = [
            '{"type":"system","subtype":"init","model":"claude-fable-5"}',
            '{"type":"assistant","message":{"role":"assistant","model":"claude-opus-4-8"}}',
            '{"type":"system","subtype":"model_refusal_fallback",'
            '"original_model":"claude-fable-5","fallback_model":"claude-opus-4-8"}',
            '{"type":"result","subtype":"success",'
            '"modelUsage":{"claude-haiku-4-5-20251001":{"inputTokens":900,"outputTokens":12},'
            '"claude-opus-5":{"inputTokens":2,"outputTokens":4}}}',
        ]
        claude_stream_fallback_printf = "printf '%s\\n' " + " ".join(
            f"'{line}'" for line in claude_stream_fallback_lines
        )
        claude_unrecognized_stderr = '[claude-code:unrecognized_model] {"model":"claude-sonnet-4-8","query_source":"sdk"}'
        claude_json_cases = [
            {
                "case_id": "claude-json-exact-match",
                "provider": "anthropic",
                "executor": "claude",
                "model": "claude-sonnet-5",
                "reasoning": "low",
                "cmd_template": (
                    f"printf '%s' '{claude_sonnet_stdout}'  "
                    "# mocked: claude --print --output-format json --model claude-sonnet-5 --effort low"
                ),
            },
            {
                "case_id": "claude-json-dated-suffix-match",
                "provider": "anthropic",
                "executor": "claude",
                "model": "claude-haiku-4-5",
                "reasoning": "low",
                "cmd_template": (
                    f"printf '%s' '{claude_dated_haiku_stdout}'  "
                    "# mocked: claude --print --output-format json --model claude-haiku-4-5 --effort low"
                ),
            },
            {
                "case_id": "claude-json-mismatch",
                "provider": "anthropic",
                "executor": "claude",
                "model": "claude-sonnet-5",
                "reasoning": "low",
                "cmd_template": (
                    f"printf '%s' '{claude_mismatch_stdout}'  "
                    "# mocked: claude --print --output-format json --model claude-sonnet-5 (simulated silent fallback)"
                ),
            },
            {
                "case_id": "claude-json-unparseable-stdout",
                "provider": "anthropic",
                "executor": "claude",
                "model": "claude-sonnet-5",
                "reasoning": "low",
                "cmd_template": (
                    "printf 'not valid json'  "
                    "# mocked: claude --print --output-format json (corrupted/partial output)"
                ),
            },
            {
                # 2026-09-02 probe shape: modelUsage always also carries the
                # CLI's auxiliary helper model; the business key must still be
                # recovered.
                "case_id": "claude-json-auxiliary-model-excluded",
                "provider": "anthropic",
                "executor": "claude",
                "model": "claude-fable-5-1",
                "reasoning": "low",
                "cmd_template": (
                    f"printf '%s' '{claude_aux_pair_stdout}'  "
                    "# mocked: claude --print --output-format json --model claude-fable-5-1"
                ),
            },
            {
                "case_id": "claude-json-ambiguous-after-auxiliary-exclusion",
                "provider": "anthropic",
                "executor": "claude",
                "model": "claude-sonnet-5",
                "reasoning": "low",
                "cmd_template": (
                    f"printf '%s' '{claude_ambiguous_stdout}'  "
                    "# mocked: claude --print --output-format json (two business models in one session)"
                ),
            },
            {
                # 2026-09-02 probe shape: only stream-json exposes the fallback.
                "case_id": "claude-stream-json-fallback-event",
                "provider": "anthropic",
                "executor": "claude",
                "model": "claude-fable-5",
                "reasoning": "low",
                "cmd_template": (
                    f"{claude_stream_fallback_printf}  "
                    "# mocked: claude --print --output-format stream-json --verbose --model claude-fable-5"
                ),
            },
            {
                "case_id": "claude-unrecognized-model-stderr",
                "provider": "anthropic",
                "executor": "claude",
                "model": "claude-sonnet-4-8",
                "reasoning": "low",
                "cmd_template": (
                    f"printf '%s' '{claude_unrecognized_stderr}'  "
                    "# mocked: claude --print --output-format json --model claude-sonnet-4-8"
                ),
            },
            {
                "case_id": "claude-text-mode-still-unverified",
                "provider": "anthropic",
                "executor": "claude",
                "model": "claude-sonnet-5",
                "reasoning": "low",
                "cmd_template": "printf 'The answer is 4.\\n'  # mocked: claude --print (plain text mode)",
            },
        ]
        claude_json_cases_path.write_text(
            json.dumps(claude_json_cases), encoding="utf-8"
        )
        claude_manifest = run_matrix(
            cases=claude_json_cases,
            run_id="selftest-claude-json",
            manifest_dir=claude_json_dir,
            cases_path=claude_json_cases_path,
            resume=False,
            host_ai="selftest-host",
            skill_source_path=str(Path(__file__).resolve().parents[1]),
            timeout_seconds=30,
            catalog_data=selftest_catalog_data,
        )
        claude_by_id = {c["case_id"]: c for c in claude_manifest["cases"]}
        check(
            "claude json exact match -> passed, not unverified",
            claude_by_id["claude-json-exact-match"]["status"] == "passed",
            claude_by_id["claude-json-exact-match"]["status"],
        )
        check(
            "claude json exact match -> actual_model echoed verbatim",
            claude_by_id["claude-json-exact-match"]["actual_model"]
            == "claude-sonnet-5",
            str(claude_by_id["claude-json-exact-match"]["actual_model"]),
        )
        check(
            "claude json dated-suffix (real CLI decoration) still recognized as a match -> passed",
            claude_by_id["claude-json-dated-suffix-match"]["status"] == "passed",
            claude_by_id["claude-json-dated-suffix-match"]["status"],
        )
        check(
            "claude json dated-suffix: raw actual_model keeps the date, not silently rewritten",
            claude_by_id["claude-json-dated-suffix-match"]["actual_model"]
            == "claude-haiku-4-5-20251001",
            str(claude_by_id["claude-json-dated-suffix-match"]["actual_model"]),
        )
        check(
            "claude json real mismatch -> fallback_or_downgrade",
            claude_by_id["claude-json-mismatch"]["status"] == "fallback_or_downgrade",
            claude_by_id["claude-json-mismatch"]["status"],
        )
        check(
            "claude json unparseable stdout -> falls back to actual_model_unverified, not a fabricated pass",
            claude_by_id["claude-json-unparseable-stdout"]["status"]
            == "actual_model_unverified",
            claude_by_id["claude-json-unparseable-stdout"]["status"],
        )
        aux_case = claude_by_id["claude-json-auxiliary-model-excluded"]
        check(
            "claude json: CLI auxiliary model excluded, business key recovered -> passed",
            aux_case["status"] == "passed"
            and aux_case["actual_model"] == "claude-fable-5-1",
            f"{aux_case['status']} / {aux_case['actual_model']}",
        )
        ambiguous_case = claude_by_id["claude-json-ambiguous-after-auxiliary-exclusion"]
        check(
            "claude json: two business models left after exclusion -> actual_model_unverified, no guess",
            ambiguous_case["status"] == "actual_model_unverified"
            and ambiguous_case["actual_model"] is None,
            f"{ambiguous_case['status']} / {ambiguous_case['actual_model']}",
        )
        fallback_case = claude_by_id["claude-stream-json-fallback-event"]
        check(
            "claude stream-json fallback event -> fallback_or_downgrade with fallback_model as actual",
            fallback_case["status"] == "fallback_or_downgrade"
            and fallback_case["actual_model"] == "claude-opus-4-8"
            and any(
                "fallback_model='claude-opus-4-8'" in n for n in fallback_case["notes"]
            ),
            f"{fallback_case['status']} / {fallback_case['actual_model']} / {fallback_case['notes']}",
        )
        unrecognized_case = claude_by_id["claude-unrecognized-model-stderr"]
        check(
            "claude unrecognized_model stderr -> unsupported with verbatim stderr in notes",
            unrecognized_case["status"] == "unsupported"
            and any(
                "[claude-code:unrecognized_model]" in n
                for n in unrecognized_case["notes"]
            ),
            f"{unrecognized_case['status']} / {unrecognized_case['notes']}",
        )
        check(
            "claude plain text mode -> still actual_model_unverified (unchanged Phase 1 fallback)",
            claude_by_id["claude-text-mode-still-unverified"]["status"]
            == "actual_model_unverified",
            claude_by_id["claude-text-mode-still-unverified"]["status"],
        )

        # --- Pi runtime support: --mode json JSONL carries both served-model
        # and structured usage evidence. Text mode must remain unverified.
        pi_json_dir = tmp_path / "manifest-pi-json"
        pi_json_cases_path = tmp_path / "cases-pi-json.json"
        pi_message = {
            "type": "message_end",
            "message": {
                "role": "assistant",
                "provider": "deepseek",
                "model": "deepseek-v4-flash",
                "content": [{"type": "text", "text": "ok"}],
                "usage": {
                    "input": 105,
                    "output": 61,
                    "cacheRead": 384,
                    "cacheWrite": 0,
                    "reasoning": 56,
                    "totalTokens": 550,
                    "cost": {
                        "input": 0.0000147,
                        "output": 0.00001708,
                        "cacheRead": 0.0000010752,
                        "cacheWrite": 0,
                        "total": 0.0000328552,
                    },
                },
            },
        }
        pi_mismatch = json.loads(json.dumps(pi_message))
        pi_mismatch["message"]["model"] = "deepseek-v4-pro"
        pi_json_cases = [
            {
                "case_id": "pi-json-verified",
                "provider": "deepseek",
                "executor": "pi",
                "model": "deepseek/deepseek-v4-flash",
                "reasoning": "low",
                "cmd_template": f"printf '%s\\n' '{json.dumps(pi_message)}' # pi -p --mode json",
            },
            {
                "case_id": "pi-json-mismatch",
                "provider": "deepseek",
                "executor": "pi",
                "model": "deepseek-v4-flash",
                "reasoning": "low",
                "cmd_template": f"printf '%s\\n' '{json.dumps(pi_mismatch)}' # pi -p --mode json",
            },
            {
                "case_id": "pi-text-unverified",
                "provider": "deepseek",
                "executor": "pi",
                "model": "deepseek-v4-flash",
                "reasoning": "low",
                "cmd_template": "printf 'ok\\n' # pi -p text mode",
            },
        ]
        pi_json_cases_path.write_text(json.dumps(pi_json_cases), encoding="utf-8")
        pi_manifest = run_matrix(
            cases=pi_json_cases,
            run_id="selftest-pi-json",
            manifest_dir=pi_json_dir,
            cases_path=pi_json_cases_path,
            resume=False,
            host_ai="selftest-host",
            skill_source_path=str(Path(__file__).resolve().parents[1]),
            timeout_seconds=30,
            catalog_data=selftest_catalog_data,
        )
        pi_by_id = {c["case_id"]: c for c in pi_manifest["cases"]}
        verified_pi = pi_by_id["pi-json-verified"]
        check(
            "pi json exact model -> passed",
            verified_pi["status"] == "passed",
            verified_pi["status"],
        )
        check(
            "pi json actual model captured",
            verified_pi["actual_model"] == "deepseek-v4-flash",
            str(verified_pi["actual_model"]),
        )
        check(
            "pi json usage fields measured without collapsing cache tokens",
            verified_pi["input_tokens"] == 105
            and verified_pi["cached_input_tokens"] == 384
            and verified_pi["cache_write_tokens"] == 0
            and verified_pi["output_tokens"] == 61
            and verified_pi["total_tokens"] == 550
            and verified_pi["usage_status"] == "measured",
            str(
                {
                    key: verified_pi[key]
                    for key in (
                        "input_tokens",
                        "cached_input_tokens",
                        "cache_write_tokens",
                        "output_tokens",
                        "total_tokens",
                        "usage_status",
                    )
                }
            ),
        )
        check(
            "pi json provider-reported cost captured",
            verified_pi["provider_reported_cost_usd"] == 0.0000328552,
            str(verified_pi["provider_reported_cost_usd"]),
        )
        check(
            "pi json model mismatch -> fallback_or_downgrade",
            pi_by_id["pi-json-mismatch"]["status"] == "fallback_or_downgrade",
            pi_by_id["pi-json-mismatch"]["status"],
        )
        check(
            "pi text mode -> actual_model_unverified",
            pi_by_id["pi-text-unverified"]["status"] == "actual_model_unverified",
            pi_by_id["pi-text-unverified"]["status"],
        )

        # --- Non-codex/non-claude/non-pi executor gets an honest
        # "not implemented" note, not a fabricated pass.
        check(
            "unsupported-detection: unrelated executor still reaches a status",
            manifest3["cases"][0]["status"] in ALL_STATUSES,
        )

    # --- Unit-level checks on the pure helper functions (no subprocess).
    check(
        "command_argv: quoted spaces stay one argument",
        command_argv("printf '%s' 'hello world'") == ["printf", "%s", "hello world"],
        str(command_argv("printf '%s' 'hello world'")),
    )
    check(
        "command_argv: hash comments are not executed",
        command_argv("printf ok  # mocked: claude --print --output-format json")
        == ["printf", "ok"],
        str(command_argv("printf ok  # mocked: claude --print --output-format json")),
    )
    check(
        "command_argv: env-style tokens are not expanded",
        command_argv('printf %s "$HOME"') == ["printf", "%s", "$HOME"],
        str(command_argv('printf %s "$HOME"')),
    )
    check(
        "command_argv: list cmd_template is used as argv",
        command_argv(["printf", "%s", "hello world"])
        == ["printf", "%s", "hello world"],
    )
    empty_argv_rejected = False
    try:
        command_argv("  # comment only")
    except ValueError:
        empty_argv_rejected = True
    check("command_argv: comment-only string is rejected", empty_argv_rejected)
    spaces = run_one_case(
        {
            "case_id": "quoted-spaces",
            "executor": "dsh",
            "model": "m",
            "cmd_template": [
                sys.executable,
                "-c",
                "import sys; sys.exit(0 if sys.argv[1] == 'hello world' else 1)",
                "hello world",
            ],
        },
        None,
        30,
    )
    check(
        "quoted spaces reach the child as one argument",
        spaces["status"] == "passed",
        spaces["status"],
    )
    reject_samples = [
        (
            "command-subst-dollar",
            'codex exec "$(cat /tmp/p.txt)"',
            "command substitution",
        ),
        (
            "command-subst-backtick",
            'printf %s "`cat prompt.txt`"',
            "command substitution",
        ),
        (
            "var-expand-name",
            'printf %s "$HOME"',
            "variable expansion",
        ),
        (
            "var-expand-brace",
            'printf %s "${HOME}"',
            "variable expansion",
        ),
        ("pipe", "true | cat", "standalone shell operator"),
        ("or", "true || false", "standalone shell operator"),
        ("and", "cd /tmp && true", "standalone shell operator"),
        ("semicolon", "true ; false", "standalone shell operator"),
        ("gt", "true > /tmp/x", "standalone shell operator"),
        ("append", "true >> /tmp/x", "standalone shell operator"),
        ("lt", "cat < /tmp/x", "standalone shell operator"),
        ("redir-stderr", "true 2>&1", "standalone shell operator"),
    ]
    for case_id, template, needle in reject_samples:
        refused = run_one_case(
            {
                "case_id": case_id,
                "executor": "dsh",
                "model": "m",
                "cmd_template": template,
            },
            None,
            30,
        )
        check(
            f"string cmd_template {case_id} is refused without executing",
            refused["status"] == "failed"
            and refused["exit_code"] is None
            and any(needle in n for n in refused["notes"]),
            str({"status": refused["status"], "notes": refused["notes"]}),
        )
    list_var = run_one_case(
        {
            "case_id": "list-var-ok",
            "executor": "dsh",
            "model": "m",
            "cmd_template": [
                sys.executable,
                "-c",
                "import sys; raise SystemExit(0 if sys.argv[1] == '$HOME' else 1)",
                "$HOME",
            ],
        },
        None,
        30,
    )
    check(
        "list cmd_template with $HOME is executed without shell refusal",
        list_var["status"] == "passed",
        list_var["status"],
    )
    with tempfile.TemporaryDirectory(prefix="run_matrix_prompt_") as prompt_tmp:
        prompt_dir = Path(prompt_tmp)
        prompt_ok = prompt_dir / "ok.txt"
        prompt_ok.write_text("hello from file", encoding="utf-8")
        prompt_ok_case = run_one_case(
            {
                "case_id": "prompt-file-ok",
                "executor": "dsh",
                "model": "m",
                "cmd_template": [
                    sys.executable,
                    "-c",
                    "import sys; raise SystemExit(0 if sys.argv[1] == 'hello from file' else 1)",
                ],
                "prompt_file": str(prompt_ok),
            },
            None,
            30,
        )
        check(
            "prompt_file content is appended as the last argv element",
            prompt_ok_case["status"] == "passed",
            prompt_ok_case["status"],
        )
        missing = run_one_case(
            {
                "case_id": "prompt-file-missing",
                "executor": "dsh",
                "model": "m",
                "cmd_template": [sys.executable, "-c", "raise SystemExit(0)"],
                "prompt_file": str(prompt_dir / "missing.txt"),
            },
            None,
            30,
        )
        check(
            "missing prompt_file fails without executing",
            missing["status"] == "failed"
            and missing["exit_code"] is None
            and any("does not exist" in n for n in missing["notes"]),
            str({"status": missing["status"], "notes": missing["notes"]}),
        )
        workdir = prompt_dir / "wd"
        workdir.mkdir()
        cwd_case = run_one_case(
            {
                "case_id": "cwd-ok",
                "executor": "dsh",
                "model": "m",
                "cmd_template": [
                    sys.executable,
                    "-c",
                    "import os, sys; raise SystemExit(0 if os.path.realpath(os.getcwd()) == os.path.realpath(sys.argv[1]) else 1)",
                    str(workdir),
                ],
                "cwd": str(workdir),
            },
            None,
            30,
        )
        check(
            "cwd is used as the child working directory",
            cwd_case["status"] == "passed",
            cwd_case["status"],
        )
    check(
        "parse_tokens: codex 'tokens used' next-line pattern",
        parse_tokens("codex", "some preamble\ntokens used\n42\nmore text") == 42,
    )
    check(
        "parse_tokens: claude JSON usage object",
        parse_tokens(
            "claude", json.dumps({"usage": {"input_tokens": 10, "output_tokens": 5}})
        )
        == 15,
    )
    detailed_usage = parse_usage(
        "claude",
        json.dumps(
            {
                "total_cost_usd": 0.0445,
                "usage": {
                    "input_tokens": 4,
                    "cache_read_input_tokens": 100,
                    "cache_creation_input_tokens": 20,
                    "output_tokens": 22,
                },
            }
        ),
    )
    check(
        "parse_usage: claude JSON preserves input/cache-write/cache-read/output",
        detailed_usage["input_tokens"] == 4
        and detailed_usage["cached_input_tokens"] == 100
        and detailed_usage["cache_write_tokens"] == 20
        and detailed_usage["output_tokens"] == 22
        and detailed_usage["total_tokens"] == 146
        and detailed_usage["provider_reported_cost_usd"] == 0.0445,
        str(detailed_usage),
    )
    check(
        "parse_tokens: unknown executor returns None",
        parse_tokens("gemini", "tokens used\n42") is None,
    )
    pi_helper_payload = json.dumps(
        {
            "type": "message_end",
            "message": {
                "role": "assistant",
                "model": "deepseek-v4-flash",
                "usage": {
                    "input": 2,
                    "output": 3,
                    "cacheRead": 5,
                    "cacheWrite": 7,
                    "totalTokens": 17,
                    "cost": {"total": 0.01},
                },
            },
        }
    )
    check("parse_tokens: pi JSONL total", parse_tokens("pi", pi_helper_payload) == 17)
    check(
        "detect_actual_model: pi JSONL message.model",
        detect_actual_model("pi", pi_helper_payload) == "deepseek-v4-flash",
    )
    check(
        "agy is not a dispatch executor",
        "agy" not in VERSION_COMMANDS,
        str(VERSION_COMMANDS),
    )
    check(
        "parse_tokens: dsh usage stays unavailable",
        parse_tokens("dsh", "tokens used\n42") is None,
    )
    check(
        "detect_actual_model: dsh has no fabricated model echo",
        detect_actual_model("dsh", "Gemini 3.5 Flash (Medium)") is None,
    )
    check(
        "detect_actual_model: codex model line",
        detect_actual_model("codex", "model: gpt-5.6-terra\nok") == "gpt-5.6-terra",
    )
    check(
        "detect_actual_model: claude text-mode (no cmd) stays unverified",
        detect_actual_model("claude", "model: x") is None,
    )
    check(
        "detect_actual_model: claude cmd without --output-format json stays unverified even if stdout looks like JSON",
        detect_actual_model(
            "claude",
            '{"modelUsage":{"claude-sonnet-5":{}}}',
            cmd="claude --print -p hi",
        )
        is None,
    )
    check(
        "detect_actual_model: claude json-mode cmd extracts the modelUsage key",
        detect_actual_model(
            "claude",
            '{"modelUsage":{"claude-sonnet-5":{"outputTokens":1}}}',
            cmd="claude --print --output-format json -p hi",
        )
        == "claude-sonnet-5",
    )
    check(
        "detect_actual_model: claude json-mode with --output-format=json (equals form) also matches",
        detect_actual_model(
            "claude",
            '{"modelUsage":{"claude-sonnet-5":{"outputTokens":1}}}',
            cmd="claude --print --output-format=json -p hi",
        )
        == "claude-sonnet-5",
    )
    check(
        "_normalize_claude_model_id: strips a real-world bracket suffix",
        _normalize_claude_model_id("claude-opus-4-8[1m]") == "claude-opus-4-8",
    )
    check(
        "_normalize_claude_model_id: does not generically strip dated versions",
        _normalize_claude_model_id("claude-haiku-4-5-20251001")
        == "claude-haiku-4-5-20251001",
    )
    check(
        "_claude_model_matches: exact string match without needing normalization",
        _claude_model_matches("claude-sonnet-5", "claude-sonnet-5"),
    )
    check(
        "_claude_model_matches: real-world decorations do not cause a false mismatch",
        _claude_model_matches(
            "claude-opus-4-8", "claude-opus-4-8[1m]", selftest_catalog_data
        )
        and _claude_model_matches(
            "claude-haiku-4-5", "claude-haiku-4-5-20251001", selftest_catalog_data
        ),
    )
    check(
        "_claude_model_matches: a genuinely different model is still flagged as a mismatch",
        not _claude_model_matches(
            "claude-sonnet-5", "claude-opus-4-8", selftest_catalog_data
        ),
    )
    check(
        "_claude_model_matches: an unlisted dated version is a mismatch",
        not _claude_model_matches(
            "claude-haiku-4-5", "claude-haiku-4-5-20251101", selftest_catalog_data
        ),
    )

    # --- account slots: env overrides per case, per-slot quota scope, manifest keeps the name only ---
    with tempfile.TemporaryDirectory(prefix="run_matrix_slots_") as tmp:
        tmp_path = Path(tmp)
        slot_config = {
            "schema_version": 1,
            "slots": {
                "acct2": {
                    "cli": "dsh",
                    "env": {"DSH_HOME": str(tmp_path / "profiles" / "{slot}")},
                },
                "acct3": {
                    "cli": "dsh",
                    "env": {"DSH_HOME": str(tmp_path / "profiles" / "{slot}")},
                },
                "work": {
                    "cli": "codex",
                    "env": {"CODEX_HOME": str(tmp_path / "codex-work")},
                },
            },
        }
        echo_home = "printf 'ok\\n'"
        quota_cmd2 = "printf 'error: usage_limit reached for this account\\n'"
        slot_cases = [
            {
                "case_id": "s1-acct2-quota",
                "provider": "xiaomi",
                "executor": "dsh",
                "model": "deepseek-flash",
                "slot": "acct2",
                "cmd_template": quota_cmd2,
            },
            {
                "case_id": "s2-acct2-same-bucket",
                "provider": "xiaomi",
                "executor": "dsh",
                "model": "deepseek-flash",
                "slot": "acct2",
                "cmd_template": echo_home,
            },
            {
                "case_id": "s3-acct3-same-model",
                "provider": "xiaomi",
                "executor": "dsh",
                "model": "deepseek-flash",
                "slot": "acct3",
                "cmd_template": echo_home,
            },
            {
                "case_id": "s4-default-slot",
                "provider": "xiaomi",
                "executor": "dsh",
                "model": "deepseek-flash",
                "cmd_template": echo_home,
            },
        ]
        slot_cases_path = tmp_path / "cases.json"
        slot_cases_path.write_text(json.dumps(slot_cases), encoding="utf-8")
        slot_manifest = run_matrix(
            cases=slot_cases,
            run_id="selftest-slots",
            manifest_dir=tmp_path / "manifest",
            cases_path=slot_cases_path,
            resume=False,
            host_ai="selftest-host",
            skill_source_path=str(Path(__file__).resolve().parents[1]),
            timeout_seconds=30,
            catalog_data=None,
            config=slot_config,
        )
        sb = {c["case_id"]: c for c in slot_manifest["cases"]}
        check(
            "slot: case records the slot name",
            sb["s1-acct2-quota"].get("slot") == "acct2"
            and sb["s4-default-slot"].get("slot") == "default",
        )
        check(
            "slot: quota scope is per slot",
            sb["s1-acct2-quota"].get("quota_scope_key") == "dsh:deepseek-flash@acct2",
        )
        check(
            "slot: exhausted acct2 defers only acct2",
            sb["s2-acct2-same-bucket"]["status"] == "pending_quota"
            and sb["s3-acct3-same-model"]["status"] != "pending_quota",
            sb["s3-acct3-same-model"]["status"],
        )
        manifest_text = (tmp_path / "manifest" / "manifest.json").read_text(
            encoding="utf-8"
        )
        check(
            "slot: manifest keeps no slot env values",
            str(tmp_path / "profiles") not in manifest_text,
        )
        check(
            "slot: default slot has no quota suffix",
            sb["s4-default-slot"].get("quota_scope_key") == "dsh:deepseek-flash",
        )
        expected_home = str(tmp_path / "profiles" / "acct3")
        env_probe = run_one_case(
            {
                "case_id": "probe",
                "executor": "dsh",
                "model": "m",
                "slot": "acct3",
                "cmd_template": [
                    sys.executable,
                    "-c",
                    "import os, sys; sys.exit(0 if os.environ.get('DSH_HOME') == sys.argv[1] else 1)",
                    expected_home,
                ],
            },
            None,
            30,
            env=account_slots.apply_env(None, {"DSH_HOME": expected_home}),
        )
        check(
            "slot: env override reaches the executor process",
            env_probe["status"] == "passed",
        )
        mismatch_blocked = False
        try:
            run_matrix(
                cases=[
                    {
                        "case_id": "bad",
                        "executor": "dsh",
                        "model": "m",
                        "slot": "work",
                        "cmd_template": "true",
                    }
                ],
                run_id="selftest-slot-mismatch",
                manifest_dir=tmp_path / "manifest2",
                cases_path=slot_cases_path,
                resume=False,
                host_ai="selftest-host",
                skill_source_path="x",
                timeout_seconds=30,
                config=slot_config,
            )
        except account_slots.SlotError:
            mismatch_blocked = not (tmp_path / "manifest2" / "manifest.json").exists()
        check(
            "slot: slot of another cli is refused before any case runs",
            mismatch_blocked,
        )
        default_cli_slot = run_matrix(
            cases=[
                {
                    "case_id": "d1",
                    "executor": "dsh",
                    "model": "m",
                    "cmd_template": echo_home,
                }
            ],
            run_id="selftest-slot-default",
            manifest_dir=tmp_path / "manifest3",
            cases_path=slot_cases_path,
            resume=False,
            host_ai="selftest-host",
            skill_source_path="x",
            timeout_seconds=30,
            config=slot_config,
            default_slot="acct2",
        )
        check(
            "slot: --slot applies to cases without their own slot",
            default_cli_slot["cases"][0].get("slot") == "acct2"
            and "--slot acct2" in default_cli_slot["resume_command"],
        )

    print("=== run_matrix.py selftest ===")
    all_passed = True
    for name, passed, detail in checks:
        status = "PASS" if passed else "FAIL"
        if not passed:
            all_passed = False
        line = f"[{status}] {name}"
        if detail and not passed:
            line += f" -- {detail}"
        print(line)
    total = len(checks)
    passed_count = sum(1 for _, p, _ in checks if p)
    print(f"{passed_count}/{total} checks passed")
    return 0 if all_passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--cases", help="Path to a cases.json file.")
    parser.add_argument(
        "--run-id", help="Stable identifier for this run; reused across --resume calls."
    )
    parser.add_argument(
        "--manifest-dir",
        help="Override the user-state run directory; default is <state>/soia-skills/soia-dev-agent-cli-dispatch/runs/<run-id>.",
    )
    parser.add_argument(
        "--config",
        help="Optional private config.yml; default follows SOIA_DEV_AGENT_CLI_DISPATCH_CONFIG_FILE.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume a previous run in the same configured or explicit state directory.",
    )
    parser.add_argument(
        "--host-ai",
        default=None,
        help="Identifier for the orchestrating AI/session. CLI value overrides config and $SOIA_HOST_AI.",
    )
    parser.add_argument("--timeout-seconds", type=int, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument(
        "--slot",
        help="Account slot for cases without their own `slot` (declared in the private config); omit for the default login.",
    )
    parser.add_argument(
        "--catalog",
        help="Override path to model-catalog.yml for api_equivalent_cost estimates.",
    )
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    if args.selftest:
        return run_selftest()

    if not (args.cases and args.run_id):
        parser.error("--cases and --run-id are required unless --selftest is used")

    config_path = (
        Path(args.config).expanduser()
        if args.config
        else resolve_storage.default_config_path()
    )
    try:
        config = resolve_storage.load_config(config_path)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    cases_path = Path(args.cases)
    try:
        cases = json.loads(cases_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: failed to read cases file {cases_path}: {exc}", file=sys.stderr)
        return 2
    if not isinstance(cases, list) or not cases:
        print("error: cases.json must be a non-empty JSON array", file=sys.stderr)
        return 2

    skill_root = Path(__file__).resolve().parents[1]
    catalog_path = (
        Path(args.catalog)
        if args.catalog
        else skill_root / "references" / "model-catalog.yml"
    )
    catalog_data = None
    if catalog_path.is_file():
        try:
            catalog_data = catalog_lib.load_catalog(catalog_path)
        except catalog_lib.CatalogError as exc:
            print(
                f"WARN: failed to load catalog for cost estimates: {exc}",
                file=sys.stderr,
            )

    config_values = resolve_storage.effective_env(config)
    host_ai = args.host_ai or config_values.get("SOIA_HOST_AI") or "unknown"
    try:
        manifest_dir = resolve_storage.resolve_manifest_dir(
            args.run_id,
            explicit=args.manifest_dir,
            config=config,
        )
        resolve_storage.ensure_run_capacity(
            manifest_dir.parent,
            manifest_dir.name,
            resolve_storage.retained_run_limit(config),
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        manifest = run_matrix(
            cases=cases,
            run_id=args.run_id,
            manifest_dir=manifest_dir,
            cases_path=cases_path,
            resume=args.resume,
            host_ai=host_ai,
            skill_source_path=str(skill_root),
            timeout_seconds=args.timeout_seconds,
            catalog_data=catalog_data,
            config=config,
            default_slot=args.slot,
        )
    except account_slots.SlotError as exc:
        print(f"error: account slot: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0 if manifest["status"] == "done" else 1


if __name__ == "__main__":
    raise SystemExit(main())
