"""Coverage tracking for GuidedExploration pipeline."""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from TestDBMS.coverage.lcov_utils import EMPTY_OVERALL, count_gcda_files


def _load_collector(dbms_type: str):
    if dbms_type == "duckdb":
        from TestDBMS.coverage.duckdb_coverage_collector import get_all_coverage

        return get_all_coverage
    if dbms_type == "postgresql":
        from TestDBMS.coverage.postgresql_coverage_collector import get_all_coverage

        return get_all_coverage
    if dbms_type == "sqlite":
        from TestDBMS.coverage.sqlite_coverage_collector import get_all_coverage

        return get_all_coverage
    return None


class CoverageTracker:
    """Track SQL executions; collect coverage per mutation round and at the end."""

    def __init__(
        self,
        target: Any,
        dbms_type: str,
        run_dir: str,
        *,
        lcov_path: Optional[str] = None,
        logger: Any = None,
    ):
        self.target = target
        self.dbms_type = dbms_type
        self.run_dir = run_dir
        self.lcov_path = lcov_path
        self.logger = logger
        self.build_dir = getattr(target, "coverage_build_dir", None)
        self._collector = _load_collector(dbms_type)
        self.query_count = 0
        self.last_overall: Dict[str, Any] = dict(EMPTY_OVERALL)
        self.last_modules: Dict[str, Any] = {}
        self.history: List[Dict[str, Any]] = []
        self._enabled = bool(
            self._collector
            and self.build_dir
            and os.path.isdir(self.build_dir)
        )

    def _log(self, level: str, msg: str) -> None:
        if not self.logger:
            return
        fn = getattr(self.logger, level, None)
        if callable(fn):
            fn(msg)

    def record_query(self) -> None:
        """Record one SQL execution (lcov is collected per mutation round)."""
        self.query_count += 1

    def reset_runtime_counters(self, *, reason: str = "") -> int:
        """Delete runtime coverage artifacts so a run starts from a clean state."""
        if not self.build_dir or not os.path.isdir(self.build_dir):
            self._log("info", "Coverage reset skipped: build_dir is not available")
            return 0
        removed = 0
        errors = 0
        for root, _dirs, files in os.walk(self.build_dir):
            for name in files:
                if not name.endswith(".gcda"):
                    continue
                path = os.path.join(root, name)
                try:
                    os.remove(path)
                    removed += 1
                except OSError:
                    errors += 1
        for stale_name in (
            "coverage.info",
            "coverage_all.info",
            "coverage_filtered.info",
        ):
            stale_path = os.path.join(self.build_dir, stale_name)
            if not os.path.exists(stale_path):
                continue
            try:
                os.remove(stale_path)
                removed += 1
            except OSError:
                errors += 1
        self.last_overall = dict(EMPTY_OVERALL)
        self.last_modules = {}
        self.history.clear()
        self.query_count = 0
        note = f" | reason={reason}" if reason else ""
        self._log(
            "info",
            f"Coverage runtime counters reset: removed_gcda={removed} "
            f"errors={errors} build_dir={self.build_dir}{note}",
        )
        return removed

    def gcda_snapshot(self) -> Dict[str, Any]:
        """Return a small fingerprint of .gcda state under build_dir."""
        snapshot: Dict[str, Any] = {
            "count": 0,
            "latest_mtime": 0.0,
            "latest_path": "",
            "total_size": 0,
        }
        if not self.build_dir or not os.path.isdir(self.build_dir):
            return snapshot
        for root, _dirs, files in os.walk(self.build_dir):
            for name in files:
                if not name.endswith(".gcda"):
                    continue
                path = os.path.join(root, name)
                try:
                    stat = os.stat(path)
                except OSError:
                    continue
                snapshot["count"] += 1
                snapshot["total_size"] += int(stat.st_size)
                mtime = float(stat.st_mtime)
                if mtime > float(snapshot["latest_mtime"]):
                    snapshot["latest_mtime"] = mtime
                    snapshot["latest_path"] = path
        if snapshot["latest_mtime"]:
            snapshot["latest_age_sec"] = round(time.time() - float(snapshot["latest_mtime"]), 3)
        else:
            snapshot["latest_age_sec"] = None
        return snapshot

    def coverage_artifact_inventory(self) -> Dict[str, Any]:
        """Return a compact inventory of build-time/runtime coverage artifacts."""
        inventory: Dict[str, Any] = {
            "build_dir": self.build_dir,
            "gcno_count": 0,
            "gcda_count": 0,
            "gcno_files": [],
            "gcda_files": [],
            "compiled_units": [],
        }
        if not self.build_dir or not os.path.isdir(self.build_dir):
            return inventory

        gcno_names: List[str] = []
        gcda_names: List[str] = []
        compiled_units = set()
        for root, _dirs, files in os.walk(self.build_dir):
            for name in files:
                if not (name.endswith(".gcno") or name.endswith(".gcda")):
                    continue
                rel_path = os.path.relpath(os.path.join(root, name), self.build_dir).replace("\\", "/")
                stem = name.rsplit(".", 1)[0]
                if stem:
                    compiled_units.add(stem)
                if name.endswith(".gcno"):
                    inventory["gcno_count"] += 1
                    gcno_names.append(rel_path)
                else:
                    inventory["gcda_count"] += 1
                    gcda_names.append(rel_path)

        inventory["gcno_files"] = sorted(gcno_names)[:12]
        inventory["gcda_files"] = sorted(gcda_names)[:12]
        inventory["compiled_units"] = sorted(compiled_units)[:12]
        return inventory

    def branch_hits(self) -> int:
        return int(self.last_overall.get("branches_hit", 0))

    def branch_delta(self, previous: int) -> int:
        current = self.branch_hits()
        if previous < 0:
            return 0
        return current - previous

    def guidance_metric(self) -> Tuple[str, int]:
        """Return the coverage signal used for adaptive feedback."""
        if int(self.last_overall.get("branches_total", 0)) > 0:
            return "branches", int(self.last_overall.get("branches_hit", 0))
        return "lines", int(self.last_overall.get("lines_hit", 0))

    def guidance_hits(self) -> int:
        return self.guidance_metric()[1]

    def collect(self, *, label: str = "") -> Dict[str, Any]:
        """Run lcov collection once."""
        if not self._enabled:
            return {
                "overall": dict(EMPTY_OVERALL),
                "modules": {},
                "ok": False,
                "complete": False,
            }

        try:
            collect_timeout = getattr(self.target, "coverage_collect_timeout", None)
            old_timeout = os.environ.get("GE_LCOV_TIMEOUT")
            if collect_timeout is not None:
                os.environ["GE_LCOV_TIMEOUT"] = str(collect_timeout)
            if label:
                timeout_note = ""
                if collect_timeout is not None:
                    timeout_note = (
                        ", timeout=unlimited"
                        if int(collect_timeout) <= 0
                        else f", timeout={collect_timeout}s"
                    )
                self._log(
                    "info",
                    f"Collecting coverage [{label}] from {self.build_dir}{timeout_note}...",
                )
            kwargs: Dict[str, Any] = {"build_dir": self.build_dir}
            if self.lcov_path:
                kwargs["lcov_path"] = self.lcov_path
            gcov_path = getattr(self.target, "gcov_path", None)
            if gcov_path:
                kwargs["gcov_path"] = gcov_path
            collect_script = getattr(self.target, "coverage_collect_script", None)
            if collect_script:
                kwargs["collect_script"] = collect_script
            data = self._collector(**kwargs) or {}
            overall = data.get("overall") or dict(EMPTY_OVERALL)
            modules = data.get("modules") or {}
            self.last_overall = overall
            self.last_modules = modules
            lines_total = int(overall.get("lines_total", 0))
            functions_total = int(overall.get("functions_total", 0))
            branches_total = int(overall.get("branches_total", 0))
            ok = lines_total > 0
            complete = ok and functions_total > 0 and branches_total > 0
            snapshot = {
                "label": label,
                "query_count": self.query_count,
                "gcda_files": count_gcda_files(self.build_dir),
                "overall": overall,
                "modules": {
                    name: {"lines_percent": m.get("percent", 0.0)}
                    for name, m in sorted(modules.items())
                },
            }
            if label:
                self.history.append(snapshot)
            if label:
                self._log(
                    "info",
                    f"Coverage [{label}]: "
                    f"lines={overall.get('lines_percent', 0):.1f}% "
                    f"({overall.get('lines_hit', 0):,}/{overall.get('lines_total', 0):,}) | "
                    f"branches={overall.get('branches_hit', 0):,}/"
                    f"{overall.get('branches_total', 0):,} "
                    f"({overall.get('branches_percent', 0):.1f}%)",
                )
                if ok and branches_total == 0:
                    self._log(
                        "info",
                        "Coverage warning: line/function data was collected, but branch totals are 0. "
                        "Check branch_coverage=1, gcov version, and coverage build flags.",
                    )
            if not ok and snapshot["gcda_files"] > 0:
                self._log(
                    "info",
                    f"Coverage warning: {snapshot['gcda_files']} .gcda files but lcov parsed 0 lines - "
                    f"check lcov_path ({self.lcov_path or 'auto'})",
                )
            if not ok and data.get("error"):
                self._log("info", f"Coverage collection failed: {data['error']}")
            return {
                "overall": overall,
                "modules": modules,
                "ok": ok,
                "complete": complete,
                "error": data.get("error"),
            }
        except Exception as exc:
            self._log("info", f"Coverage collection failed: {exc}")
            return {
                "overall": dict(EMPTY_OVERALL),
                "modules": {},
                "ok": False,
                "complete": False,
                "error": str(exc),
            }
        finally:
            collect_timeout = getattr(self.target, "coverage_collect_timeout", None)
            if collect_timeout is not None:
                if old_timeout is None:
                    os.environ.pop("GE_LCOV_TIMEOUT", None)
                else:
                    os.environ["GE_LCOV_TIMEOUT"] = old_timeout

    def collect_round(self, round_label: str) -> Dict[str, Any]:
        """Collect coverage at the end of a mutation round."""
        return self.collect(label=round_label)

    def collect_final(self) -> Dict[str, Any]:
        """Collect coverage after all tests and write report artifacts."""
        self._log("info", "=" * 70)
        self._log("info", f"Collecting final coverage ({self.query_count} SQL executions)...")
        self._log("info", "=" * 70)

        result = self.collect(label="final")
        overall = result.get("overall") or dict(EMPTY_OVERALL)
        modules = result.get("modules") or {}
        gcda_n = count_gcda_files(self.build_dir) if self.build_dir else 0

        report = {
            "dbms_type": self.dbms_type,
            "build_dir": self.build_dir,
            "query_count": self.query_count,
            "gcda_files": gcda_n,
            "overall": overall,
            "modules": modules,
            "history": self.history,
            "collection_ok": bool(result.get("ok")),
            "coverage_complete": bool(result.get("complete")),
            "branch_coverage_ok": int(overall.get("branches_total", 0)) > 0,
        }
        if result.get("error"):
            report["error"] = result["error"]
        if self.build_dir:
            pg_diag_log = os.path.join(self.build_dir, "postgresql_coverage_diagnostics.log")
            if os.path.isfile(pg_diag_log):
                report["collector_diagnostics_log"] = pg_diag_log

        cov_dir = os.path.join(self.run_dir, "03_coverage")
        os.makedirs(cov_dir, exist_ok=True)
        with open(os.path.join(cov_dir, "coverage_final.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)

        self._write_text_report(os.path.join(cov_dir, "coverage_report.txt"), report)
        return report

    @staticmethod
    def _write_text_report(path: str, report: Dict[str, Any]) -> None:
        overall = report.get("overall") or {}
        modules = report.get("modules") or {}
        lines = [
            "=" * 60,
            "GuidedExploration Coverage Report",
            "=" * 60,
            "",
            f"DBMS: {report.get('dbms_type', '?')}",
            f"Build dir: {report.get('build_dir', '?')}",
            f"SQL executions: {report.get('query_count', 0)}",
            f".gcda files: {report.get('gcda_files', 0)}",
            f"Coverage complete: {bool(report.get('coverage_complete'))}",
            f"Branch coverage available: {bool(report.get('branch_coverage_ok'))}",
            "",
            "Overall coverage:",
            f"  Lines:     {overall.get('lines_hit', 0):,}/{overall.get('lines_total', 0):,} "
            f"({overall.get('lines_percent', 0):.1f}%)",
            f"  Functions: {overall.get('functions_hit', 0):,}/{overall.get('functions_total', 0):,} "
            f"({overall.get('functions_percent', 0):.1f}%)",
            f"  Branches:  {overall.get('branches_hit', 0):,}/{overall.get('branches_total', 0):,} "
            f"({overall.get('branches_percent', 0):.1f}%)",
            "",
            "Module line coverage:",
        ]
        for name, data in sorted(modules.items(), key=lambda x: x[1].get("percent", 0), reverse=True):
            if not isinstance(data, dict):
                continue
            total = int(data.get("lines_total", 0))
            if total <= 0:
                continue
            lines.append(
                f"  {name:12s}: {data.get('percent', 0):5.1f}% "
                f"({data.get('lines_hit', 0):,}/{total:,})"
            )
        if report.get("error"):
            lines.extend(["", f"Error: {report['error']}"])
        if report.get("collector_diagnostics_log"):
            lines.extend(["", f"Collector diagnostics: {report['collector_diagnostics_log']}"])
        lines.append("=" * 60)
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
