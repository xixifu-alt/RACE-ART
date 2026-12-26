"""Shared lcov helpers for all DBMS coverage collectors."""
from __future__ import annotations

import functools
import os
import re
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_LCOV_CANDIDATES = [
    "lcov",
]
DEFAULT_GCOV_CANDIDATES = [
    "/usr/bin/gcov",
    "gcov",
    "/usr/bin/gcov-12",
    "gcov-12",
    "/usr/bin/gcov-10",
    "gcov-10",
]

EMPTY_OVERALL: Dict[str, Any] = {
    "lines_hit": 0,
    "lines_total": 0,
    "lines_percent": 0.0,
    "functions_hit": 0,
    "functions_total": 0,
    "functions_percent": 0.0,
    "branches_hit": 0,
    "branches_total": 0,
    "branches_percent": 0.0,
}

LCOV_IGNORE_ERRORS_LEGACY = ""
LCOV_IGNORE_ERRORS_MODERN = (
    "mismatch,mismatch,negative,source,graph,"
    "inconsistent,inconsistent,range,path,path,count,count,corrupt,corrupt"
)

_SUMMARY_LINE = re.compile(
    r"^\s*(lines|functions|branches)\.*:\s*([\d.]+)%\s*\((\d+)\s+of\s+(\d+)",
    re.IGNORECASE,
)


def coverage_subprocess_env() -> Dict[str, str]:
    """Return a clean environment for lcov/gcov helper processes."""
    env = os.environ.copy()
    env.pop("LD_LIBRARY_PATH", None)
    env.pop("LD_PRELOAD", None)
    env["PATH"] = "/usr/bin:/bin:" + env.get("PATH", "")
    return env


def coverage_timeout(default: int = 600) -> Optional[int]:
    """Return LCOV timeout seconds, or None to disable the timeout."""
    raw = os.environ.get("GE_LCOV_TIMEOUT")
    if not raw:
        return default
    try:
        value = int(float(raw))
        if value <= 0:
            return None
        return max(10, value)
    except ValueError:
        return default


def lcov_max_message_count(default: int = 1000) -> int:
    """Return LCOV max_message_count, optionally overridden by env."""
    raw = os.environ.get("GE_LCOV_MAX_MESSAGE_COUNT")
    if not raw:
        return default
    try:
        return max(1, int(float(raw)))
    except ValueError:
        return default


def resolve_lcov_bin(lcov_path: Optional[str] = None) -> str:
    """Resolve lcov executable path."""
    candidates: List[str] = []
    if lcov_path:
        candidates.append(lcov_path)
    env_path = os.environ.get("LCOV_PATH")
    if env_path:
        candidates.append(env_path)
    candidates.extend(DEFAULT_LCOV_CANDIDATES)

    seen = set()
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
        resolved = shutil.which(candidate)
        if resolved:
            return resolved
    return "lcov"


def resolve_gcov_bin(gcov_path: Optional[str] = None) -> str:
    """Resolve gcov executable path."""
    candidates: List[str] = []
    if gcov_path:
        candidates.append(gcov_path)
    env_path = os.environ.get("GCOV_PATH")
    if env_path:
        candidates.append(env_path)
    candidates.extend(DEFAULT_GCOV_CANDIDATES)

    seen = set()
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
        resolved = shutil.which(candidate)
        if resolved:
            return resolved
    return "gcov"


@functools.lru_cache(maxsize=8)
def _lcov_version_tuple(lcov_bin: str) -> Tuple[int, int, int]:
    """Return the detected lcov version as ``(major, minor, patch)``."""
    try:
        result = subprocess.run(
            [lcov_bin, "--version"],
            encoding="utf-8",
            text=True,
            capture_output=True,
            env=coverage_subprocess_env(),
            timeout=coverage_timeout(30),
        )
        text = (result.stdout or "") + "\n" + (result.stderr or "")
        match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
        if match:
            major = int(match.group(1))
            minor = int(match.group(2))
            patch = int(match.group(3) or 0)
            return major, minor, patch
    except Exception:
        pass
    return (1, 14, 0)


def _lcov_branch_rc(lcov_bin: str) -> str:
    """Return the branch coverage rc key supported by this lcov version."""
    major, _minor, _patch = _lcov_version_tuple(lcov_bin)
    if major <= 1:
        return "lcov_branch_coverage=1"
    return "branch_coverage=1"


def _lcov_ignore_errors(lcov_bin: str) -> str:
    """Return a conservative ``--ignore-errors`` value for the detected lcov."""
    major, _minor, _patch = _lcov_version_tuple(lcov_bin)
    if major <= 1:
        return LCOV_IGNORE_ERRORS_LEGACY
    return LCOV_IGNORE_ERRORS_MODERN


def _append_ignore_errors(args: List[str], lcov_bin: str) -> List[str]:
    """Append ``--ignore-errors`` only when supported/useful for this lcov."""
    ignore_errors = _lcov_ignore_errors(lcov_bin)
    if ignore_errors:
        args.extend(["--ignore-errors", ignore_errors])
    return args


def _lcov_common_rc_args(lcov_bin: str) -> List[str]:
    """Return version-compatible ``--rc`` arguments for lcov invocations."""
    args = ["--rc", f"max_message_count={lcov_max_message_count()}"]
    args.extend(["--rc", _lcov_branch_rc(lcov_bin)])
    major, _minor, _patch = _lcov_version_tuple(lcov_bin)
    if major >= 2:
        args.extend(["--rc", "check_data_consistency=0"])
    return args


def _run_lcov(
    lcov_bin: str,
    args: List[str],
    *,
    cwd: Optional[str] = None,
    timeout: Optional[int] = 600,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        [lcov_bin, *_lcov_common_rc_args(lcov_bin), *args],
        cwd=cwd,
        encoding="utf-8",
        text=True,
        capture_output=True,
        env=coverage_subprocess_env(),
        timeout=coverage_timeout(timeout),
    )


def parse_lcov_summary(text: str) -> Dict[str, Any]:
    """Parse ``lcov --summary`` output (stdout and/or stderr)."""
    overall = dict(EMPTY_OVERALL)
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or "no data found" in line.lower():
            continue

        matched = _SUMMARY_LINE.match(line)
        if matched:
            key = matched.group(1).lower()
            if key.startswith("line"):
                key = "lines"
            elif key.startswith("function"):
                key = "functions"
            else:
                key = "branches"
            overall[f"{key}_percent"] = float(matched.group(2))
            overall[f"{key}_hit"] = int(matched.group(3))
            overall[f"{key}_total"] = int(matched.group(4))
            continue

        prefix = None
        if line.startswith("lines......:"):
            prefix = "lines"
        elif line.startswith("functions..:"):
            prefix = "functions"
        elif line.startswith("branches...:"):
            prefix = "branches"
        if not prefix:
            continue
        try:
            parts = line.split()
            overall[f"{prefix}_percent"] = float(parts[1].replace("%", ""))
            overall[f"{prefix}_hit"] = int(parts[2].replace("(", ""))
            overall[f"{prefix}_total"] = int(parts[4])
        except (IndexError, ValueError):
            continue
    return overall


def parse_lcov_tracefile_totals(info_file: str) -> Dict[str, Any]:
    """Parse aggregate line/function/branch totals directly from an lcov tracefile."""
    totals = dict(EMPTY_OVERALL)
    brda_total = 0
    brda_hit = 0
    saw_brf = False

    try:
        with open(info_file, "r", encoding="utf-8", errors="replace") as f:
            for raw_line in f:
                line = raw_line.strip()
                if line.startswith("LH:"):
                    totals["lines_hit"] += int(line.split(":", 1)[1])
                elif line.startswith("LF:"):
                    totals["lines_total"] += int(line.split(":", 1)[1])
                elif line.startswith("FNH:"):
                    totals["functions_hit"] += int(line.split(":", 1)[1])
                elif line.startswith("FNF:"):
                    totals["functions_total"] += int(line.split(":", 1)[1])
                elif line.startswith("BRH:"):
                    totals["branches_hit"] += int(line.split(":", 1)[1])
                    saw_brf = True
                elif line.startswith("BRF:"):
                    totals["branches_total"] += int(line.split(":", 1)[1])
                    saw_brf = True
                elif line.startswith("BRDA:"):
                    parts = line.split(":", 1)[1].split(",")
                    if len(parts) >= 4:
                        brda_total += 1
                        taken = parts[3].strip()
                        if taken != "-":
                            try:
                                if int(taken) > 0:
                                    brda_hit += 1
                            except ValueError:
                                pass
    except OSError:
        return totals

    if not saw_brf and brda_total > 0:
        totals["branches_hit"] = brda_hit
        totals["branches_total"] = brda_total

    for key in ("lines", "functions", "branches"):
        hit = totals[f"{key}_hit"]
        total = totals[f"{key}_total"]
        if total > 0:
            totals[f"{key}_percent"] = round(hit / total * 100.0, 1)
    return totals


_GCOV_TAKEN_RE = re.compile(
    r"Taken\s+at\s+least\s+once:\s*([\d.]+)%\s+of\s+(\d+)",
    re.IGNORECASE,
)
_GCOV_BRANCHES_RE = re.compile(
    r"Branches\s+executed:\s*([\d.]+)%\s+of\s+(\d+)",
    re.IGNORECASE,
)


def collect_gcov_branch_totals(
    build_dir: str,
    *,
    gcov_bin: Optional[str] = None,
    max_files: int = 500,
) -> Dict[str, Any]:
    """Collect branch totals directly with gcov when lcov omits branch records."""
    totals = dict(EMPTY_OVERALL)
    if not build_dir or not os.path.isdir(build_dir):
        return totals

    gcov = resolve_gcov_bin(gcov_bin)
    gcno_files: List[str] = []
    for root, _dirs, files in os.walk(build_dir):
        for name in files:
            if name.endswith(".gcno"):
                gcno_files.append(os.path.join(root, name))
                if len(gcno_files) >= max_files:
                    break
        if len(gcno_files) >= max_files:
            break

    seen_outputs = set()
    for gcno in gcno_files:
        gcno_dir = os.path.dirname(gcno)
        try:
            result = subprocess.run(
                [gcov, "-b", "-c", "-o", gcno_dir, gcno],
                cwd=gcno_dir,
                encoding="utf-8",
                text=True,
                capture_output=True,
                env=coverage_subprocess_env(),
                timeout=coverage_timeout(120),
            )
        except (OSError, subprocess.TimeoutExpired):
            continue

        combined = (result.stdout or "") + "\n" + (result.stderr or "")
        if not combined.strip():
            continue
        # gcov may mention several included source files for one object. Counting
        # each output once avoids accidental duplication across repeated invocations.
        for block in combined.split("File "):
            if not block.strip():
                continue
            block_key = block[:200]
            if block_key in seen_outputs:
                continue
            seen_outputs.add(block_key)
            taken_match = _GCOV_TAKEN_RE.search(block)
            branches_match = _GCOV_BRANCHES_RE.search(block)
            if taken_match:
                pct = float(taken_match.group(1))
                total = int(taken_match.group(2))
                totals["branches_total"] += total
                totals["branches_hit"] += int(round(total * pct / 100.0))
            elif branches_match:
                total = int(branches_match.group(2))
                totals["branches_total"] += total

    total = int(totals["branches_total"])
    if total > 0:
        totals["branches_percent"] = round(totals["branches_hit"] / total * 100.0, 1)
    return totals


def _merge_missing_tracefile_totals(
    overall: Dict[str, Any],
    info_file: str,
    *,
    cwd: Optional[str] = None,
    gcov_bin: Optional[str] = None,
) -> Dict[str, Any]:
    trace_path = info_file
    if not os.path.isabs(trace_path) and cwd:
        trace_path = os.path.join(cwd, trace_path)
    trace_totals = parse_lcov_tracefile_totals(trace_path)
    for key in ("lines", "functions", "branches"):
        if int(overall.get(f"{key}_total", 0)) <= 0 and int(trace_totals.get(f"{key}_total", 0)) > 0:
            overall[f"{key}_hit"] = trace_totals[f"{key}_hit"]
            overall[f"{key}_total"] = trace_totals[f"{key}_total"]
            overall[f"{key}_percent"] = trace_totals[f"{key}_percent"]
    if int(overall.get("branches_total", 0)) <= 0 and cwd:
        gcov_totals = collect_gcov_branch_totals(cwd, gcov_bin=gcov_bin)
        if int(gcov_totals.get("branches_total", 0)) > 0:
            overall["branches_hit"] = gcov_totals["branches_hit"]
            overall["branches_total"] = gcov_totals["branches_total"]
            overall["branches_percent"] = gcov_totals["branches_percent"]
    return overall


def capture_coverage_info(
    build_dir: str,
    info_file: str,
    *,
    lcov_bin: Optional[str] = None,
    gcov_bin: Optional[str] = None,
    capture_directory: str = ".",
    base_directory: Optional[str] = None,
    quiet: bool = True,
    no_external: bool = True,
) -> subprocess.CompletedProcess:
    """Run ``lcov --capture`` and write ``info_file`` (cwd=build_dir)."""
    lcov = resolve_lcov_bin(lcov_bin)
    gcov = resolve_gcov_bin(gcov_bin)
    info_name = os.path.basename(info_file)
    args = [
        "--capture",
        "--directory",
        capture_directory,
    ]
    if base_directory:
        args.extend(["--base-directory", base_directory])
    if no_external:
        args.append("--no-external")
    args.extend(["--output-file", info_name, "--gcov-tool", gcov])
    _append_ignore_errors(args, lcov)
    if quiet:
        args.append("--quiet")
    return _run_lcov(lcov, args, cwd=build_dir)


def summarize_coverage_info(
    info_file: str,
    *,
    lcov_bin: Optional[str] = None,
    gcov_bin: Optional[str] = None,
    cwd: Optional[str] = None,
) -> Tuple[Dict[str, Any], str]:
    """Run ``lcov --summary`` and parse the result."""
    lcov = resolve_lcov_bin(lcov_bin)
    info_name = os.path.basename(info_file)
    summary_args = ["--summary", info_name]
    _append_ignore_errors(summary_args, lcov)
    result = _run_lcov(
        lcov,
        summary_args,
        cwd=cwd,
        timeout=coverage_timeout(120),
    )
    combined = (result.stdout or "") + "\n" + (result.stderr or "")
    if result.returncode == 0:
        overall = parse_lcov_summary(combined)
        overall = _merge_missing_tracefile_totals(
            overall,
            info_name,
            cwd=cwd,
            gcov_bin=gcov_bin,
        )
        if int(overall.get("lines_total", 0)) > 0:
            return overall, combined

    if combined:
        overall = parse_lcov_summary(combined)
        return _merge_missing_tracefile_totals(
            overall,
            info_name,
            cwd=cwd,
            gcov_bin=gcov_bin,
        ), combined
    raise RuntimeError(f"lcov summary failed: {(result.stderr or result.stdout or '')[:500]}")


def capture_and_summarize_shell(
    build_dir: str,
    info_name: str,
    *,
    lcov_bin: Optional[str] = None,
    gcov_bin: Optional[str] = None,
    capture_directory: str = ".",
    base_directory: Optional[str] = None,
    no_external: bool = True,
) -> Tuple[Dict[str, Any], str]:
    """Capture and summarize coverage without shell string interpolation."""
    lcov = resolve_lcov_bin(lcov_bin)
    gcov = resolve_gcov_bin(gcov_bin)
    common_args = [*_lcov_common_rc_args(lcov)]
    _append_ignore_errors(common_args, lcov)
    capture_cmd = [
        lcov,
        "--capture",
        "--directory",
        capture_directory,
        "--output-file",
        info_name,
        "--quiet",
    ]
    if base_directory:
        capture_cmd.extend(["--base-directory", base_directory])
    if no_external:
        capture_cmd.append("--no-external")
    capture_cmd.extend(common_args)
    capture_cmd.extend(["--gcov-tool", gcov])
    capture_result = subprocess.run(
        capture_cmd,
        cwd=build_dir,
        encoding="utf-8",
        text=True,
        capture_output=True,
        env=coverage_subprocess_env(),
        timeout=coverage_timeout(120),
    )
    capture_output = (capture_result.stdout or "") + "\n" + (capture_result.stderr or "")
    if capture_result.returncode != 0:
        raise RuntimeError(
            f"lcov capture failed (code={capture_result.returncode}): {capture_output[:500]}"
        )
    summary_cmd = [lcov, "--summary", info_name, *common_args]
    summary_result = subprocess.run(
        summary_cmd,
        cwd=build_dir,
        encoding="utf-8",
        text=True,
        capture_output=True,
        env=coverage_subprocess_env(),
        timeout=coverage_timeout(30),
    )
    summary_output = (summary_result.stdout or "") + "\n" + (summary_result.stderr or "")
    combined = capture_output + "\n" + summary_output
    if summary_result.returncode != 0:
        raise RuntimeError(
            f"lcov summary failed (code={summary_result.returncode}): {summary_output[:500]}"
        )
    overall = parse_lcov_summary(combined)
    overall = _merge_missing_tracefile_totals(
        overall,
        info_name,
        cwd=build_dir,
        gcov_bin=gcov_bin,
    )
    return overall, combined


def list_coverage_info(
    info_file: str,
    *,
    lcov_bin: Optional[str] = None,
    cwd: Optional[str] = None,
) -> subprocess.CompletedProcess:
    lcov = resolve_lcov_bin(lcov_bin)
    info_name = os.path.basename(info_file)
    list_args = ["--list", info_name]
    _append_ignore_errors(list_args, lcov)
    return _run_lcov(
        lcov,
        list_args,
        cwd=cwd,
        timeout=coverage_timeout(120),
    )


def count_gcda_files(build_dir: str) -> int:
    """Count .gcda files under build_dir (best-effort, cross-platform)."""
    count = 0
    for root, _dirs, files in os.walk(build_dir):
        for name in files:
            if name.endswith(".gcda"):
                count += 1
    return count
