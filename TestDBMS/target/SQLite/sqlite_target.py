"""SQLite test target"""
import os
import subprocess
from typing import Tuple, Dict, Any

from TestDBMS.target.target import Target, FResult

# Import coverage collection tools
try:
    from TestDBMS.coverage.sqlite_coverage_collector import get_all_coverage
    COVERAGE_AVAILABLE = True
except ImportError:
    COVERAGE_AVAILABLE = False


class SQLiteTarget(Target):
    """SQLite test target
    
    Test SQLite database and collect coverage information
    """
    
    def __init__(
        self,
        output_folder: str,
        sqlite_path: str = "sqlite3",
        coverage_sqlite_path: str = None,
        coverage_build_dir: str = None,
        coverage_collect_script: str = None,
        **kwargs
    ):
        """Initialize SQLite target
        
        Args:
            output_folder: Output folder
            sqlite_path: SQLite executable file path
            coverage_sqlite_path: SQLite path with coverage (if available)
            coverage_build_dir: Coverage build directory (contains .gcno and .gcda files)
            **kwargs: Other parameters
        """
        super().__init__(
            dbms_type="sqlite",
            output_folder=output_folder,
            **kwargs
        )
        
        self.sqlite_path = sqlite_path
        self.coverage_sqlite_path = coverage_sqlite_path or sqlite_path
        self.coverage_build_dir = coverage_build_dir
        self.coverage_collect_script = coverage_collect_script
        self.db_file = None
        
        self.logger.info(f"SQLite path: {self.sqlite_path}")
        if coverage_sqlite_path:
            self.logger.info(f"Coverage SQLite path: {self.coverage_sqlite_path}")
        if coverage_build_dir:
            self.logger.info(f"Coverage build directory: {coverage_build_dir}")
        if coverage_collect_script:
            self.logger.info(f"Coverage collect script: {coverage_collect_script}")

    def _coverage_exec_env(self) -> dict:
        """Environment for running coverage-instrumented SQLite."""
        from TestDBMS.coverage.sqlite_coverage_collector import _coverage_subprocess_env
        return _coverage_subprocess_env()
    
    def setup_dbms(self) -> bool:
        """Setup SQLite environment"""
        try:
            # Create temporary database file
            self.db_file = os.path.join(self.output_folder, "test.db")
            
            # Delete old database file
            if os.path.exists(self.db_file):
                os.remove(self.db_file)
            
            self.logger.info(f"SQLite database: {self.db_file}")
            return True
        
        except Exception as e:
            self.logger.info(f"Failed to setup SQLite: {e}")
            return False
    
    def cleanup_dbms(self):
        """Cleanup SQLite environment"""
        try:
            if self.db_file and os.path.exists(self.db_file):
                os.remove(self.db_file)
            self.logger.info("SQLite cleanup completed")
        except Exception as e:
            self.logger.info(f"Failed to cleanup SQLite: {e}")
    
    def _extract_error_message(self, stderr: str) -> str:
        """Extract key error information
        
        Extract actual error message from SQLite error output
        
        Args:
            stderr: SQLite standard error output
            
        Returns:
            Extracted error message
        """
        if not stderr:
            return "Unknown error"
        
        # SQLite error format is usually:
        # Error: near "...": syntax error
        # Or directly the error message
        
        lines = stderr.strip().split('\n')
        
        # Find lines containing "Error:"
        for line in lines:
            if 'Error:' in line:
                # Extract content after Error:
                parts = line.split('Error:', 1)
                if len(parts) > 1:
                    return 'Error:' + parts[1].strip()
        
        # If "Error:" not found, return first line (limit length)
        first_line = lines[0]
        return first_line[:100] + ('...' if len(first_line) > 100 else '')
    
    def validate_sql(self, sql_file: str) -> Tuple[FResult, str]:
        """Validate SQL file
        
        Args:
            sql_file: SQL file path
            
        Returns:
            (Result enumeration, error message)
        """
        try:
            sqlite_exe = self.coverage_sqlite_path if self.coverage_sqlite_path else self.sqlite_path
            sql_path = os.path.abspath(sql_file)
            temp_db_path = None

            try:
                # Use a temporary disk database so gcov writes coverage data after process exit.
                import tempfile
                temp_db = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
                temp_db_path = temp_db.name
                temp_db.close()

                result = subprocess.run(
                    [sqlite_exe, temp_db_path, f".read {sql_path}"],
                    capture_output=True,
                    text=True,
                    timeout=self.timeout,
                    env=self._coverage_exec_env(),
                )
            finally:
                if temp_db_path and os.path.exists(temp_db_path):
                    try:
                        os.remove(temp_db_path)
                    except OSError:
                        pass
            
            # Analyze results
            if result.returncode != 0:
                stderr = result.stderr
                
                # Check for fatal errors
                fatal_errors = [
                    "segmentation fault",
                    "assertion failed",
                    "abort",
                    "signal",
                    "core dumped"
                ]
                
                for error in fatal_errors:
                    if error.lower() in stderr.lower():
                        # Extract key error information
                        error_msg = self._extract_error_message(stderr)
                        return FResult.ERROR, f"SQLite crash: {error_msg}"
                
                # Syntax errors and other normal errors
                # Extract key error information
                error_msg = self._extract_error_message(stderr)
                return FResult.FAILURE, f"SQLite error: {error_msg}"
            
            # Successful execution
            return FResult.SAFE, "Execution successful"
        
        except subprocess.TimeoutExpired:
            return FResult.TIMED_OUT, "Execution timeout"
        
        except Exception as e:
            return FResult.FAILURE, f"Validation failed: {str(e)}"
    
    def get_coverage(self) -> Dict[str, Any]:
        """Get coverage information
        
        Use gcov or llvm-cov to get coverage
        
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
            
            # Display module coverage (SQLite only has main module)
            self.logger.info("\n" + "="*60)
            self.logger.info("📊 Coverage Details:")
            self.logger.info("="*60)
            
            # Store module coverage data
            coverage_data['module_coverage'] = {}
            
            # SQLite only has main module
            for module_name, data in module_cov.items():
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
            
            self.logger.info("  (Note: SQLite uses amalgamation build, all code in one file)")
            self.logger.info("="*60 + "\n")
        
        except Exception as e:
            self.logger.verbose(f"Failed to get coverage: {e}")
            import traceback
            self.logger.verbose(traceback.format_exc())
        
        return coverage_data
