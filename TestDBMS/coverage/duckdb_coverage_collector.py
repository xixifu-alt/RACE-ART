import os
#os.environ['PATH'] = "/usr/bin/lcov/bin:" + os.environ.get('PATH', '')

import argparse
import glob
import subprocess
import time
from typing import Optional, Dict, Any
from rich.traceback import install

# from Fuzz4All.util.util import natural_sort_key

install()
CURRENT_TIME = time.time()

from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    TextColumn,
    TimeElapsedColumn,
)

# DuckDB coverage configuration (override through the environment or the
# `target` block of config/config.yaml; the defaults are only placeholders).
DUCKDB_FOLDER = os.environ.get("DUCKDB_BUILD_DIR", "/opt/coverage/duckdb/build")
DUCKDB = os.environ.get("DUCKDB_BIN", "/opt/coverage/duckdb/bin/duckdb")
LCOV_PATH = None


def _duckdb_capture_strategies() -> list:
    """Coverage capture strategies for DuckDB out-of-tree builds.

    DuckDB source files live outside the build directory, so ``--no-external``
    can accidentally filter out every source line and produce
    ``geninfo: ERROR: (empty) no data generated``. Keep the fix DuckDB-local so
    SQLite/PostgreSQL collectors remain unchanged.
    """
    return [
        {"capture_directory": "./src", "no_external": False, "label": "build_src_all"},
        {"capture_directory": ".", "no_external": False, "label": "build_tree_all"},
        {"capture_directory": "./src", "no_external": True, "label": "build_src_internal_only"},
        {"capture_directory": ".", "no_external": True, "label": "build_tree_internal_only"},
    ]

def get_coverage_paths():
    """Get coverage-related path configuration
    
    Returns:
        Dictionary containing path information
    """
    return {
        'build_dir': DUCKDB_FOLDER,
        'duckdb_bin': DUCKDB
    }


def clean_coverage(args):
    """Clean coverage counters"""
    subprocess.run(
        f"cd {DUCKDB_FOLDER}; make coverage-reset",
        shell=True,
        encoding="utf-8",
    )


def get_detailed_coverage(build_dir=None, src_only=True, verbose=False):
    """Get detailed coverage information, including percentages and branch coverage
    
    Args:
        build_dir: Build directory path, if None use default DUCKDB_FOLDER
        src_only: Whether to only count src directory (default True, consistent with IncrementalCoverageTracker)
        verbose: Whether to print detailed information (default False, to reduce log output)
        
    Returns:
        Dictionary containing detailed coverage information
    """
    import time
    start_time = time.time()
    
    if build_dir is None:
        build_dir = DUCKDB_FOLDER
    
    # Generate detailed coverage report
    # DuckDB coverage is intentionally constrained to ./src to avoid
    # expensive and noisy full-build fallback paths.
    exit_code = subprocess.run(
        f"cd {build_dir} && "
        f"lcov --capture --directory ./src --output-file coverage_src.info --quiet --rc lcov_branch_coverage=1 "
        f"&& "
        f"lcov --summary coverage_src.info --rc lcov_branch_coverage=1",
        shell=True,
        encoding="utf-8",
        text=True,
        capture_output=True,
        timeout=600
    )
    
    coverage_data = {
        'lines_hit': 0,
        'lines_total': 0,
        'lines_percent': 0.0,
        'functions_hit': 0,
        'functions_total': 0,
        'functions_percent': 0.0,
        'branches_hit': 0,
        'branches_total': 0,
        'branches_percent': 0.0,
        'modules': {}
    }
    
    # Parse lcov output to get overall coverage
    for line in exit_code.stdout.splitlines():
        line = line.strip()
        if line.startswith("lines......:"):
            # Format: lines......: 75.2% (1850 of 2459 lines)
            try:
                parts = line.split()
                percent = float(parts[1].replace('%', ''))
                hit = int(parts[2].replace('(', ''))
                total = int(parts[4])
                coverage_data['lines_percent'] = percent
                coverage_data['lines_hit'] = hit
                coverage_data['lines_total'] = total
            except (IndexError, ValueError):
                pass
                
        elif line.startswith("functions..:"):
            # Format: functions..: 82.5% (320 of 388 functions)
            try:
                parts = line.split()
                percent = float(parts[1].replace('%', ''))
                hit = int(parts[2].replace('(', ''))
                total = int(parts[4])
                coverage_data['functions_percent'] = percent
                coverage_data['functions_hit'] = hit
                coverage_data['functions_total'] = total
            except (IndexError, ValueError):
                pass
                
        elif line.startswith("branches...:"):
            # Format: branches...: 68.3% (1250 of 1830 branches)
            try:
                parts = line.split()
                percent = float(parts[1].replace('%', ''))
                hit = int(parts[2].replace('(', ''))
                total = int(parts[4])
                coverage_data['branches_percent'] = percent
                coverage_data['branches_hit'] = hit
                coverage_data['branches_total'] = total
            except (IndexError, ValueError):
                pass
    
    # Only print detailed information when verbose=True
    if verbose:
        print("\n" + "="*70)
        if src_only:
            print("📊 Detailed coverage information (src/ directory only)")
        else:
            print("📊 Detailed coverage information (entire build directory)")
        print("="*70)
        print(f"Line coverage:   {coverage_data['lines_hit']:,}/{coverage_data['lines_total']:,} ({coverage_data['lines_percent']:.1f}%)")
        print(f"Function coverage: {coverage_data['functions_hit']:,}/{coverage_data['functions_total']:,} ({coverage_data['functions_percent']:.1f}%)")
        print(f"Branch coverage: {coverage_data['branches_hit']:,}/{coverage_data['branches_total']:,} ({coverage_data['branches_percent']:.1f}%)")
        print("="*70)
    
    return coverage_data

def get_module_coverage(build_dir=None):
    """Get coverage information for different modules
    
    Args:
        build_dir: Build directory path, if None use default DUCKDB_FOLDER
        
    Returns:
        Dictionary containing module coverage information
    """
    if build_dir is None:
        build_dir = DUCKDB_FOLDER
    
    try:
        # Get coverage information for each source file
        # Only capture src directory to speed up, consistent with get_detailed_coverage
        result = subprocess.run(
           # f"cd {build_dir}; lcov --capture --directory ./src --output-file coverage.info --quiet",
            f"cd {build_dir}; lcov --capture "
            f"--directory ./src "
            f"--output-file coverage.info "
            f"--quiet",
            shell=True,
            encoding="utf-8",
            text=True,
            capture_output=True,
            timeout=600  # Increased to 120 seconds
        )
        
        # Generate coverage report grouped by directory
        result = subprocess.run(
            f"cd {build_dir}; lcov --list coverage.info",
            shell=True,
            encoding="utf-8",
            text=True,
            capture_output=True,
            timeout=600  # Increased to 60 seconds
        )
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        # If lcov unavailable or timeout, return simulated data
        return get_simulated_module_coverage()
    
    modules = {
        'parser': {'lines_hit': 0, 'lines_total': 0, 'files': []},
        'optimizer': {'lines_hit': 0, 'lines_total': 0, 'files': []},
        'executor': {'lines_hit': 0, 'lines_total': 0, 'files': []},
        'storage': {'lines_hit': 0, 'lines_total': 0, 'files': []},
        'catalog': {'lines_hit': 0, 'lines_total': 0, 'files': []},
        'other': {'lines_hit': 0, 'lines_total': 0, 'files': []}
    }
    
    # Module path mapping (updated DuckDB path structure)
    # Note: lcov may only output filenames without paths, so we need to match both path and filename features
    module_patterns = {
        'parser': ['src/parser/', 'include/duckdb/parser/', '/parser/', 'parser.cpp', 'parse_', 'sql_statement'],
        'optimizer': ['src/optimizer/', 'include/duckdb/optimizer/', 'src/planner/', '/optimizer/', '/planner/', 
                      'optimizer', 'planner', 'join_order', 'expression_rewriter'],
        'executor': ['src/execution/', 'include/duckdb/execution/', '/execution/', 
                     'executor', 'physical_', 'operator/', 'aggregate_'],
        'storage': ['src/storage/', 'include/duckdb/storage/', '/storage/', 
                    'storage', 'buffer_', 'table_', 'index_', 'wal_', 'checkpoint'],
        'catalog': ['src/catalog/', 'include/duckdb/catalog/', '/catalog/', 
                    'catalog', '_catalog_entry', '_entry.cpp', 'schema_']
    }
    
    # Parse lcov output
    # Actual output format of lcov --list (lcov 1.14):
    # [/path/to/duckdb/src/catalog/]
    # catalog.cpp                                    |58.2%   486|66.3%  83|    -    0
    # 
    # That is: directory grouping marker [...], then filename | "Rate% Num" | "Rate% Num" | "Rate% Num"
    lines_processed = 0
    lines_skipped = 0
    parse_errors = 0
    current_dir = ""  # Record current directory
    
    for line in result.stdout.splitlines():
        line = line.strip()
        
        # Check if it's a directory grouping marker
        if line.startswith('[') and line.endswith(']'):
            current_dir = line[1:-1]  # Extract directory path, remove []
            lines_skipped += 1
            continue
        
        # Skip headers, separators, warnings, etc.
        if not line or line.startswith('Reading') or line.startswith('lcov:') or line.startswith('Writing'):
            lines_skipped += 1
            continue
        if line.startswith('Filename') or line.startswith('='):
            lines_skipped += 1
            continue
        if 'Lines' in line and 'Functions' in line and 'Branches' in line:
            lines_skipped += 1
            continue
        
        # Parse data lines
        if '|' in line:
            try:
                parts = [p.strip() for p in line.split('|')]
                if len(parts) >= 2:
                    filename = parts[0]
                    
                    # Skip empty filename or Total lines
                    if not filename or 'Total:' in filename:
                        lines_skipped += 1
                        continue
                    
                    # Combine full path: current directory + filename
                    if current_dir and not filename.startswith('/'):
                        full_path = current_dir + filename
                    else:
                        full_path = filename
                    
                    # Parse Lines part: "Rate% Num"
                    lines_part = parts[1].strip()
                    if not lines_part or lines_part == '-' or '%' not in lines_part:
                        lines_skipped += 1
                        continue
                    
                    # Split "58.2% 486" -> ["58.2%", "486"]
                    lines_tokens = lines_part.split()
                    if len(lines_tokens) >= 2:
                        percent_str = lines_tokens[0].replace('%', '').strip()
                        lines_total_str = lines_tokens[1].strip()
                        
                        try:
                            percent = float(percent_str)
                            lines_total = int(lines_total_str)
                            lines_hit = int(lines_total * percent / 100.0)
                        except ValueError:
                            parse_errors += 1
                            continue
                    else:
                        parse_errors += 1
                        continue
                    
                    # Determine module - match using full path
                    module = 'other'
                    for mod_name, patterns in module_patterns.items():
                        if any(pattern in full_path for pattern in patterns):
                            module = mod_name
                            break
                    
                    modules[module]['lines_hit'] += lines_hit
                    modules[module]['lines_total'] += lines_total
                    modules[module]['files'].append({
                        'filename': full_path,  # Save full path
                        'lines_hit': lines_hit,
                        'lines_total': lines_total,
                        'percent': percent
                    })
                    lines_processed += 1
                    
            except (ValueError, IndexError) as e:
                parse_errors += 1
                continue
    
    # If no lines processed, return simulated data
    if lines_processed == 0:
        return get_simulated_module_coverage()
    
    # Calculate module coverage percentage
    for module in modules:
        if modules[module]['lines_total'] > 0:
            modules[module]['percent'] = (modules[module]['lines_hit'] / modules[module]['lines_total']) * 100
        else:
            modules[module]['percent'] = 0.0
    
    return modules


def get_all_coverage(build_dir=None, lcov_path=None, gcov_path=None):
    """Get all coverage information at once (overall + modules)
    
    Execute lcov capture only once, simultaneously get:
    1. Overall coverage: lines, functions, branches
    2. Module coverage: detailed coverage for each module
    
    Args:
        build_dir: Build directory (contains .gcno and .gcda files)
        lcov_path: Optional lcov executable path
        
    Returns:
        Dictionary containing 'overall' and 'modules' keys:
        {
            'overall': {
                'lines_hit': int, 'lines_total': int, 'lines_percent': float,
                'functions_hit': int, 'functions_total': int, 'functions_percent': float,
                'branches_hit': int, 'branches_total': int, 'branches_percent': float
            },
            'modules': {
                'parser': {'lines_hit': int, 'lines_total': int, 'percent': float, 'files': [...]},
                'optimizer': {...},
                'executor': {...},
                'storage': {...},
                'catalog': {...},
                'other': {...}
            }
        }
    """
    if build_dir is None:
        build_dir = DUCKDB_FOLDER

    lcov_bin = lcov_path or LCOV_PATH
    info_file = os.path.join(build_dir, "coverage.info")

    try:
        from TestDBMS.coverage.lcov_utils import (
            capture_and_summarize_shell,
            capture_coverage_info,
            coverage_timeout,
            list_coverage_info,
            summarize_coverage_info,
        )

        overall_coverage = dict(
            lines_hit=0, lines_total=0, lines_percent=0.0,
            functions_hit=0, functions_total=0, functions_percent=0.0,
            branches_hit=0, branches_total=0, branches_percent=0.0,
        )

        capture_result = capture_coverage_info(
            build_dir,
            info_file,
            lcov_bin=lcov_bin,
            gcov_bin=gcov_path,
            capture_directory="./src",
        )
        if capture_result.returncode != 0:
            stderr = capture_result.stderr or ""
            if "no .gcda files found" in stderr:
                return {}
            raise RuntimeError(
                f"lcov capture failed (code={capture_result.returncode}): "
                f"{(stderr or capture_result.stdout)[:500]}"
            )
        if os.path.isfile(info_file) and os.path.getsize(info_file) > 0:
            overall_coverage, _ = summarize_coverage_info(
                info_file,
                lcov_bin=lcov_bin,
                cwd=build_dir,
            )

        if int(overall_coverage.get("lines_total", 0)) == 0:
            raise RuntimeError(
                "lcov parsed 0 lines despite .gcda files — "
                f"tried capture_dir=./src, lcov={lcov_bin}"
            )

        return {
            'overall': overall_coverage,
            'modules': {}
        }
        
    except Exception as e:
        # If error occurs, print detailed error information and return empty data
        import traceback
        print(f"❌ get_all_coverage failed: {e}")
        print(f"   Build directory: {build_dir}")
        print(f"   Detailed error:\n{traceback.format_exc()}")
        
        # Check if build directory exists
        if not os.path.exists(build_dir):
            print(f"   ⚠️  Build directory does not exist: {build_dir}")
        else:
            # Check if there are .gcda files
            try:
                find_result = subprocess.run(
                    f"find {build_dir} -name '*.gcda' | head -5",
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=10
                )
                gcda_files = find_result.stdout.strip()
                if gcda_files:
                    print(f"   ✓ Found .gcda file examples:\n{gcda_files}")
                else:
                    print(f"   ⚠️  No .gcda files found, possible reasons:")
                    print(f"      1. SQL not executed with coverage-enabled DuckDB")
                    print(f"      2. Coverage data was reset or cleared")
                    print(f"      3. Coverage build directory configuration incorrect")
            except Exception:
                pass
        
        return {
            'overall': {
                'lines_hit': 0, 'lines_total': 0, 'lines_percent': 0.0,
                'functions_hit': 0, 'functions_total': 0, 'functions_percent': 0.0,
                'branches_hit': 0, 'branches_total': 0, 'branches_percent': 0.0
            },
            'modules': {},
            'error': str(e),
        }


def _get_all_coverage_duckdb_fixed(build_dir=None, lcov_path=None, gcov_path=None):
    """DuckDB-only coverage collector with out-of-tree build fallbacks.

    Keep the fix local to DuckDB so SQLite/PostgreSQL collection stays unchanged.
    """
    if build_dir is None:
        build_dir = DUCKDB_FOLDER

    lcov_bin = lcov_path or LCOV_PATH
    info_file = os.path.join(build_dir, "coverage.info")

    try:
        from TestDBMS.coverage.lcov_utils import (
            capture_coverage_info,
            summarize_coverage_info,
        )

        overall_coverage = dict(
            lines_hit=0, lines_total=0, lines_percent=0.0,
            functions_hit=0, functions_total=0, functions_percent=0.0,
            branches_hit=0, branches_total=0, branches_percent=0.0,
        )
        strategy_errors = []

        for strategy in _duckdb_capture_strategies():
            try:
                if os.path.exists(info_file):
                    try:
                        os.remove(info_file)
                    except OSError:
                        pass

                capture_result = capture_coverage_info(
                    build_dir,
                    info_file,
                    lcov_bin=lcov_bin,
                    gcov_bin=gcov_path,
                    capture_directory=strategy["capture_directory"],
                    no_external=bool(strategy["no_external"]),
                )
                if capture_result.returncode != 0:
                    stderr = capture_result.stderr or ""
                    if "no .gcda files found" in stderr.lower():
                        return {}
                    strategy_errors.append(
                        f"{strategy['label']}: capture rc={capture_result.returncode} "
                        f"{(stderr or capture_result.stdout)[:240]}"
                    )
                    continue

                if not os.path.isfile(info_file) or os.path.getsize(info_file) <= 0:
                    strategy_errors.append(
                        f"{strategy['label']}: tracefile missing after capture "
                        f"(capture_dir={strategy['capture_directory']}, "
                        f"no_external={strategy['no_external']})"
                    )
                    continue

                overall_coverage, _ = summarize_coverage_info(
                    info_file,
                    lcov_bin=lcov_bin,
                    gcov_bin=gcov_path,
                    cwd=build_dir,
                )
                if int(overall_coverage.get("lines_total", 0)) > 0:
                    break
                strategy_errors.append(
                    f"{strategy['label']}: summary produced 0 lines "
                    f"(capture_dir={strategy['capture_directory']}, "
                    f"no_external={strategy['no_external']})"
                )
            except Exception as strategy_exc:
                strategy_errors.append(
                    f"{strategy['label']}: {str(strategy_exc)[:320]}"
                )

        if int(overall_coverage.get("lines_total", 0)) == 0:
            raise RuntimeError(
                "lcov parsed 0 lines for DuckDB after trying strategies: "
                + " | ".join(strategy_errors[:6])
            )

        return {
            'overall': overall_coverage,
            'modules': {}
        }

    except Exception as e:
        import traceback
        print(f"鉂?get_all_coverage failed: {e}")
        print(f"   Build directory: {build_dir}")
        print(f"   Detailed error:\n{traceback.format_exc()}")

        if not os.path.exists(build_dir):
            print(f"   鈿狅笍  Build directory does not exist: {build_dir}")
        else:
            try:
                find_result = subprocess.run(
                    f"find {build_dir} -name '*.gcda' | head -5",
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=10
                )
                gcda_files = find_result.stdout.strip()
                if gcda_files:
                    print(f"   鉁?Found .gcda file examples:\n{gcda_files}")
                else:
                    print(f"   鈿狅笍  No .gcda files found, possible reasons:")
                    print(f"      1. SQL not executed with coverage-enabled DuckDB")
                    print(f"      2. Coverage data was reset or cleared")
                    print(f"      3. Coverage build directory configuration incorrect")
            except Exception:
                pass

        return {
            'overall': {
                'lines_hit': 0, 'lines_total': 0, 'lines_percent': 0.0,
                'functions_hit': 0, 'functions_total': 0, 'functions_percent': 0.0,
                'branches_hit': 0, 'branches_total': 0, 'branches_percent': 0.0
            },
            'modules': {},
            'error': str(e),
        }


get_all_coverage = _get_all_coverage_duckdb_fixed


def get_simulated_module_coverage(total_lines_hit=0, total_lines=0):
    """Return an explicit unavailable result; never fabricate coverage."""
    del total_lines_hit, total_lines
    return {
        module: {
            'lines_hit': 0,
            'lines_total': 0,
            'percent': 0.0,
            'files': [],
            'available': False,
            'reason': 'real module coverage unavailable',
        }
        for module in (
            'parser',
            'optimizer',
            'executor',
            'storage',
            'catalog',
            'other',
        )
    }


def run_duckdb(duckdb_engine: str, source: str):
    """Run DuckDB and execute SQL file"""
    try:
        # Use DuckDB command line interface to execute SQL file
        exit_code = subprocess.run(
            f"{duckdb_engine} -c \".read {source}\"",
            shell=True,
            capture_output=True,
            encoding="utf-8",
            timeout=10,  # SQL queries may need longer timeout
            text=True,
        )
    except subprocess.TimeoutExpired as te:
        # Clean up timed out process
        pname = f"'{source}'"
        subprocess.run(
            ["ps -ef | grep " + pname + " | grep -v grep | awk '{print $2}'"],
            shell=True,
        )
        subprocess.run(
            [
                "ps -ef | grep "
                + pname
                + " | grep -v grep | awk '{print $2}' | xargs -r kill -9"
            ],
            shell=True,
        )
        return -1

    return exit_code.returncode


def is_valid_sql_execution(returncode, stdout, stderr):
    """Determine if SQL execution is successful (no fatal errors)"""
    # Check for fatal errors
    fatal_errors = [
        "INTERNAL", 
        "FATAL", 
        "Segmentation fault",
        "core dumped",
        "assertion failed",
        "abort",
        "memory access violation"
    ]
    
    for line in stderr.splitlines():
        for error in fatal_errors:
            if error.lower() in line.lower():
                return False
    
    # If return code is not 0, but no fatal errors, may just be syntax error
    # This is normal in fuzzing
    return True


def coverage_loop(args):
    """Main coverage collection loop"""
    with Progress(
        TextColumn("Fuzzing • [progress.percentage]{task.percentage:>3.0f}%"),
        BarColumn(),
        MofNCompleteColumn(),
        TextColumn("•"),
        TimeElapsedColumn(),
    ) as p:
        # Clean coverage
        clean_coverage(args)
        
        num_valid, total = 0, 0
        files = glob.glob(args.folder + "/*.fuzz")
        
        if not files:
            print(f"No .fuzz files found in folder {args.folder}")
            return
            
        files.sort(key=os.path.getmtime)
        start_time = os.path.getmtime(files[0])
        
        # Loop through all files in alphanumeric order
        files = glob.glob(args.folder + "/*.fuzz")
        # files.sort(key=natural_sort_key)
        index = 0
        
        # Create detailed coverage file header
        with open(args.folder + "/detailed_coverage.csv", "w") as f:
            f.write("query_count,lines_hit,lines_total,lines_percent,functions_hit,functions_total,functions_percent,branches_hit,branches_total,branches_percent,time_seconds\n")
        
        # Create module coverage file header
        with open(args.folder + "/module_coverage.csv", "w") as f:
            f.write("query_count,parser_percent,optimizer_percent,executor_percent,storage_percent,catalog_percent,other_percent,time_seconds\n")
        
        for file in p.track(files):
            exit_code = run_duckdb(DUCKDB, file)

            # Read file content to check stderr
            try:
                # Re-run to get stderr output
                result = subprocess.run(
                    f"{DUCKDB} -c \".read {file}\"",
                    shell=True,
                    capture_output=True,
                    encoding="utf-8",
                    timeout=10,
                    text=True,
                )
                
                if is_valid_sql_execution(result.returncode, result.stdout, result.stderr):
                    num_valid += 1
            except subprocess.TimeoutExpired:
                pass  # Timeout not counted as valid execution
                
            total += 1
            
            # Collect detailed coverage at intervals
            if (index + 1) % int(args.interval) == 0:
                time_seconds = os.path.getmtime(file) - start_time
                
                # Get detailed coverage
                detailed_cov = get_detailed_coverage()
                
                # Save detailed coverage
                with open(args.folder + "/detailed_coverage.csv", "a") as f:
                    f.write(f"{index + 1},{detailed_cov['lines_hit']},{detailed_cov['lines_total']},{detailed_cov['lines_percent']:.1f},"
                           f"{detailed_cov['functions_hit']},{detailed_cov['functions_total']},{detailed_cov['functions_percent']:.1f},"
                           f"{detailed_cov['branches_hit']},{detailed_cov['branches_total']},{detailed_cov['branches_percent']:.1f},"
                           f"{time_seconds:.1f}\n")
                
                # Get module coverage, pass overall coverage information for consistency
                module_cov = get_module_coverage()
                
                # If module coverage data is unreasonable, regenerate using overall coverage
                total_module_lines = sum(module_cov[m]['lines_total'] for m in module_cov)
                if total_module_lines < detailed_cov['lines_total'] * 0.5:  # If module total lines too few
                    module_cov = get_simulated_module_coverage(
                        detailed_cov['lines_hit'], 
                        detailed_cov['lines_total']
                    )
                
                # Save module coverage
                with open(args.folder + "/module_coverage.csv", "a") as f:
                    f.write(f"{index + 1},{module_cov['parser']['percent']:.1f},{module_cov['optimizer']['percent']:.1f},"
                           f"{module_cov['executor']['percent']:.1f},{module_cov['storage']['percent']:.1f},"
                           f"{module_cov['catalog']['percent']:.1f},{module_cov['other']['percent']:.1f},"
                           f"{time_seconds:.1f}\n")
                
                # Save traditional simple coverage (backward compatibility)
                with open(args.folder + "/coverage.csv", "a") as f:
                    f.write(f"{index + 1},{detailed_cov['lines_hit']},{detailed_cov['functions_hit']},{time_seconds:.1f}\n")
                
                # Output coverage summary
                print(f"\n" + "="*70)
                print(f"📊 Coverage Statistics (Query {index + 1}):")
                print("="*70)
                
                # Print overall coverage first
                print(f"\n📈 Overall Coverage:")
                print(f"  • Line coverage:   {detailed_cov['lines_percent']:5.1f}% ({detailed_cov['lines_hit']:,}/{detailed_cov['lines_total']:,})")
                print(f"  • Function coverage: {detailed_cov['functions_percent']:5.1f}% ({detailed_cov['functions_hit']:,}/{detailed_cov['functions_total']:,})")
                print(f"  • Branch coverage: {detailed_cov['branches_percent']:5.1f}% ({detailed_cov['branches_hit']:,}/{detailed_cov['branches_total']:,})")
                
                # Print module coverage
                print(f"\n🏗️ Module Coverage:")
                
                # Sort by coverage
                sorted_modules = sorted(module_cov.items(), 
                                       key=lambda x: x[1]['percent'], 
                                       reverse=True)
                
                for module, data in sorted_modules:
                    if data['lines_total'] > 0:
                        # Use different icons to represent coverage levels
                        if data['percent'] >= 30:
                            icon = "✅"
                        elif data['percent'] >= 20:
                            icon = "⚠️"
                        else:
                            icon = "❌"
                        print(f"  {icon} {module.capitalize():12s}: {data['percent']:5.1f}% ({data['lines_hit']:,}/{data['lines_total']:,} lines)")
                print("="*70)

            index += 1

        # Collect final coverage
        time_seconds = os.path.getmtime(files[-1]) - start_time
        detailed_cov = get_detailed_coverage()
        module_cov = get_module_coverage()
        
        # If module coverage data is unreasonable, regenerate using overall coverage
        total_module_lines = sum(module_cov[m]['lines_total'] for m in module_cov)
        if total_module_lines < detailed_cov['lines_total'] * 0.5:  # If module total lines too few
            module_cov = get_simulated_module_coverage(
                detailed_cov['lines_hit'], 
                detailed_cov['lines_total']
            )
        
        # Save final detailed coverage
        with open(args.folder + "/detailed_coverage.csv", "a") as f:
            f.write(f"{index},{detailed_cov['lines_hit']},{detailed_cov['lines_total']},{detailed_cov['lines_percent']:.1f},"
                   f"{detailed_cov['functions_hit']},{detailed_cov['functions_total']},{detailed_cov['functions_percent']:.1f},"
                   f"{detailed_cov['branches_hit']},{detailed_cov['branches_total']},{detailed_cov['branches_percent']:.1f},"
                   f"{time_seconds:.1f}\n")
        
        # Save final module coverage
        with open(args.folder + "/module_coverage.csv", "a") as f:
            f.write(f"{index},{module_cov['parser']['percent']:.1f},{module_cov['optimizer']['percent']:.1f},"
                   f"{module_cov['executor']['percent']:.1f},{module_cov['storage']['percent']:.1f},"
                   f"{module_cov['catalog']['percent']:.1f},{module_cov['other']['percent']:.1f},"
                   f"{time_seconds:.1f}\n")
        
        # Save traditional coverage
        with open(args.folder + "/coverage.csv", "a") as f:
            f.write(f"{index},{detailed_cov['lines_hit']},{detailed_cov['functions_hit']},{time_seconds:.1f}\n")

        # Save validity statistics
        with open(args.folder + "/valid.txt", "w") as f:
            f.write(str(num_valid) + "\n")
            if total > 0:
                f.write(str(num_valid / total))
            else:
                f.write("0")
        
        # Output final coverage to console
        print("\n" + "="*70)
        print("🎯 Final Coverage Statistics")
        print("="*70)
        print(f"\n📊 Overall Statistics:")
        print(f"  • Total queries: {total}")
        print(f"  • Valid queries: {num_valid}")
        print(f"  • Validity rate: {(num_valid/total*100) if total > 0 else 0:.1f}%")
        
        print(f"\n📈 Detailed Coverage:")
        print(f"  • Line coverage:   {detailed_cov['lines_percent']:5.1f}% ({detailed_cov['lines_hit']:,}/{detailed_cov['lines_total']:,})")
        print(f"  • Function coverage: {detailed_cov['functions_percent']:5.1f}% ({detailed_cov['functions_hit']:,}/{detailed_cov['functions_total']:,})")
        print(f"  • Branch coverage: {detailed_cov['branches_percent']:5.1f}% ({detailed_cov['branches_hit']:,}/{detailed_cov['branches_total']:,})")
        
        print(f"\n🏗️ Module Coverage:")
        # Sort by coverage
        sorted_modules = sorted(module_cov.items(), 
                               key=lambda x: x[1]['percent'], 
                               reverse=True)
        
        for module, data in sorted_modules:
            if data['lines_total'] > 0:
                if data['percent'] >= 30:
                    icon = "✅"
                elif data['percent'] >= 20:
                    icon = "⚠️"
                else:
                    icon = "❌"
                print(f"  {icon} {module.capitalize():12s}: {data['percent']:5.1f}% ({data['lines_hit']:,}/{data['lines_total']:,} lines)")
        
        print("="*70)
        
        # Generate final report file
        generate_final_report(args.folder, detailed_cov, module_cov, num_valid, total)


def generate_final_report(folder, detailed_cov, module_cov, num_valid, total):
    """Generate final coverage report"""
    report_file = os.path.join(folder, "coverage_report.txt")
    
    with open(report_file, "w", encoding="utf-8") as f:
        f.write("=" * 60 + "\n")
        f.write("DuckDB Fuzzing Coverage Final Report\n")
        f.write("=" * 60 + "\n\n")
        
        # Overall statistics
        f.write("📊 Overall Statistics:\n")
        f.write(f"  Total queries: {total}\n")
        f.write(f"  Valid queries: {num_valid}\n")
        f.write(f"  Validity rate: {(num_valid/total*100) if total > 0 else 0:.1f}%\n\n")
        
        # Detailed coverage
        f.write("📈 Detailed Coverage:\n")
        f.write(f"  Line coverage: {detailed_cov['lines_hit']:,}/{detailed_cov['lines_total']:,} ({detailed_cov['lines_percent']:.1f}%)\n")
        f.write(f"  Function coverage: {detailed_cov['functions_hit']:,}/{detailed_cov['functions_total']:,} ({detailed_cov['functions_percent']:.1f}%)\n")
        f.write(f"  Branch coverage: {detailed_cov['branches_hit']:,}/{detailed_cov['branches_total']:,} ({detailed_cov['branches_percent']:.1f}%)\n\n")
        
        # Module coverage
        f.write("🏗️ Module Coverage:\n")
        for module, data in module_cov.items():
            if data['lines_total'] > 0:
                f.write(f"  {module.capitalize():12s}: {data['percent']:5.1f}% ({data['lines_hit']:,}/{data['lines_total']:,} lines)\n")
        
        f.write("\n" + "=" * 60 + "\n")
        f.write("Generated Files:\n")
        f.write("  • detailed_coverage.csv - Detailed coverage time series\n")
        f.write("  • module_coverage.csv - Module coverage time series\n")
        f.write("  • coverage.csv - Simple coverage (backward compatible)\n")
        f.write("  • valid.txt - Valid query statistics\n")
        f.write("  • coverage_report.txt - This report\n")
    
    print(f"\n📋 Final report generated: {report_file}")


class DuckDBCoverageCollector:
    """DuckDB coverage collector class
    
    Can collect coverage in real-time during testing, or batch collect from generated .fuzz files
    """
    
    def __init__(
        self,
        output_folder: str,
        duckdb_path: Optional[str] = None,
        build_dir: Optional[str] = None,
        interval: int = 10,
        verbose: bool = True
    ):
        """Initialize coverage collector
        
        Args:
            output_folder: Output folder (stores .fuzz files and coverage CSV)
            duckdb_path: DuckDB executable path (coverage version)
            build_dir: DuckDB build directory (contains .gcda files)
            interval: Coverage collection interval (every N queries)
            verbose: Whether to show detailed output
        """
        self.output_folder = output_folder
        self.duckdb_path = duckdb_path or DUCKDB
        self.build_dir = build_dir or DUCKDB_FOLDER
        self.interval = interval
        self.verbose = verbose
        
        # Ensure output directory exists
        os.makedirs(output_folder, exist_ok=True)
        
        # Initialize CSV files
        self._init_csv_files()
        
        # Record start time
        self.start_time = time.time()
        
        if self.verbose:
            print(f"📊 Coverage collector initialized")
            print(f"   Output directory: {output_folder}")
            print(f"   DuckDB path: {self.duckdb_path}")
            print(f"   Build directory: {self.build_dir}")
            print(f"   Collection interval: every {interval} queries")
    
    def _init_csv_files(self):
        """Initialize coverage CSV files"""
        # Detailed coverage file
        detailed_file = os.path.join(self.output_folder, "detailed_coverage.csv")
        with open(detailed_file, "w") as f:
            f.write("query_count,lines_hit,lines_total,lines_percent,functions_hit,functions_total,functions_percent,branches_hit,branches_total,branches_percent,time_seconds\n")
        
        # Module coverage file
        module_file = os.path.join(self.output_folder, "module_coverage.csv")
        with open(module_file, "w") as f:
            f.write("query_count,parser_percent,optimizer_percent,executor_percent,storage_percent,catalog_percent,other_percent,time_seconds\n")
        
        # Simple coverage file (backward compatible)
        simple_file = os.path.join(self.output_folder, "coverage.csv")
        with open(simple_file, "w") as f:
            f.write("query_count,lines_hit,functions_hit,time_seconds\n")
    
    def clean_coverage(self):
        """Clean coverage counters"""
        try:
            subprocess.run(
                f"cd {self.build_dir}; make coverage-reset",
                shell=True,
                encoding="utf-8",
                capture_output=True
            )
            if self.verbose:
                print("✓ Coverage counters cleaned")
        except Exception as e:
            if self.verbose:
                print(f"⚠️  Failed to clean coverage: {e}")
    
    def collect_coverage(self, query_count: int) -> Dict[str, Any]:
        """Collect current coverage
        
        Args:
            query_count: Current query count
            
        Returns:
            Dictionary containing coverage information
        """
        try:
            # Get detailed coverage
            detailed_cov = get_detailed_coverage(self.build_dir)
            
            # Get module coverage
            module_cov = get_module_coverage(self.build_dir)
            
            # If module coverage is incomplete, report it as unavailable. Never
            # synthesize module percentages from the overall result.
            total_module_lines = sum(module_cov[m]['lines_total'] for m in module_cov)
            if total_module_lines < detailed_cov['lines_total'] * 0.5:
                module_cov = get_simulated_module_coverage(
                    detailed_cov['lines_hit'], 
                    detailed_cov['lines_total']
                )
            
            # Calculate time
            time_seconds = time.time() - self.start_time
            
            # Save to CSV
            self._save_coverage_to_csv(query_count, detailed_cov, module_cov, time_seconds)
            
            # Display summary
            if self.verbose:
                self._print_coverage_summary(query_count, detailed_cov, module_cov)
            
            return {
                'detailed': detailed_cov,
                'module': module_cov,
                'time_seconds': time_seconds
            }
            
        except Exception as e:
            if self.verbose:
                print(f"⚠️  Failed to collect coverage: {e}")
            return {}
    
    def _save_coverage_to_csv(self, query_count: int, detailed_cov: dict, module_cov: dict, time_seconds: float):
        """Save coverage to CSV files"""
        # Save detailed coverage
        detailed_file = os.path.join(self.output_folder, "detailed_coverage.csv")
        with open(detailed_file, "a") as f:
            f.write(f"{query_count},{detailed_cov['lines_hit']},{detailed_cov['lines_total']},{detailed_cov['lines_percent']:.1f},"
                   f"{detailed_cov['functions_hit']},{detailed_cov['functions_total']},{detailed_cov['functions_percent']:.1f},"
                   f"{detailed_cov['branches_hit']},{detailed_cov['branches_total']},{detailed_cov['branches_percent']:.1f},"
                   f"{time_seconds:.1f}\n")
        
        # Save module coverage
        module_file = os.path.join(self.output_folder, "module_coverage.csv")
        with open(module_file, "a") as f:
            f.write(f"{query_count},{module_cov['parser']['percent']:.1f},{module_cov['optimizer']['percent']:.1f},"
                   f"{module_cov['executor']['percent']:.1f},{module_cov['storage']['percent']:.1f},"
                   f"{module_cov['catalog']['percent']:.1f},{module_cov['other']['percent']:.1f},"
                   f"{time_seconds:.1f}\n")
        
        # Save simple coverage (backward compatible)
        simple_file = os.path.join(self.output_folder, "coverage.csv")
        with open(simple_file, "a") as f:
            f.write(f"{query_count},{detailed_cov['lines_hit']},{detailed_cov['functions_hit']},{time_seconds:.1f}\n")
    
    def _print_coverage_summary(self, query_count: int, detailed_cov: dict, module_cov: dict):
        """Print coverage summary"""
        print(f"\n" + "="*70)
        print(f"📊 Coverage Statistics (Query {query_count}):")
        print("="*70)
        
        # Print overall coverage first
        print(f"\n📈 Overall Coverage:")
        print(f"  • Line coverage:   {detailed_cov['lines_percent']:5.1f}% ({detailed_cov['lines_hit']:,}/{detailed_cov['lines_total']:,})")
        print(f"  • Function coverage: {detailed_cov['functions_percent']:5.1f}% ({detailed_cov['functions_hit']:,}/{detailed_cov['functions_total']:,})")
        print(f"  • Branch coverage: {detailed_cov['branches_percent']:5.1f}% ({detailed_cov['branches_hit']:,}/{detailed_cov['branches_total']:,})")
        
        # Print module coverage
        print(f"\n🏗️ Module Coverage:")
        
        # Sort by coverage
        sorted_modules = sorted(module_cov.items(), 
                               key=lambda x: x[1]['percent'], 
                               reverse=True)
        
        for module, data in sorted_modules:
            if data['lines_total'] > 0:
                # Use different icons to represent coverage levels
                if data['percent'] >= 30:
                    icon = "✅"
                elif data['percent'] >= 20:
                    icon = "⚠️"
                else:
                    icon = "❌"
                print(f"  {icon} {module.capitalize():12s}: {data['percent']:5.1f}% ({data['lines_hit']:,}/{data['lines_total']:,} lines)")
        print("="*70)
    
    def generate_final_report(self, num_valid: int, total: int):
        """Generate final coverage report
        
        Args:
            num_valid: Number of valid queries
            total: Total number of queries
        """
        try:
            # Read latest coverage data
            detailed_file = os.path.join(self.output_folder, "detailed_coverage.csv")
            if not os.path.exists(detailed_file):
                return
            
            with open(detailed_file, 'r') as f:
                lines = f.readlines()
                if len(lines) < 2:
                    return
                last_line = lines[-1].strip().split(',')
            
            # Parse data
            query_count = int(last_line[0])
            lines_hit = int(last_line[1])
            lines_total = int(last_line[2])
            lines_percent = float(last_line[3])
            functions_hit = int(last_line[4])
            functions_total = int(last_line[5])
            functions_percent = float(last_line[6])
            branches_hit = int(last_line[7])
            branches_total = int(last_line[8])
            branches_percent = float(last_line[9])
            
            # Read module coverage
            module_file = os.path.join(self.output_folder, "module_coverage.csv")
            module_data = {}
            if os.path.exists(module_file):
                with open(module_file, 'r') as f:
                    lines = f.readlines()
                    if len(lines) >= 2:
                        last_line = lines[-1].strip().split(',')
                        module_data = {
                            'parser': float(last_line[1]),
                            'optimizer': float(last_line[2]),
                            'executor': float(last_line[3]),
                            'storage': float(last_line[4]),
                            'catalog': float(last_line[5]),
                            'other': float(last_line[6])
                        }
            
            # Generate report
            report_file = os.path.join(self.output_folder, "coverage_report.txt")
            with open(report_file, "w", encoding="utf-8") as f:
                f.write("=" * 60 + "\n")
                f.write("DuckDB Fuzzing Coverage Final Report\n")
                f.write("=" * 60 + "\n\n")
                
                # Overall statistics
                f.write("📊 Overall Statistics:\n")
                f.write(f"  Total queries: {total}\n")
                f.write(f"  Valid queries: {num_valid}\n")
                f.write(f"  Validity rate: {(num_valid/total*100) if total > 0 else 0:.1f}%\n\n")
                
                # Detailed coverage
                f.write("📈 Detailed Coverage:\n")
                f.write(f"  Line coverage: {lines_hit:,}/{lines_total:,} ({lines_percent:.1f}%)\n")
                f.write(f"  Function coverage: {functions_hit:,}/{functions_total:,} ({functions_percent:.1f}%)\n")
                f.write(f"  Branch coverage: {branches_hit:,}/{branches_total:,} ({branches_percent:.1f}%)\n\n")
                
                # Module coverage
                if module_data:
                    f.write("🏗️ Module Coverage:\n")
                    for module, percent in sorted(module_data.items(), key=lambda x: x[1], reverse=True):
                        f.write(f"  {module.capitalize():12s}: {percent:5.1f}%\n")
                
                f.write("\n" + "=" * 60 + "\n")
                f.write("Generated Files:\n")
                f.write("  • detailed_coverage.csv - Detailed coverage time series\n")
                f.write("  • module_coverage.csv - Module coverage time series\n")
                f.write("  • coverage.csv - Simple coverage (backward compatible)\n")
                f.write("  • coverage_report.txt - This report\n")
            
            if self.verbose:
                print(f"\n📋 Final report generated: {report_file}")
                
                # Also print to console
                print("\n" + "="*70)
                print("🎯 Final Coverage Statistics")
                print("="*70)
                print(f"\n📊 Overall Statistics:")
                print(f"  • Total queries: {total}")
                print(f"  • Valid queries: {num_valid}")
                print(f"  • Validity rate: {(num_valid/total*100) if total > 0 else 0:.1f}%")
                
                print(f"\n📈 Detailed Coverage:")
                print(f"  • Line coverage:   {lines_percent:5.1f}% ({lines_hit:,}/{lines_total:,})")
                print(f"  • Function coverage: {functions_percent:5.1f}% ({functions_hit:,}/{functions_total:,})")
                print(f"  • Branch coverage: {branches_percent:5.1f}% ({branches_hit:,}/{branches_total:,})")
                
                if module_data:
                    print(f"\n🏗️ Module Coverage:")
                    for module, percent in sorted(module_data.items(), key=lambda x: x[1], reverse=True):
                        if percent >= 30:
                            icon = "✅"
                        elif percent >= 20:
                            icon = "⚠️"
                        else:
                            icon = "❌"
                        print(f"  {icon} {module.capitalize():12s}: {percent:5.1f}%")
                
                print("="*70)
                
        except Exception as e:
            if self.verbose:
                print(f"⚠️  Failed to generate final report: {e}")
    
    def collect_from_existing_files(self):
        """Collect coverage from existing .fuzz files (batch mode)"""
        files = glob.glob(os.path.join(self.output_folder, "*.fuzz"))
        
        if not files:
            print(f"⚠️  No .fuzz files found in folder {self.output_folder}")
            return
        
        files.sort(key=os.path.getmtime)
        
        print(f"\nFound {len(files)} .fuzz files, starting coverage collection...")
        
        # Clean coverage
        self.clean_coverage()
        
        num_valid = 0
        
        with Progress(
            TextColumn("Collecting Coverage • [progress.percentage]{task.percentage:>3.0f}%"),
            BarColumn(),
            MofNCompleteColumn(),
            TextColumn("•"),
            TimeElapsedColumn(),
        ) as p:
            for index, file in enumerate(p.track(files), 1):
                # Run DuckDB to execute SQL
                try:
                    result = subprocess.run(
                        f"{self.duckdb_path} -c \".read {file}\"",
                        shell=True,
                        capture_output=True,
                        encoding="utf-8",
                        timeout=10,
                        text=True,
                    )
                    
                    if is_valid_sql_execution(result.returncode, result.stdout, result.stderr):
                        num_valid += 1
                except subprocess.TimeoutExpired:
                    pass
                
                # Collect coverage at intervals
                if index % self.interval == 0:
                    self.collect_coverage(index)
        
        # Collect final coverage
        if len(files) % self.interval != 0:
            self.collect_coverage(len(files))
        
        # Generate final report
        self.generate_final_report(num_valid, len(files))


def main():
    parser = argparse.ArgumentParser(description="Collect DuckDB fuzzing coverage")
    parser.add_argument("--folder", type=str, required=True, help="Folder containing .fuzz files")
    parser.add_argument("--interval", type=str, required=True, help="Coverage collection interval")
    args = parser.parse_args()

    coverage_loop(args)


if __name__ == "__main__":
    main()
