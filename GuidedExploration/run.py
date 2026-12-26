"""Command line entry point for RACE-ART / GuidedExploration.

A single configuration file (``config/config.yaml``) describes the whole
pipeline.  The target DBMS is selected with ``--dbms``; the loader then

  1. expands ``${dbms}`` placeholders,
  2. merges ``target.targets.<dbms>`` into ``target`` and
     ``guided_exploration.targets.<dbms>`` into ``guided_exploration``, and
  3. normalizes the dialect-agnostic setting names (``recovery_max_cases``,
     ``force_exploration`` ...) onto the internal, targeting-specific keys that
     the engine consumes.

The result is one search configuration for every target: there is no separate
per-database configuration file to keep in sync.
"""
from __future__ import annotations

import argparse
import copy
import os
import sys

DEFAULT_CONFIG = "config/config.yaml"
DBMS_CHOICES = ("duckdb", "postgresql", "sqlite")

# Fallbacks used only when a key is absent from the configuration file.
DEFAULT_GUIDED_EXPLORATION = {
    "generation_max_iterations": 900,
    "generation_saturation_window": 300,
    "generation_temperature": 0.15,
    "mutation_stagnation_rounds": 3,
    "mutation_stagnation_check_interval": 300,
    "mutation_min_coverage_growth": 1,
    "mutation_min_attempts_before_stagnation": 300,
    "mutation_seed_mode": "safe_only",
    "mutation_seed_gain_alpha": 0.30,
    "mutation_temperature": 0.15,
    "generation_mode": "guided",
    "selection_mode": "interleaved",
    "mutation_mode": "mcts_rule",
    "mutation_max_attempts": 600,
    "mutation_max_runtime_seconds": 14400,
    "mutation_max_queue_size": 128,
    "max_tokens_generate": 1024,
    "max_tokens_mutate": 2048,
    "error_memory_max_items": 15,
    "composite_feature_probability": 0.72,
    "specific_partition_probability": 0.5,
    "mutation_rule_combo_probability": 0.35,
    "mutation_rule_combo_size": 2,
    "mutation_query_combo_boost": 0.15,
    "mutation_dql_combo_penalty": 0.25,
    "mutation_ddl_combo_penalty": 0.05,
    "mutation_rule_exploration_probability": 0.45,
    "mutation_branch_focus_after_stagnation": 2,
    "mutation_deep_rule_probability": 0.55,
    "mutation_rule_max_examples": 3,
    "rotate_region_after_cycle": True,
    "skip_generation": False,
    "skip_mutation": False,
    "use_forced_generation_seeds": True,
    "generation_recovery": True,
    "mutation_recovery": True,
    "recovery_max_cases": 64,
}

# Generic setting name -> internal key consumed by the engine.  A generic name
# applies to every target; the engine keeps its historical, target-prefixed
# keys internally.
_GENERIC_KEY_MAP = {
    "generation_recovery": "{dbms}_generation_recovery",
    "mutation_recovery": "{dbms}_mutation_recovery",
    "recovery_max_cases": "{dbms}_recovery_max_cases",
    "forced_seed_revisit_interval": "postgresql_forced_seed_revisit_interval",
    "visit_all_functional_regions_first": "duckdb_visit_all_functional_regions_first",
    "force_exploration": "mutation_{dbms}_force_exploration",
    "force_max_cases": "mutation_{dbms}_force_max_cases",
    "coverage_probe": "mutation_{dbms}_coverage_probe",
    "short_sprint_mode": "sqlite_short_sprint_mode",
    "short_sprint_cases": "sqlite_short_sprint_cases",
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _expand_dbms(node, dbms: str):
    """Recursively expand ``${dbms}`` in every string value."""
    if isinstance(node, dict):
        return {k: _expand_dbms(v, dbms) for k, v in node.items()}
    if isinstance(node, list):
        return [_expand_dbms(v, dbms) for v in node]
    if isinstance(node, str):
        return node.replace("${dbms}", dbms)
    return node


def _apply_target(config: dict, dbms: str) -> dict:
    """Merge the selected target block and normalize the setting names."""
    target = config.setdefault("target", {})
    per_target = (target.get("targets") or {}).get(dbms) or {}
    if per_target:
        target.update(copy.deepcopy(per_target))

    guided = config.setdefault("guided_exploration", {})
    guided_override = (guided.get("targets") or {}).get(dbms) or {}
    if guided_override:
        guided.update(copy.deepcopy(guided_override))

    for generic, internal in _GENERIC_KEY_MAP.items():
        if generic not in guided:
            continue
        key = internal.format(dbms=dbms)
        guided.setdefault(key, guided[generic])

    # Optional per-target blocks are only used by the loader.
    target.pop("targets", None)
    guided.pop("targets", None)
    return config


def load_config(path: str, dbms: str | None = None) -> dict:
    """Load the unified YAML configuration for ``dbms``.

    ``extends`` is still honoured so that a small overlay file can be layered
    on top of the unified configuration when running a single experiment.
    """
    import yaml

    cfg_dir = os.path.dirname(os.path.abspath(path))
    with open(path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}

    extends = cfg.pop("extends", None)
    if extends:
        base_path = (
            extends if os.path.isabs(extends) else os.path.normpath(os.path.join(cfg_dir, extends))
        )
        base = load_config(base_path, dbms)
        cfg = _deep_merge(base, cfg)

    selected = dbms or (cfg.get("target") or {}).get("dbms_type") or "duckdb"
    if selected not in DBMS_CHOICES:
        raise ValueError(f"Unsupported dbms_type: {selected} (expected one of {DBMS_CHOICES})")

    cfg = _expand_dbms(cfg, selected)
    cfg.setdefault("target", {})["dbms_type"] = selected
    cfg = _apply_target(cfg, selected)

    guided = cfg.get("guided_exploration") or {}
    for key, val in DEFAULT_GUIDED_EXPLORATION.items():
        guided.setdefault(key, val)
    cfg["guided_exploration"] = guided

    target = cfg["target"]
    if "documentation_folder" not in target:
        raise ValueError(
            f"Config must define target.documentation_folder "
            f"(e.g. config/documentation/duckdb). Missing in: {path}"
        )
    if not target.get("documentation_folder") or not os.path.isdir(target["documentation_folder"]):
        raise ValueError(
            f"Documentation folder not found: {target.get('documentation_folder')}. "
            f"Run from the repository root or fix target.documentation_folder."
        )

    _resolve_api_key(cfg)
    return cfg


def _resolve_api_key(cfg: dict) -> None:
    """The API key always comes from the environment, never from the file."""
    llm = cfg.setdefault("llm", {})
    env_key = os.environ.get("RACE_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if env_key:
        llm["api_key"] = env_key
    llm["api_base_url"] = (
        os.environ.get("RACE_API_BASE") or llm.get("api_base_url") or "https://api.openai.com/v1"
    )
    llm["model_name"] = os.environ.get("RACE_MODEL") or llm.get("model_name") or "gpt-4o-mini"
    if not llm.get("api_key"):
        raise ValueError(
            "No LLM API key found. Export RACE_API_KEY (or OPENAI_API_KEY) before running."
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="RACE-ART (GuidedExploration): two-phase LLM-based DBMS fuzzing"
    )
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG,
        help=f"Unified configuration file (default: {DEFAULT_CONFIG})",
    )
    parser.add_argument(
        "--dbms",
        choices=DBMS_CHOICES,
        help="Target DBMS; overrides target.dbms_type in the configuration file",
    )
    parser.add_argument(
        "--coverage-interval",
        type=int,
        help="Override fuzzing.coverage_interval (e.g. 300)",
    )
    parser.add_argument(
        "--generation-mode",
        choices=("guided", "simple"),
        help="Override guided_exploration.generation_mode",
    )
    parser.add_argument(
        "--selection-mode",
        choices=("guided", "random", "simple"),
        help="Override guided_exploration.selection_mode",
    )
    parser.add_argument(
        "--mutation-mode",
        choices=("mcts_rule", "random_rule", "simple_prompt"),
        help="Override guided_exploration.mutation_mode",
    )
    parser.add_argument(
        "--generation-temperature",
        type=float,
        help="Override guided_exploration.generation_temperature",
    )
    parser.add_argument(
        "--mutation-temperature",
        type=float,
        help="Override guided_exploration.mutation_temperature",
    )
    parser.add_argument("--skip-generation", action="store_true")
    parser.add_argument("--skip-mutation", action="store_true")
    args = parser.parse_args()

    if not os.path.isfile(args.config):
        print(f"Config not found: {args.config}")
        sys.exit(1)

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)

    config = load_config(args.config, args.dbms)
    if args.coverage_interval is not None:
        config.setdefault("fuzzing", {})["coverage_interval"] = int(args.coverage_interval)
    guided = config.setdefault("guided_exploration", {})
    if args.generation_mode:
        guided["generation_mode"] = args.generation_mode
    if args.selection_mode:
        guided["selection_mode"] = args.selection_mode
    if args.mutation_mode:
        guided["mutation_mode"] = args.mutation_mode
    if args.generation_temperature is not None:
        guided["generation_temperature"] = float(args.generation_temperature)
    if args.mutation_temperature is not None:
        guided["mutation_temperature"] = float(args.mutation_temperature)
    if args.skip_generation:
        guided["skip_generation"] = True
    if args.skip_mutation:
        guided["skip_mutation"] = True

    dbms = config["target"].get("dbms_type", "?")
    print(f"RACE-ART starting | DBMS={dbms} | config={args.config}")

    from GuidedExploration.pipeline import GuidedExplorationPipeline

    GuidedExplorationPipeline(config).run()


if __name__ == "__main__":
    main()
