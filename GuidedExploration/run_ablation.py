"""GuidedExploration ablation runner for phase-level coverage comparisons."""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from copy import deepcopy
from typing import Any, Dict, List

from GuidedExploration.run import load_config


DBMS_LIST = ("duckdb", "sqlite", "postgresql")
CONFIG_PATH = "config/config.yaml"


SCENARIOS: Dict[str, Dict[str, Any]] = {
    "skip_both": {
        "label": "NoPhase1NoPhase2",
        "guided": {
            "skip_generation": True,
            "skip_mutation": True,
        },
    },
    "generation_only": {
        "label": "Phase1Only",
        "guided": {
            "skip_generation": False,
            "skip_mutation": True,
        },
    },
    "mutation_only": {
        "label": "Phase2Only",
        "guided": {
            "skip_generation": True,
            "skip_mutation": False,
            "skip_generation_seed_source": "curated",
        },
    },
}


def _resolve_repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _resolve_config_path(repo_root: str) -> str:
    return os.path.join(repo_root, CONFIG_PATH)


def _scenario_output_folder(repo_root: str, output_root: str, dbms: str, scenario: str) -> str:
    base = output_root if os.path.isabs(output_root) else os.path.join(repo_root, output_root)
    return os.path.join(base, dbms, scenario)


def _coverage_row(summary: Any, *, dbms: str, scenario: str, config_path: str) -> Dict[str, Any]:
    coverage = (summary.coverage or {})
    overall = coverage.get("overall") or {}
    return {
        "dbms": dbms,
        "scenario": scenario,
        "config_path": config_path,
        "run_dir": summary.run_dir,
        "elapsed_sec": round(float(summary.elapsed_sec), 3),
        "stop_reason": summary.stop_reason,
        "generation_iterations": int(summary.generation_iterations),
        "mutation_rounds": int(summary.mutation_rounds),
        "initial_sql_count": int(summary.initial_sql_count),
        "initial_safe_count": int(summary.initial_safe_count),
        "mutated_sql_count": int(summary.mutated_sql_count),
        "coverage_complete": bool(coverage.get("coverage_complete")),
        "collection_ok": bool(coverage.get("collection_ok")),
        "lines_hit": int(overall.get("lines_hit", 0)),
        "lines_total": int(overall.get("lines_total", 0)),
        "lines_percent": float(overall.get("lines_percent", 0.0)),
        "functions_hit": int(overall.get("functions_hit", 0)),
        "functions_total": int(overall.get("functions_total", 0)),
        "functions_percent": float(overall.get("functions_percent", 0.0)),
        "branches_hit": int(overall.get("branches_hit", 0)),
        "branches_total": int(overall.get("branches_total", 0)),
        "branches_percent": float(overall.get("branches_percent", 0.0)),
    }


def _write_json(path: str, payload: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


def _write_csv(path: str, rows: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    headers = [
        "dbms",
        "scenario",
        "model_name",
        "config_path",
        "run_dir",
        "elapsed_sec",
        "stop_reason",
        "generation_iterations",
        "mutation_rounds",
        "initial_sql_count",
        "initial_safe_count",
        "mutated_sql_count",
        "coverage_complete",
        "collection_ok",
        "lines_hit",
        "lines_total",
        "lines_percent",
        "functions_hit",
        "functions_total",
        "functions_percent",
        "branches_hit",
        "branches_total",
        "branches_percent",
    ]
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run phase-level ablation experiments for GuidedExploration.",
    )
    parser.add_argument(
        "--dbms",
        nargs="+",
        choices=("all", "duckdb", "sqlite", "postgresql"),
        default=["all"],
        help="Target DBMSs. Default: all.",
    )
    parser.add_argument(
        "--scenario",
        nargs="+",
        choices=tuple(SCENARIOS.keys()),
        default=list(SCENARIOS.keys()),
        help="Ablation scenarios to run.",
    )
    parser.add_argument(
        "--output-root",
        default="outputs/ablation",
        help="Root folder for ablation matrix summaries.",
    )
    parser.add_argument(
        "--coverage-interval",
        type=int,
        help="Optional override for fuzzing.coverage_interval in every run.",
    )
    parser.add_argument(
        "--model-name",
        default="Qwen/Qwen2.5-7B-Instruct",
        help="Override llm.model_name for every ablation run. Default: Qwen/Qwen2.5-7B-Instruct",
    )
    args = parser.parse_args()

    repo_root = _resolve_repo_root()
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)

    from GuidedExploration.pipeline import GuidedExplorationPipeline

    dbms_list = list(DBMS_LIST) if "all" in args.dbms else list(args.dbms)
    scenario_list = list(args.scenario)

    batch_stamp = time.strftime("%Y%m%d_%H%M%S")
    matrix_root = os.path.join(repo_root, args.output_root, f"guided_phase_ablation_{batch_stamp}")
    os.makedirs(matrix_root, exist_ok=True)

    rows: List[Dict[str, Any]] = []
    failures: List[Dict[str, Any]] = []

    for dbms in dbms_list:
        config_path = _resolve_config_path(repo_root)
        for scenario in scenario_list:
            scenario_cfg = SCENARIOS[scenario]
            print(
                f"[Ablation] dbms={dbms} | scenario={scenario} | config={config_path} | model={args.model_name}"
            )
            try:
                config = load_config(config_path, dbms)
                config = deepcopy(config)
                if args.coverage_interval is not None:
                    config.setdefault("fuzzing", {})["coverage_interval"] = int(args.coverage_interval)
                config.setdefault("llm", {})["model_name"] = str(args.model_name)
                config.setdefault("fuzzing", {})["output_folder"] = _scenario_output_folder(
                    repo_root,
                    args.output_root,
                    dbms,
                    scenario,
                )
                guided = config.setdefault("guided_exploration", {})
                guided.update(deepcopy(scenario_cfg["guided"]))
                guided["ablation_mode"] = scenario

                summary = GuidedExplorationPipeline(config).run()
                row = _coverage_row(
                    summary,
                    dbms=dbms,
                    scenario=scenario,
                    config_path=config_path,
                )
                row["model_name"] = str(args.model_name)
                rows.append(row)
            except Exception as exc:
                failure = {
                    "dbms": dbms,
                    "scenario": scenario,
                    "config_path": config_path,
                    "model_name": str(args.model_name),
                    "error": str(exc),
                }
                failures.append(failure)
                rows.append(
                    {
                        "dbms": dbms,
                        "scenario": scenario,
                        "config_path": config_path,
                        "model_name": str(args.model_name),
                        "run_dir": "",
                        "elapsed_sec": 0.0,
                        "stop_reason": "ablation_runner_exception",
                        "generation_iterations": 0,
                        "mutation_rounds": 0,
                        "initial_sql_count": 0,
                        "initial_safe_count": 0,
                        "mutated_sql_count": 0,
                        "coverage_complete": False,
                        "collection_ok": False,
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
                )

    payload = {
        "batch_stamp": batch_stamp,
        "dbms": dbms_list,
        "scenarios": scenario_list,
        "model_name": str(args.model_name),
        "rows": rows,
        "failures": failures,
    }
    _write_json(os.path.join(matrix_root, "ablation_matrix.json"), payload)
    _write_csv(os.path.join(matrix_root, "ablation_matrix.csv"), rows)

    print(f"[Ablation] summary_json={os.path.join(matrix_root, 'ablation_matrix.json')}")
    print(f"[Ablation] summary_csv={os.path.join(matrix_root, 'ablation_matrix.csv')}")
    if failures:
        print(f"[Ablation] failures={len(failures)}")


if __name__ == "__main__":
    main()
