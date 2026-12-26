import unittest
import tempfile
from pathlib import Path

from GuidedExploration.feature_extractor import build_taxonomy_from_documentation
from GuidedExploration.pipeline import (
    _forced_generation_seeds,
    _postgresql_output_is_degenerate,
    _postgresql_recovery_seed,
    _write_seed_files,
)
from TestDBMS.mutator.mutation_rules import get_rules_for_dbms
from TestDBMS.target.PostgreSQL.postgresql_target import PostgreSQLTarget


class PostgreSQLRecoveryTests(unittest.TestCase):
    def test_detects_observed_model_degeneration(self):
        bad_outputs = [
            r"\set ON_ERROR_STOP on" + "\nSELECT 1;",
            "```sql\nSELECT 1;\n```",
            "SET public_path TO public; SELECT 1;",
            "CREATE TABLE t1(id int); INSERT INTO INTO t1 VALUES (1);",
            "SELECT e e e e e FROM t1;",
        ]
        for sql in bad_outputs:
            with self.subTest(sql=sql):
                self.assertTrue(_postgresql_output_is_degenerate(sql))
        self.assertFalse(
            _postgresql_output_is_degenerate(
                "SET search_path TO public; CREATE TABLE t1(id int); SELECT * FROM t1;"
            )
        )

    def test_stable_seed_floor_is_diverse_and_self_contained(self):
        seeds = _forced_generation_seeds("postgresql")
        self.assertGreaterEqual(len(seeds), 8)
        self.assertEqual(len({seed[0] for seed in seeds}), len(seeds))
        for name, partition, rules, sql in seeds:
            with self.subTest(name=name):
                upper = sql.upper()
                self.assertIn("SET SEARCH_PATH TO PUBLIC;", upper)
                self.assertIn("CREATE TABLE", upper)
                self.assertTrue(rules)
                self.assertTrue(partition)
                self.assertNotIn(r"\SET", upper)
                self.assertNotIn("```", sql)

    def test_config_enables_generation_and_mutation_recovery(self):
        from GuidedExploration.run import load_config

        guided = load_config("config/config.yaml", "postgresql")["guided_exploration"]
        self.assertTrue(guided["use_forced_generation_seeds"])
        self.assertTrue(guided["postgresql_generation_recovery"])
        self.assertTrue(guided["postgresql_mutation_recovery"])
        self.assertGreater(guided["postgresql_recovery_max_cases"], 0)

    def test_postgresql_target_rejects_meta_command_only_files(self):
        self.assertFalse(
            PostgreSQLTarget._has_executable_sql(
                "\\set ON_ERROR_STOP on\n\\set search_path public\n-- no SQL"
            )
        )
        self.assertTrue(
            PostgreSQLTarget._has_executable_sql(
                "SET search_path TO public;\nSELECT 1;"
            )
        )

    def test_postgresql_prefix_covers_observed_documentation_names(self):
        target = PostgreSQLTarget.__new__(PostgreSQLTarget)
        rewritten = target._apply_execution_object_prefix(
            "CREATE TABLE fuzz_t(id int); "
            "CREATE TABLE users(id int); "
            "SELECT * FROM fuzz_t JOIN users USING(id);",
            "ge_0042_",
        )
        self.assertIn("ge_0042_fuzz_t", rewritten)
        self.assertIn("ge_0042_users", rewritten)
        self.assertNotRegex(rewritten, r"\bfuzz_t\b")
        self.assertNotRegex(rewritten, r"\busers\b")

    def test_repository_configs_do_not_contain_live_api_keys(self):
        for path in Path("config").glob("*.yaml"):
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"sk-[A-Za-z0-9_-]{12,}")

    def test_declared_dependencies_cover_top_level_imports(self):
        requirements = Path("requirements.txt").read_text(encoding="utf-8").lower()
        self.assertIn("openai", requirements)
        self.assertIn("pyyaml", requirements)
        self.assertIn("rich", requirements)

    def test_duckdb_fallback_coverage_is_not_fabricated(self):
        source = Path(
            "TestDBMS/coverage/duckdb_coverage_collector.py"
        ).read_text(encoding="utf-8")
        fallback_start = source.index("def get_simulated_module_coverage")
        fallback_end = source.index("\ndef run_duckdb", fallback_start)
        fallback = source[fallback_start:fallback_end]
        self.assertNotIn("random.uniform", fallback)
        self.assertIn("'available': False", fallback)

    def test_shared_lcov_capture_does_not_use_shell_true(self):
        source = Path("TestDBMS/coverage/lcov_utils.py").read_text(encoding="utf-8")
        start = source.index("def capture_and_summarize_shell")
        end = source.index("\ndef list_coverage_info", start)
        implementation = source[start:end]
        self.assertNotIn("shell=True", implementation)
        self.assertIn("cwd=build_dir", implementation)

    def test_skip_generation_seed_writer_creates_deterministic_files(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = _write_seed_files(
                folder,
                ["SELECT 1;", "SELECT 2;"],
                prefix="skipgen_seed",
            )
            self.assertEqual(
                [Path(path).name for path in paths],
                ["skipgen_seed_0000.fuzz", "skipgen_seed_0001.fuzz"],
            )
            self.assertEqual(Path(paths[0]).read_text(encoding="utf-8"), "SELECT 1;\n")

    def test_recovery_routes_json_to_json_seed(self):
        selection = type(
            "Selection",
            (),
            {
                "functional_name": "SQL/JSON Path",
                "syntactic_subregion": "JSON recordset",
                "syntax_path_example": "jsonb_path_exists(payload, '$.items[*]')",
            },
        )()
        name, _partition, rules, sql = _postgresql_recovery_seed(selection, 17)
        self.assertIn("json", name)
        self.assertIn("pg_dql_63", rules)
        self.assertIn("jsonb_to_recordset", sql)
        self.assertIn("recovery_case_id", sql)

    def test_postgresql_19_rules_and_taxonomy_are_registered(self):
        _ddl, _dml, _dql, all_rules, _by_category = get_rules_for_dbms("postgresql")
        for rule_id in (
            "pg_ddl_17",
            "pg_ddl_18",
            "pg_dml_17",
            "pg_dml_18",
            "pg_dml_19",
            "pg_dql_79",
            "pg_dql_80",
            "pg_dql_81",
        ):
            self.assertIn(rule_id, all_rules)

        taxonomy = build_taxonomy_from_documentation(
            "config/documentation/postgresql",
            "postgresql",
        )
        pg19 = [
            region
            for region in taxonomy
            if region.source_file.endswith("06_postgresql_19_devel_rules.md")
        ]
        self.assertTrue(pg19)
        self.assertTrue(all(region.partition_kind == "specific" for region in pg19))


if __name__ == "__main__":
    unittest.main()
