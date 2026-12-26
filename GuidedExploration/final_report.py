"""Format and print the end-of-run Final Report."""
from __future__ import annotations

from typing import Any, Dict, List, Optional


def _rate(success: int, total: int) -> float:
    return (success / total * 100.0) if total > 0 else 0.0


def _count_phase_stats(records: List[Dict[str, Any]]) -> Dict[str, int]:
    gen_total = gen_safe = mut_total = mut_safe = 0
    for r in records:
        phase = r.get("phase", "")
        result = r.get("result", "")
        if phase == "generate":
            gen_total += 1
            if result == "SAFE":
                gen_safe += 1
        elif phase in {"mutate", "duckdb_force", "sqlite_force", "sqlite_probe"}:
            mut_total += 1
            if result == "SAFE":
                mut_safe += 1
    return {
        "gen_total": gen_total,
        "gen_safe": gen_safe,
        "mut_total": mut_total,
        "mut_safe": mut_safe,
    }


def format_final_report(
    *,
    elapsed_sec: float,
    stop_reason: str,
    run_dir: str,
    records: List[Dict[str, Any]],
    initial_sql_count: int,
    initial_safe_count: int,
    mutated_sql_count: int,
    mutation_rounds: int,
    coverage: Optional[Dict[str, Any]] = None,
) -> str:
    """Build Final Report text (matches legacy TestDBMS style)."""
    stats = _count_phase_stats(records)
    gen_total = initial_sql_count or stats["gen_total"]
    gen_safe = initial_safe_count if initial_safe_count >= 0 else stats["gen_safe"]
    mut_total = stats["mut_total"]
    mut_safe = stats["mut_safe"] if mut_total else mutated_sql_count

    overall = (coverage or {}).get("overall") or {}
    lines_pct = float(overall.get("lines_percent", 0))
    lines_hit = int(overall.get("lines_hit", 0))
    lines_total = int(overall.get("lines_total", 0))
    branches_pct = float(overall.get("branches_percent", 0))
    branches_hit = int(overall.get("branches_hit", 0))
    branches_total = int(overall.get("branches_total", 0))
    funcs_pct = float(overall.get("functions_percent", 0))
    funcs_hit = int(overall.get("functions_hit", 0))
    funcs_total = int(overall.get("functions_total", 0))
    has_coverage = lines_total > 0 or branches_total > 0
    coverage_complete = bool((coverage or {}).get("coverage_complete"))
    branch_coverage_ok = bool((coverage or {}).get("branch_coverage_ok"))
    history_count = len((coverage or {}).get("history") or [])

    sep = "=" * 70
    lines = [
        "",
        sep,
        "Final Report",
        sep,
        f"⏱  Time: {elapsed_sec:.2f} seconds",
        f"   Stop reason: {stop_reason}",
        f"   Mutation rounds: {mutation_rounds}",
        "",
        "📊 Generation Phase",
        f"   - Generated: {gen_total}",
        f"   - Successful: {gen_safe}",
        f"   - Success rate: {_rate(gen_safe, gen_total):.1f}%",
        "",
        "📊 Mutation Phase",
        f"   - Mutated: {mut_total}",
        f"   - Successful: {mut_safe}",
        f"   - Success rate: {_rate(mut_safe, mut_total):.1f}%",
        "",
        "☑ Coverage",
    ]
    if has_coverage:
        lines.extend(
            [
                f"   - Total branch coverage: {branches_pct:.1f}% ({branches_hit:,}/{branches_total:,})",
                f"   - Line coverage: {lines_pct:.1f}% ({lines_hit:,}/{lines_total:,})",
            ]
        )
        if funcs_total > 0:
            lines.append(
                f"   - Function coverage: {funcs_pct:.1f}% ({funcs_hit:,}/{funcs_total:,})"
            )
        lines.append(f"   - Coverage complete: {'yes' if coverage_complete else 'no'}")
        lines.append(f"   - Coverage samples: {history_count}")
        if not branch_coverage_ok:
            lines.append("   - Warning: branch coverage totals are missing")
    else:
        lines.append("   - Warning: No coverage data collected")

    lines.extend(
        [
            "",
            f"📁 Output directory: {run_dir}",
            "✓ Knowledge base and error experience saved",
            sep,
            "",
        ]
    )
    return "\n".join(lines)


def print_final_report(logger: Any, text: str) -> None:
    """Print report to stdout and log file."""
    print(text)
    if not logger:
        return
    for line in text.splitlines():
        if line.strip():
            logger.info(line)
