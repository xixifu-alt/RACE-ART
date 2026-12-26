"""DuckDB test target"""
import os
import subprocess
from typing import Tuple, Dict, Any

from TestDBMS.target.target import Target, FResult

# Import coverage collection tools
try:
    from TestDBMS.coverage.duckdb_coverage_collector import (
        get_coverage_paths,
        get_all_coverage,
        get_module_coverage,
        get_simulated_module_coverage
    )
    COVERAGE_AVAILABLE = True
except ImportError:
    COVERAGE_AVAILABLE = False


class DuckDBTarget(Target):
    """DuckDB test target
    
    Test DuckDB database and collect coverage information
    """
    
    def __init__(
        self,
        output_folder: str,
        duckdb_path: str = "duckdb",
        coverage_duckdb_path: str = None,
        coverage_build_dir: str = None,
        **kwargs
    ):
        """Initialize DuckDB target
        
        Args:
            output_folder: Output folder
            duckdb_path: DuckDB executable file path
            coverage_duckdb_path: DuckDB path with coverage (if available)
            coverage_build_dir: Coverage build directory (contains .gcno and .gcda files)
            **kwargs: Other parameters
        """
        super().__init__(
            dbms_type="duckdb",
            output_folder=output_folder,
            **kwargs
        )
        
        # Expand ~ and environment variables in paths
        self.duckdb_path = os.path.expanduser(duckdb_path)
        if coverage_duckdb_path:
            self.coverage_duckdb_path = os.path.expanduser(coverage_duckdb_path)
        else:
            self.coverage_duckdb_path = self.duckdb_path
        
        if coverage_build_dir:
            self.coverage_build_dir = os.path.expanduser(coverage_build_dir)
        else:
            self.coverage_build_dir = None
        
        self.logger.info(f"DuckDB path: {self.duckdb_path}")
        self.logger.info(f"Coverage DuckDB path: {self.coverage_duckdb_path}")
        if self.coverage_build_dir:
            self.logger.info(f"Coverage build directory: {self.coverage_build_dir}")
        
        # Check if coverage DuckDB exists
        if self.coverage_duckdb_path != self.duckdb_path:
            if os.path.exists(self.coverage_duckdb_path):
                self.logger.info("Detected coverage version DuckDB")
            else:
                self.logger.info(f"Warning: Coverage DuckDB path does not exist: {self.coverage_duckdb_path}")
                self.logger.info("Will use regular DuckDB, coverage collection may fail")
    
    def _runtime_duckdb_path(self) -> str:
        """Executable used for validation (prefer coverage build when present)."""
        if self.coverage_duckdb_path and os.path.isfile(self.coverage_duckdb_path):
            return self.coverage_duckdb_path
        return self.duckdb_path

    def setup_dbms(self) -> bool:
        """Setup DuckDB environment"""
        duckdb_to_use = self._runtime_duckdb_path()
        if not os.path.isfile(duckdb_to_use):
            self.logger.info(f"DuckDB executable not found: {duckdb_to_use}")
            return False
        try:
            result = subprocess.run(
                [duckdb_to_use, "-c", "SELECT 1;"],
                capture_output=True,
                text=True,
                timeout=self.timeout,
            )

            if result.returncode == 0:
                self.logger.info(f"DuckDB test successful ({duckdb_to_use})")
                return True
            else:
                err = (result.stderr or result.stdout or "").strip()
                self.logger.info(f"DuckDB test failed: {err[:300]}")
                return False

        except subprocess.TimeoutExpired:
            self.logger.info(
                f"DuckDB test timed out after {self.timeout}s ({duckdb_to_use})"
            )
            return False
        except Exception as e:
            self.logger.info(f"Failed to setup DuckDB: {e}")
            return False
    
    def cleanup_dbms(self):
        """Cleanup DuckDB environment"""
        try:
            self.logger.info("DuckDB cleanup completed")
        except Exception as e:
            self.logger.info(f"Failed to cleanup DuckDB: {e}")
    
    def validate_sql(self, sql_file: str) -> Tuple[FResult, str]:
        """Validate SQL file
        
        Args:
            sql_file: SQL file path
            
        Returns:
            (Result enumeration, error message)
        """
        try:
            # Use coverage version DuckDB to execute SQL (if configured), so coverage data can be collected
            duckdb_to_use = self._runtime_duckdb_path()
            
            # Directly use .read command to execute SQL file, no need to create temporary database
            result = subprocess.run(
                [duckdb_to_use, "-c", f".read {sql_file}"],
                capture_output=True,
                text=True,
                timeout=self.timeout
            )
            
            # Analyze results
            stderr = result.stderr
            stdout = result.stdout
            
            # Check for fatal errors
            fatal_errors = [
                "INTERNAL",
                "FATAL",
                "segmentation fault",
                "assertion failed",
                "abort",
                "signal",
                "core dumped"
            ]
            
            for error in fatal_errors:
                if error.lower() in stderr.lower() or error.lower() in stdout.lower():
                    return FResult.ERROR, f"DuckDB crash: {stderr}"
            
            # Syntax errors, etc.
            if result.returncode != 0:
                error_keywords = [
                    "syntax error",
                    "parser error",
                    "binder error",
                    "catalog error",
                    "type error"
                ]
                
                for keyword in error_keywords:
                    if keyword.lower() in stderr.lower():
                        return FResult.FAILURE, f"DuckDB error: {stderr}"
                
                # Other errors may be bugs
                return FResult.ERROR, f"DuckDB unknown error: {stderr}"
            
            # Successful execution
            return FResult.SAFE, "Execution successful"
        
        except subprocess.TimeoutExpired:
            return FResult.TIMED_OUT, "Execution timeout"
        
        except Exception as e:
            return FResult.FAILURE, f"Validation failed: {str(e)}"
    
    def get_coverage(self) -> Dict[str, Any]:
        """Get coverage information
        
        Call independent coverage collection module to maintain decoupling
        
        Returns:
            Dictionary containing coverage information
        """
        coverage_data = {
            "line_coverage": 0.0,
            "branch_coverage": 0.0,
            "module_coverage": {}
        }
        
        try:

            # Check if coverage collection tools are available
            if not COVERAGE_AVAILABLE:
                self.logger.info("Coverage collection tools not available")
                return coverage_data
            
            self.logger.info("Starting DuckDB coverage data collection...")
            
            # Determine build directory
            build_dir = None
            if self.coverage_build_dir and os.path.exists(self.coverage_build_dir):
                build_dir = self.coverage_build_dir
                self.logger.info(f"Using configured build directory: {build_dir}")
            else:
                # Use get_coverage_paths to get default paths
                paths = get_coverage_paths()
                if os.path.exists(paths['build_dir']):
                    build_dir = paths['build_dir']
                    self.logger.info(f"Using default build directory: {build_dir}")
            
            if not build_dir:
                self.logger.info("DuckDB build directory not found, cannot collect coverage")
                self.logger.info("Please ensure coverage_build_dir is configured or build script is run")
                return coverage_data
            
            # Call unified coverage collection function (get all data at once)
            self.logger.info("Calling coverage collection tools...")
            all_cov_data = get_all_coverage(build_dir)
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
            sorted_modules = sorted(module_cov.items(), 
                                   key=lambda x: x[1]['percent'], 
                                   reverse=True)
            
            for module, data in sorted_modules:
                if data['lines_total'] > 0:
                    module_percent = data['percent']
                    coverage_data['module_coverage'][module] = module_percent / 100.0
                    
                    # Use different icons to represent coverage levels
                    if module_percent >= 30:
                        icon = "✅"
                    elif module_percent >= 20:
                        icon = "⚠️"
                    else:
                        icon = "❌"
                    
                    self.logger.info(f"{icon} {module.capitalize():12s}: {module_percent:5.1f}% "
                                   f"({data['lines_hit']:,}/{data['lines_total']:,} lines)")
            
            self.logger.info("="*60)
            
            # Summary information
            self.logger.info("\n📈 Coverage Summary:")
            self.logger.info(f"  • Total line coverage: {overall_cov['lines_percent']:.1f}%")
            self.logger.info(f"  • Total branch coverage: {overall_cov['branches_percent']:.1f}%")
            self.logger.info(f"  • Total function coverage: {overall_cov['functions_percent']:.1f}%")
            
            if coverage_data['line_coverage'] == 0.0:
                self.logger.info("Warning: Coverage is 0, possible reasons:")
                self.logger.info("  1. .gcda files not found")
                self.logger.info("  2. Coverage version DuckDB not used to execute SQL")
                self.logger.info("  3. lcov tool not properly installed")
        
        except Exception as e:
            self.logger.info(f"Failed to get coverage: {e}")
            import traceback
            self.logger.info(traceback.format_exc())
        
        return coverage_data

