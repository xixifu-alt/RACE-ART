"""PostgreSQL test target"""
import json
import os
import re
import subprocess
from typing import Tuple, Dict, Any, Optional

from TestDBMS.target.target import Target, FResult

# Import coverage collection tools
try:
    from TestDBMS.coverage.postgresql_coverage_collector import get_all_coverage
    COVERAGE_AVAILABLE = True
except ImportError:
    COVERAGE_AVAILABLE = False


class PostgreSQLTarget(Target):
    """PostgreSQL test target
    
    Test PostgreSQL database and collect coverage information
    """
    
    def __init__(
        self,
        output_folder: str,
        psql_path: str = "psql",
        pg_host: str = "localhost",
        pg_port: int = 5432,
        pg_user: str = "postgres",
        pg_password: str = "",
        pg_database: str = "postgres",
        coverage_build_dir: str = None,
        coverage_collect_script: str = None,
        **kwargs
    ):
        """Initialize PostgreSQL target
        
        Args:
            output_folder: Output folder
            psql_path: psql client path
            pg_host: PostgreSQL server address
            pg_port: PostgreSQL port
            pg_user: PostgreSQL username
            pg_password: PostgreSQL password
            pg_database: Test database name
            coverage_build_dir: Coverage build directory (contains .gcno and .gcda files)
            **kwargs: Other parameters
        """
        super().__init__(
            dbms_type="postgresql",
            output_folder=output_folder,
            **kwargs
        )
        
        self.psql_path = os.path.expanduser(psql_path)
        self.pg_host = pg_host
        self.pg_port = pg_port
        self.pg_user = pg_user
        self.pg_password = pg_password
        self.pg_database = pg_database
        self.coverage_build_dir = coverage_build_dir
        self.coverage_collect_script = coverage_collect_script
        self.execution_log_dir = os.path.join(self.output_folder, "03_execution_logs")
        self.execution_counter = 0
        self.cleanup_lock_timeout_sec = 5
        self.cleanup_statement_timeout_sec = min(12, max(6, int(self.timeout)))
        self.execution_lock_timeout_sec = 5
        self.execution_statement_timeout_sec = max(5, int(self.timeout) - 2)
        os.makedirs(self.execution_log_dir, exist_ok=True)
        
        # Set environment variables
        if pg_password:
            os.environ['PGPASSWORD'] = pg_password
        
        self.logger.info(f"PostgreSQL connection: {pg_user}@{pg_host}:{pg_port}/{pg_database}")
        if coverage_build_dir:
            self.logger.info(f"Coverage build directory: {coverage_build_dir}")
        if coverage_collect_script:
            self.logger.info(f"Coverage collect script: {coverage_collect_script}")
        self.logger.info(f"Execution logs directory: {self.execution_log_dir}")

    def _subprocess_env(self, app_name: Optional[str] = None) -> Dict[str, str]:
        """Build a clean runtime environment for PostgreSQL client commands."""
        env = os.environ.copy()
        # Avoid picking up incompatible local libraries such as /home/Amina/local/lib.
        env.pop("LD_LIBRARY_PATH", None)
        env.pop("LD_PRELOAD", None)
        env["PATH"] = "/usr/bin:/bin:" + env.get("PATH", "")
        if app_name:
            env["PGAPPNAME"] = app_name
        return env

    @staticmethod
    def _sql_literal(value: str) -> str:
        return "'" + str(value or "").replace("'", "''") + "'"

    def _session_guard_sql(
        self,
        *,
        statement_timeout_sec: int,
        lock_timeout_sec: int,
        object_prefix: Optional[str] = None,
    ) -> str:
        lines = [
            "SET search_path TO public;",
            f"SET lock_timeout = '{max(1, int(lock_timeout_sec))}s';",
            f"SET statement_timeout = '{max(1, int(statement_timeout_sec))}s';",
            f"SET idle_in_transaction_session_timeout = '{max(2, int(statement_timeout_sec) + 2)}s';",
        ]
        if object_prefix:
            app_name = f"GuidedExploration::{object_prefix.rstrip('_')}"
            lines.append(
                f"SET application_name = {self._sql_literal(app_name)};"
            )
        return "\n".join(lines) + "\n\n"

    def _execution_object_prefix(self) -> str:
        return f"ge_{self.execution_counter:04d}_"

    def _execution_app_name(self, phase: str, stem: str) -> str:
        safe_stem = re.sub(r"[^a-zA-Z0-9_]+", "_", stem)[:40]
        return f"GuidedExploration_{phase}_{self.execution_counter:04d}_{safe_stem}"

    def _terminate_backend_by_app_name(self, app_name: str, log_dir: Optional[str] = None) -> Dict[str, Any]:
        query = (
            "SELECT pid, pg_terminate_backend(pid) AS terminated "
            "FROM pg_stat_activity "
            f"WHERE application_name = {self._sql_literal(app_name)} "
            "AND pid <> pg_backend_pid();"
        )
        cmd = self._connection_args() + ["-X", "-t", "-A", "-c", query]
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=10,
            env=self._subprocess_env(f"{app_name}_killer"),
        )
        payload = {
            "app_name": app_name,
            "command": cmd,
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }
        if log_dir is not None:
            self._write_json_artifact(log_dir, "07_backend_terminate.json", payload)
        return payload

    def _connection_args(self):
        """Return psql connection arguments.

        For localhost/127.0.0.1 we prefer a Unix socket connection by omitting
        the explicit host flag. That avoids TCP-only failures when the server is
        listening on the local socket but not on 5432/TCP.
        """
        args = [self.psql_path, "-p", str(self.pg_port), "-U", self.pg_user, "-d", self.pg_database]
        host = (self.pg_host or "").strip()
        if host and host not in {"localhost", "127.0.0.1", "::1"}:
            args[1:1] = ["-h", host]
        return args
    
    def setup_dbms(self) -> bool:
        """Setup PostgreSQL environment"""
        try:
            # Test connection
            cmd = self._connection_args() + ["-c", "SELECT 1;"]
            
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=10,
                env=self._subprocess_env(),
            )
            
            if result.returncode == 0:
                self.logger.info("PostgreSQL connection successful")
                return True
            else:
                self.logger.info(f"PostgreSQL connection failed: {result.stderr}")
                return False
        
        except Exception as e:
            self.logger.info(f"Failed to setup PostgreSQL: {e}")
            return False
    
    def cleanup_dbms(self):
        """Cleanup PostgreSQL environment
        
        Note: Actual cleanup work is done in _cleanup_test_objects()
        This method is to satisfy the abstract class requirements
        """
        pass
    
    def _cleanup_sql(self) -> str:
        """Return the cleanup SQL used before every PostgreSQL execution."""
        return """
            DO $$ 
            DECLARE
                r RECORD;
            BEGIN
                -- Delete GuidedExploration tables (public schema)
                FOR r IN (SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename LIKE 'ge\\_%' ESCAPE '\\') LOOP
                    EXECUTE 'DROP TABLE IF EXISTS public.' || quote_ident(r.tablename) || ' CASCADE';
                END LOOP;
                
                -- Delete GuidedExploration views (public schema)
                FOR r IN (SELECT viewname FROM pg_views WHERE schemaname = 'public' AND viewname LIKE 'ge\\_%' ESCAPE '\\') LOOP
                    EXECUTE 'DROP VIEW IF EXISTS public.' || quote_ident(r.viewname) || ' CASCADE';
                END LOOP;
                
                -- Delete GuidedExploration sequences (public schema)
                FOR r IN (SELECT sequence_name FROM information_schema.sequences WHERE sequence_schema = 'public' AND sequence_name LIKE 'ge\\_%' ESCAPE '\\') LOOP
                    EXECUTE 'DROP SEQUENCE IF EXISTS public.' || quote_ident(r.sequence_name) || ' CASCADE';
                END LOOP;
                
                -- Delete GuidedExploration functions (public schema)
                FOR r IN (SELECT proname, pg_get_function_identity_arguments(oid) as args 
                         FROM pg_proc 
                         WHERE pronamespace = (SELECT oid FROM pg_namespace WHERE nspname = 'public')
                           AND proname LIKE 'ge\\_%' ESCAPE '\\') LOOP
                    EXECUTE 'DROP FUNCTION IF EXISTS public.' || quote_ident(r.proname) || '(' || r.args || ') CASCADE';
                END LOOP;
                
                -- Delete GuidedExploration schemas
                FOR r IN (SELECT schema_name FROM information_schema.schemata 
                         WHERE schema_name LIKE 'ge\\_%' ESCAPE '\\') LOOP
                    EXECUTE 'DROP SCHEMA IF EXISTS ' || quote_ident(r.schema_name) || ' CASCADE';
                END LOOP;
                
                -- Delete GuidedExploration types (public schema)
                FOR r IN (SELECT typname FROM pg_type t
                         JOIN pg_namespace n ON t.typnamespace = n.oid
                         WHERE n.nspname = 'public' 
                         AND t.typtype = 'c'
                         AND t.typname LIKE 'ge\\_%' ESCAPE '\\') LOOP
                    EXECUTE 'DROP TYPE IF EXISTS public.' || quote_ident(r.typname) || ' CASCADE';
                END LOOP;
                
                -- Delete GuidedExploration triggers (public schema)
                FOR r IN (SELECT tgname, relname FROM pg_trigger t
                         JOIN pg_class c ON t.tgrelid = c.oid
                         JOIN pg_namespace n ON c.relnamespace = n.oid
                         WHERE n.nspname = 'public' 
                         AND NOT tgisinternal
                         AND tgname LIKE 'ge\\_%' ESCAPE '\\') LOOP
                    EXECUTE 'DROP TRIGGER IF EXISTS ' || quote_ident(r.tgname) || ' ON public.' || quote_ident(r.relname) || ' CASCADE';
                END LOOP;
            END $$;
            """

    def _build_execution_log_dir(self, sql_file: str) -> str:
        """Create a per-step execution log directory for the current SQL."""
        self.execution_counter += 1
        stem = os.path.splitext(os.path.basename(sql_file))[0]
        phase = "mutation" if ("02_mutated" in sql_file or stem.startswith("mut_")) else "generation"
        log_dir = os.path.join(
            self.execution_log_dir,
            phase,
            f"{self.execution_counter:04d}_{stem}",
        )
        os.makedirs(log_dir, exist_ok=True)
        return log_dir

    def _write_text_artifact(self, log_dir: str, filename: str, content: str) -> None:
        path = os.path.join(log_dir, filename)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content or "")

    def _write_json_artifact(self, log_dir: str, filename: str, payload: Dict[str, Any]) -> None:
        path = os.path.join(log_dir, filename)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)

    def _cleanup_test_objects(self, log_dir: Optional[str] = None):
        """Cleanup objects created during testing
        
        Delete all non-system tables, views, databases, schemas, etc., to ensure each test runs in a clean environment
        """
        try:
            cleanup_app_name = self._execution_app_name("cleanup", "cleanup")
            cleanup_sql = self._session_guard_sql(
                statement_timeout_sec=self.cleanup_statement_timeout_sec,
                lock_timeout_sec=self.cleanup_lock_timeout_sec,
            ) + self._cleanup_sql()
            # Execute cleanup
            cmd = self._connection_args() + ["-X", "-c", cleanup_sql]
            cleanup_env = self._subprocess_env(cleanup_app_name)
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.cleanup_statement_timeout_sec + 5,
                env=cleanup_env,
            )
            if log_dir is not None:
                self._write_text_artifact(log_dir, "00_cleanup.sql", cleanup_sql)
                self._write_text_artifact(log_dir, "00_cleanup.stdout.txt", result.stdout)
                self._write_text_artifact(log_dir, "00_cleanup.stderr.txt", result.stderr)
                self._write_json_artifact(
                    log_dir,
                    "00_cleanup.meta.json",
                    {
                        "command": cmd,
                        "returncode": result.returncode,
                        "app_name": cleanup_app_name,
                        "timeout_sec": self.cleanup_statement_timeout_sec,
                        "lock_timeout_sec": self.cleanup_lock_timeout_sec,
                    },
                )
                if result.returncode != 0:
                    self._write_json_artifact(
                        log_dir,
                        "00_cleanup.failure.json",
                        {
                            "result": "cleanup_nonzero",
                            "stderr": result.stderr,
                            "stdout": result.stdout,
                        },
                    )
            
            # Note: Do not clean up databases and roles because:
            # 1. Database: Cannot delete currently connected database, cleanup may be incomplete
            # 2. Role: Cannot delete current user (will disconnect)
            # 3. Preprocessing has already removed CREATE DATABASE and CREATE ROLE statements
            
        except subprocess.TimeoutExpired as e:
            if log_dir is not None:
                self._write_json_artifact(
                    log_dir,
                    "00_cleanup.timeout.json",
                    {
                        "result": "cleanup_timeout",
                        "error": str(e),
                        "app_name": cleanup_app_name,
                    },
                )
            try:
                self._terminate_backend_by_app_name(cleanup_app_name, log_dir=log_dir)
            except Exception as kill_exc:
                self.logger.verbose(f"Failed to terminate timed-out cleanup backend: {kill_exc}")
            self.logger.verbose(f"Cleanup timed out but execution will continue with isolated object names: {e}")
        except Exception as e:
            # Cleanup failure does not affect test continuation
            self.logger.verbose(f"Failed to cleanup test objects: {e}")

    def _apply_execution_object_prefix(self, sql: str, object_prefix: str) -> str:
        object_names = (
            "t1",
            "t2",
            "t3",
            "fuzz_t",
            "fuzz_t1",
            "fuzz_t2",
            "fuzz_t3",
            "fuzz_items",
            "users",
            "orders",
            "products",
            "employees",
            "articles",
            "events",
            "nodes",
            "edges",
            "links",
            "inventory",
            "incoming",
            "accounts",
            "bookings",
            "p_t",
            "p_status",
        )
        rewritten = sql
        for name in sorted(object_names, key=len, reverse=True):
            prefixed = f"{object_prefix}{name}"
            rewritten = re.sub(
                rf"\bpublic\.{re.escape(name)}\b",
                f"public.{prefixed}",
                rewritten,
                flags=re.IGNORECASE,
            )
            rewritten = re.sub(
                rf"\b{re.escape(name)}\b",
                prefixed,
                rewritten,
                flags=re.IGNORECASE,
            )
        return rewritten

    def _preprocess_sql(self, sql: str, object_prefix: str) -> str:
        r"""Preprocess SQL, remove CREATE statements for objects that cannot be cleaned
        
        Strategy:
        1. Remove CREATE ROLE statements (cannot delete current user)
        2. Remove CREATE DATABASE statements (cannot delete currently connected database, cleanup may be incomplete)
        3. Remove shell commands and psql meta-commands (createdb, dropdb, \c, \d, etc.)
        4. Replace all role names with current user
        5. Keep ALTER/DROP statements (to test syntax of these statements)
        
        Args:
            sql: Original SQL
            
        Returns:
            str: Preprocessed SQL
        """
        import re
        
        processed_sql = sql
        
        # 0. Remove shell commands and psql meta-commands (these are not SQL)
        # Remove createdb, dropdb, pg_dump and other shell commands
        processed_sql = re.sub(
            r'^\s*(createdb|dropdb|pg_dump|pg_restore|psql)\s+.*$',
            lambda m: f"-- {m.group(0)} (removed: shell command, not SQL)",
            processed_sql,
            flags=re.IGNORECASE | re.MULTILINE
        )
        
        # Remove psql meta-commands (\c, \d, \dt, \l, \du, etc.)
        processed_sql = re.sub(
            r'^\s*\\[a-zA-Z]+.*$',
            lambda m: f"-- {m.group(0)} (removed: psql meta-command, not SQL)",
            processed_sql,
            flags=re.MULTILINE
        )
        
        # Remove comments (to avoid false matches in comments)
        # Save comments, restore later
        comments = []
        def save_comment(match):
            comments.append(match.group(0))
            return f"__COMMENT_{len(comments)-1}__"
        
        # Save single-line comments
        processed_sql = re.sub(r'--[^\n]*', save_comment, processed_sql)
        # Save multi-line comments
        processed_sql = re.sub(r'/\*.*?\*/', save_comment, processed_sql, flags=re.DOTALL)
        
        # System role list (do not replace)
        system_roles = {
            'postgres', self.pg_user, 'public', 'pg_monitor', 'pg_read_all_settings',
            'pg_read_all_stats', 'pg_stat_scan_tables', 'pg_read_server_files',
            'pg_write_server_files', 'pg_execute_server_program', 'pg_signal_backend'
        }
        
        # System database list (do not remove/replace)
        system_databases = {'postgres', 'template0', 'template1'}
        
        # Unified test database name
        unified_db_name = 'testdb'
        
        # Callback function to replace role names
        def replace_role_name(match):
            role = match.group(1)
            # If it's a system role or starts with pg_, do not replace
            if role.lower() in system_roles or role.lower().startswith('pg_'):
                return match.group(0)  # Return original match
            # Replace with current user
            return self.pg_user
        
        # Callback function to replace database names
        def replace_db_name(match):
            db_name = match.group(1)
            # If it's a system database, do not replace
            if db_name.lower() in system_databases:
                return match.group(0)  # Return original match
            # Replace with unified test database name
            return unified_db_name
        
        # 1. Remove CREATE DATABASE statements (avoid "database already exists" error)
        def remove_create_database(match):
            db_name = match.group(1)
            # If it's a system database, keep (let it naturally error)
            if db_name.lower() in system_databases:
                return match.group(0)
            # Otherwise comment out
            return f"-- {match.group(0)} (removed: cannot reliably clean databases)"
        
        processed_sql = re.sub(
            r'CREATE\s+DATABASE\s+([a-zA-Z_][a-zA-Z0-9_]*)[^;]*;?',
            remove_create_database,
            processed_sql,
            flags=re.IGNORECASE
        )
        
        # 2. Remove CREATE ROLE statements (avoid "role already exists" error)
        def remove_create_role(match):
            role = match.group(1)
            # If it's a system role, keep (let it naturally error)
            if role.lower() in system_roles or role.lower().startswith('pg_'):
                return match.group(0)
            # Otherwise comment out
            return f"-- {match.group(0)} (removed: role '{self.pg_user}' already exists)"
        
        processed_sql = re.sub(
            r'CREATE\s+ROLE\s+([a-zA-Z_][a-zA-Z0-9_]*)[^;]*;?',
            remove_create_role,
            processed_sql,
            flags=re.IGNORECASE
        )
        
        # 3. Remove CREATE USER statements (CREATE USER is equivalent to CREATE ROLE ... WITH LOGIN)
        def remove_create_user(match):
            user = match.group(1)
            # If it's a system user, keep (let it naturally error)
            if user.lower() in system_roles or user.lower().startswith('pg_'):
                return match.group(0)
            # Otherwise comment out
            return f"-- {match.group(0)} (removed: user '{self.pg_user}' already exists)"
        
        processed_sql = re.sub(
            r'CREATE\s+USER\s+([a-zA-Z_][a-zA-Z0-9_]*)[^;]*;?',
            remove_create_user,
            processed_sql,
            flags=re.IGNORECASE
        )
        
        # Replace role/user names
        processed_sql = re.sub(
            r'\bALTER\s+ROLE\s+([a-zA-Z_][a-zA-Z0-9_]*)',
            lambda m: f"ALTER ROLE {replace_role_name(m)}",
            processed_sql,
            flags=re.IGNORECASE
        )
        
        processed_sql = re.sub(
            r'\bALTER\s+USER\s+([a-zA-Z_][a-zA-Z0-9_]*)',
            lambda m: f"ALTER USER {replace_role_name(m)}",
            processed_sql,
            flags=re.IGNORECASE
        )
        
        processed_sql = re.sub(
            r'\bDROP\s+ROLE\s+([a-zA-Z_][a-zA-Z0-9_]*)',
            lambda m: f"DROP ROLE {replace_role_name(m)}",
            processed_sql,
            flags=re.IGNORECASE
        )
        
        processed_sql = re.sub(
            r'\bDROP\s+USER\s+([a-zA-Z_][a-zA-Z0-9_]*)',
            lambda m: f"DROP USER {replace_role_name(m)}",
            processed_sql,
            flags=re.IGNORECASE
        )
        
        processed_sql = re.sub(
            r'\bSET\s+ROLE\s+([a-zA-Z_][a-zA-Z0-9_]*)',
            lambda m: f"SET ROLE {replace_role_name(m)}",
            processed_sql,
            flags=re.IGNORECASE
        )
        
        processed_sql = re.sub(
            r'\bGRANT\s+.*?\s+TO\s+([a-zA-Z_][a-zA-Z0-9_]*)',
            lambda m: m.group(0)[:-len(m.group(1))] + replace_role_name(m),
            processed_sql,
            flags=re.IGNORECASE
        )
        
        processed_sql = re.sub(
            r'\bREVOKE\s+.*?\s+FROM\s+([a-zA-Z_][a-zA-Z0-9_]*)',
            lambda m: m.group(0)[:-len(m.group(1))] + replace_role_name(m),
            processed_sql,
            flags=re.IGNORECASE
        )
        
        processed_sql = re.sub(
            r'\bOWNER\s+TO\s+([a-zA-Z_][a-zA-Z0-9_]*)',
            lambda m: f"OWNER TO {replace_role_name(m)}",
            processed_sql,
            flags=re.IGNORECASE
        )
        
        processed_sql = re.sub(
            r'\bOWNER\s*=\s*([a-zA-Z_][a-zA-Z0-9_]*)',
            lambda m: f"OWNER = {replace_role_name(m)}",
            processed_sql,
            flags=re.IGNORECASE
        )
        
        processed_sql = re.sub(
            r'\bAUTHORIZATION\s+([a-zA-Z_][a-zA-Z0-9_]*)',
            lambda m: f"AUTHORIZATION {replace_role_name(m)}",
            processed_sql,
            flags=re.IGNORECASE
        )
        
        # Replace database names with unified test database name
        processed_sql = re.sub(
            r'\bALTER\s+DATABASE\s+([a-zA-Z_][a-zA-Z0-9_]*)',
            lambda m: f"ALTER DATABASE {replace_db_name(m)}",
            processed_sql,
            flags=re.IGNORECASE
        )
        
        processed_sql = re.sub(
            r'\bDROP\s+DATABASE\s+([a-zA-Z_][a-zA-Z0-9_]*)',
            lambda m: f"DROP DATABASE {replace_db_name(m)}",
            processed_sql,
            flags=re.IGNORECASE
        )
        
        processed_sql = re.sub(
            r'\bCONNECT\s+TO\s+([a-zA-Z_][a-zA-Z0-9_]*)',
            lambda m: f"CONNECT TO {replace_db_name(m)}",
            processed_sql,
            flags=re.IGNORECASE
        )
        
        # Restore comments
        for i, comment in enumerate(comments):
            processed_sql = processed_sql.replace(f"__COMMENT_{i}__", comment)

        processed_sql = self._apply_execution_object_prefix(processed_sql, object_prefix)
        
        return processed_sql

    @staticmethod
    def _has_executable_sql(sql: str) -> bool:
        """Reject files containing only comments, prose, or psql meta-commands."""
        text = re.sub(r"/\*.*?\*/", " ", sql or "", flags=re.DOTALL)
        text = re.sub(r"--[^\n]*", " ", text)
        kept_lines = []
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("\\"):
                continue
            if re.match(
                r"^(createdb|dropdb|pg_dump|pg_restore|psql)\b",
                stripped,
                flags=re.IGNORECASE,
            ):
                continue
            kept_lines.append(stripped)
        candidate = " ".join(kept_lines).strip()
        return bool(
            re.search(
                r"\b(SELECT|WITH|VALUES|CREATE|ALTER|DROP|INSERT|UPDATE|DELETE|"
                r"MERGE|COPY|TRUNCATE|BEGIN|START|COMMIT|ROLLBACK|SAVEPOINT|"
                r"SET|SHOW|EXPLAIN|ANALYZE|VACUUM|PREPARE|EXECUTE|DEALLOCATE|LOCK)\b",
                candidate,
                flags=re.IGNORECASE,
            )
        )
    
    def _extract_error_message(self, stderr: str) -> str:
        """Extract key error information
        
        Extract actual error message from psql error output, remove file paths and line numbers
        
        Args:
            stderr: psql standard error output
            
        Returns:
            Extracted error message
        """
        if not stderr:
            return "Unknown error"
        
        # psql error format is usually:
        # psql:path/to/file.sql:line: ERROR: actual error message
        # We only need the "ERROR: actual error message" part
        
        lines = stderr.strip().split('\n')
        error_messages = []
        
        for line in lines:
            # Find keywords like ERROR:, FATAL:, PANIC:, etc.
            if 'ERROR:' in line:
                # Extract content after ERROR:
                parts = line.split('ERROR:', 1)
                if len(parts) > 1:
                    error_messages.append('ERROR:' + parts[1].strip())
            elif 'FATAL:' in line:
                parts = line.split('FATAL:', 1)
                if len(parts) > 1:
                    error_messages.append('FATAL:' + parts[1].strip())
            elif 'PANIC:' in line:
                parts = line.split('PANIC:', 1)
                if len(parts) > 1:
                    error_messages.append('PANIC:' + parts[1].strip())
            elif 'HINT:' in line or 'DETAIL:' in line or 'CONTEXT:' in line:
                # Keep hint information
                error_messages.append(line.strip())
        
        if error_messages:
            # Only return first error and first hint (avoid being too long)
            result = error_messages[0]
            if len(error_messages) > 1 and ('HINT:' in error_messages[1] or 'DETAIL:' in error_messages[1]):
                result += ' | ' + error_messages[1]
            return result
        
        # If standard error format not found, return first line (remove file path)
        first_line = lines[0]
        # Try to remove file path part
        if 'psql:' in first_line:
            # Format: psql:path/to/file:line: message
            parts = first_line.split(':', 3)  # Split at most 3 times
            if len(parts) >= 4:
                return parts[3].strip()
            elif len(parts) >= 3:
                return parts[2].strip()
        
        # If all failed, return first 100 characters
        return first_line[:100] + ('...' if len(first_line) > 100 else '')
    
    def validate_sql(self, sql_file: str) -> Tuple[FResult, str]:
        """Validate SQL file
        
        Args:
            sql_file: SQL file path
            
        Returns:
            (Result enumeration, error message)
        """
        try:
            log_dir = self._build_execution_log_dir(sql_file)
            stem = os.path.splitext(os.path.basename(sql_file))[0]
            object_prefix = self._execution_object_prefix()
            exec_app_name = self._execution_app_name("execute", stem)

            # Reject empty/meta-command-only model output before any database
            # cleanup or session setup so INVALID cases cannot add coverage.
            with open(sql_file, 'r', encoding='utf-8') as f:
                original_sql = f.read()

            if not self._has_executable_sql(original_sql):
                self._write_text_artifact(log_dir, "01_original.sql", original_sql)
                self._write_json_artifact(
                    log_dir,
                    "06_result.json",
                    {
                        "result": "INVALID",
                        "error": "No executable PostgreSQL SQL after removing comments and meta-commands",
                    },
                )
                return (
                    FResult.INVALID,
                    "PostgreSQL invalid SQL: no executable SQL statements",
                )

            # Before execution, clean up any existing objects
            # This ensures each SQL runs in a clean environment
            self._cleanup_test_objects(log_dir=log_dir)
            
            # Preprocess SQL (replace role names with current user)
            preprocessed_sql = self._preprocess_sql(original_sql, object_prefix)
            
            # Add session guards at the beginning of SQL to ensure bounded execution
            preprocessed_sql = self._session_guard_sql(
                statement_timeout_sec=self.execution_statement_timeout_sec,
                lock_timeout_sec=self.execution_lock_timeout_sec,
                object_prefix=object_prefix,
            ) + preprocessed_sql
            self._write_text_artifact(log_dir, "01_original.sql", original_sql)
            self._write_text_artifact(log_dir, "02_preprocessed.sql", preprocessed_sql)
            
            # Write preprocessed SQL to temporary file
            import tempfile
            with tempfile.NamedTemporaryFile(mode='w', suffix='.sql', delete=False, encoding='utf-8') as f:
                f.write(preprocessed_sql)
                temp_sql_file = f.name
            
            try:
                # Execute SQL file
                cmd = self._connection_args() + [
                    "-X",
                    "-f", temp_sql_file,
                    "-v", "ON_ERROR_STOP=1"  # Stop on error
                ]
                runtime_env = self._subprocess_env(exec_app_name)
                
                result = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=self.execution_statement_timeout_sec + 5,
                    env=runtime_env,
                )
                
                # Analyze results
                stderr = result.stderr
                stdout = result.stdout
                self._write_text_artifact(log_dir, "03_psql.stdout.txt", stdout)
                self._write_text_artifact(log_dir, "04_psql.stderr.txt", stderr)
                self._write_json_artifact(
                    log_dir,
                    "05_execution.meta.json",
                    {
                        "sql_file": sql_file,
                        "temp_sql_file": temp_sql_file,
                        "command": cmd,
                        "returncode": result.returncode,
                        "timeout_sec": self.timeout,
                        "statement_timeout_sec": self.execution_statement_timeout_sec,
                        "lock_timeout_sec": self.execution_lock_timeout_sec,
                        "pg_host": self.pg_host,
                        "pg_port": self.pg_port,
                        "pg_user": self.pg_user,
                        "pg_database": self.pg_database,
                        "app_name": exec_app_name,
                        "object_prefix": object_prefix,
                        "cwd": os.getcwd(),
                        "env": {
                            "PATH": runtime_env.get("PATH"),
                            "LD_LIBRARY_PATH": runtime_env.get("LD_LIBRARY_PATH"),
                            "LD_PRELOAD": runtime_env.get("LD_PRELOAD"),
                        },
                    },
                )
            finally:
                # Clean up temporary file
                try:
                    os.unlink(temp_sql_file)
                except OSError:
                    pass
            
            # Check for fatal errors
            fatal_errors = [
                "PANIC",
                "FATAL",
                "server closed the connection unexpectedly",
                "connection to server was lost",
                "backend crashed",
                "segmentation fault",
                "assertion failed"
            ]
            
            for error in fatal_errors:
                if error.lower() in stderr.lower() or error.lower() in stdout.lower():
                    # Extract key error information
                    error_msg = self._extract_error_message(stderr)
                    self._write_json_artifact(
                        log_dir,
                        "06_result.json",
                        {
                            "result": "ERROR",
                            "error": error_msg,
                        },
                    )
                    return FResult.ERROR, f"PostgreSQL crash: {error_msg}"
            
            # Check for internal errors
            internal_errors = [
                "internal error",
                "cache lookup failed",
                "unexpected error"
            ]
            
            for error in internal_errors:
                if error.lower() in stderr.lower():
                    # Extract key error information
                    error_msg = self._extract_error_message(stderr)
                    self._write_json_artifact(
                        log_dir,
                        "06_result.json",
                        {
                            "result": "ERROR",
                            "error": error_msg,
                        },
                    )
                    return FResult.ERROR, f"PostgreSQL internal error: {error_msg}"
            
            # Syntax errors and other normal errors
            if result.returncode != 0:
                # Extract key error information
                error_msg = self._extract_error_message(stderr)
                self._write_json_artifact(
                    log_dir,
                    "06_result.json",
                    {
                        "result": "FAILURE",
                        "error": error_msg,
                    },
                )
                if "connection refused" in error_msg.lower() or (
                    "could not connect" in error_msg.lower()
                    and "server" in error_msg.lower()
                ):
                    return (
                        FResult.FAILURE,
                        "PostgreSQL error: Connection refused — database server is not "
                        f"accepting connections at {self.pg_host}:{self.pg_port}. "
                        "Start PostgreSQL before fuzzing (not an SQL syntax issue).",
                    )
                if "statement timeout" in error_msg.lower() or "lock timeout" in error_msg.lower():
                    return FResult.TIMED_OUT, f"PostgreSQL timeout: {error_msg}"
                return FResult.FAILURE, f"PostgreSQL error: {error_msg}"
            
            # Successful execution
            self._write_json_artifact(
                log_dir,
                "06_result.json",
                {
                    "result": "SAFE",
                    "error": "",
                },
            )
            return FResult.SAFE, "Execution successful"
        
        except subprocess.TimeoutExpired as e:
            try:
                terminate_info = self._terminate_backend_by_app_name(exec_app_name, log_dir=log_dir)
            except Exception as kill_exc:
                terminate_info = {"error": str(kill_exc), "app_name": exec_app_name}
            if 'log_dir' in locals():
                self._write_json_artifact(
                    log_dir,
                    "06_result.json",
                    {
                        "result": "TIMED_OUT",
                        "error": "Execution timeout",
                        "app_name": exec_app_name,
                        "object_prefix": object_prefix,
                        "terminate_info": terminate_info,
                        "exception": str(e),
                    },
                )
            return FResult.TIMED_OUT, "Execution timeout"
        
        except Exception as e:
            if 'log_dir' in locals():
                self._write_json_artifact(
                    log_dir,
                    "06_result.json",
                    {
                        "result": "FAILURE",
                        "error": str(e),
                    },
                )
            return FResult.FAILURE, f"Validation failed: {str(e)}"
    
    def get_coverage(self) -> Dict[str, Any]:
        """Get coverage information
        
        PostgreSQL needs a version compiled with gcov
        
        Returns:
            Dictionary containing coverage information
        """
        coverage_data = {
            "line_coverage": 0.0,
            "branch_coverage": 0.0,
            "function_coverage": 0.0,
            "module_coverage": {}
        }
        
        if not COVERAGE_AVAILABLE:
            self.logger.verbose("Coverage collection tools not available")
            return coverage_data
        
        if not self.coverage_build_dir:
            self.logger.verbose("Coverage build directory not configured")
            return coverage_data
        
        try:
            self.logger.info("Calling coverage collection tools...")
            
            # Use unified coverage collection function (get all data at once)
            all_cov_data = get_all_coverage(self.coverage_build_dir)
            overall_cov = all_cov_data['overall']
            module_cov = all_cov_data['modules']
            
            # Convert to unified format
            if overall_cov['lines_total'] > 0:
                coverage_data['line_coverage'] = overall_cov['lines_percent'] / 100.0
                self.logger.info(f"Line coverage: {overall_cov['lines_percent']:.1f}% "
                                  f"({overall_cov['lines_hit']}/{overall_cov['lines_total']})")
            
            if overall_cov['functions_total'] > 0:
                coverage_data['function_coverage'] = overall_cov['functions_percent'] / 100.0
                self.logger.info(f"Function coverage: {overall_cov['functions_percent']:.1f}% "
                                  f"({overall_cov['functions_hit']}/{overall_cov['functions_total']})")
            
            if overall_cov['branches_total'] > 0:
                coverage_data['branch_coverage'] = overall_cov['branches_percent'] / 100.0
                self.logger.info(f"Branch coverage: {overall_cov['branches_percent']:.1f}% "
                                  f"({overall_cov['branches_hit']}/{overall_cov['branches_total']})")
            
            # Display module coverage
            self.logger.info("\n" + "="*60)
            self.logger.info("📊 Detailed Module Coverage:")
            self.logger.info("="*60)
            
            # Store module coverage data
            coverage_data['module_coverage'] = {}
            
            # Sort modules by coverage
            sorted_modules = sorted(module_cov.items(), key=lambda x: x[1]['percent'], reverse=True)
            
            for module_name, data in sorted_modules:
                if data['lines_total'] > 0:
                    coverage_data['module_coverage'][module_name] = {
                        'percent': data['percent'],
                        'lines_hit': data['lines_hit'],
                        'lines_total': data['lines_total']
                    }
                    self.logger.info(
                        f"  {module_name:12s}: {data['percent']:5.1f}% "
                        f"({data['lines_hit']:,}/{data['lines_total']:,} lines, {len(data['files'])} files)"
                    )
            
            self.logger.info("="*60 + "\n")
        
        except Exception as e:
            self.logger.verbose(f"Failed to get coverage: {e}")
            import traceback
            self.logger.verbose(traceback.format_exc())
        
        return coverage_data
