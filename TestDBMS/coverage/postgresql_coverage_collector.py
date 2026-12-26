"""PostgreSQL coverage collector

Uses lcov to collect PostgreSQL coverage information
Requires PostgreSQL to be compiled with --enable-coverage
"""
import subprocess
import os
from typing import Dict, Any, Optional


def _diag_enabled() -> bool:
    return os.environ.get("GE_PG_COVERAGE_DIAG", "1").strip().lower() not in {
        "0",
        "false",
        "off",
        "no",
    }


def _diag_path(build_dir: str) -> str:
    return os.path.join(build_dir, "postgresql_coverage_diagnostics.log")


def _diag(build_dir: str, message: str) -> None:
    if not _diag_enabled():
        return
    try:
        with open(_diag_path(build_dir), "a", encoding="utf-8") as f:
            f.write(message.rstrip() + "\n")
    except OSError:
        pass


def _snippet(text: str, limit: int = 400) -> str:
    compact = " ".join((text or "").split())
    return compact[:limit] + ("..." if len(compact) > limit else "")


def _file_state(path: str) -> str:
    try:
        if not os.path.exists(path):
            return f"{path} [missing]"
        return f"{path} [size={os.path.getsize(path)}]"
    except OSError as exc:
        return f"{path} [stat_error={exc}]"


def get_detailed_coverage(build_dir: str = None, src_only: bool = True, verbose: bool = False) -> Dict[str, Any]:
    """Get detailed PostgreSQL coverage information
    
    Args:
        build_dir: PostgreSQL build directory path
        src_only: Whether to only count src directory (default True)
        verbose: Whether to print detailed information (default False)
        
    Returns:
        Dictionary containing detailed coverage information
    """
    import time
    start_time = time.time()
    
    if build_dir is None:
        # Try to get from environment variable
        build_dir = os.environ.get('PG_BUILD_DIR', '/opt/coverage/postgresql/build')
    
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
    
    try:
        # Generate coverage report
        if src_only:
            # Only count src/ directory
            cmd = (
                f"cd {build_dir} && "
                f"lcov --capture --directory ./src --output-file coverage_src.info --quiet --rc lcov_branch_coverage=1 && "
                f"lcov --summary coverage_src.info --rc lcov_branch_coverage=1"
            # cmd = (
            #    f"cd {build_dir} && "
            #    f"lcov --capture --directory ./src --output-file coverage_src.info --quiet --rc lcov_branch_coverage=1 && "
            #    f"lcov --summary coverage_src.info --rc lcov_branch_coverage=1"
            )
        else:
            # Count entire build directory
            cmd = (
                f"cd {build_dir} && "
                f"lcov --capture --directory . --output-file coverage_all.info --quiet --rc lcov_branch_coverage=1 && "
                f"lcov --summary coverage_all.info --rc lcov_branch_coverage=1"
            )
             # cmd = (
             #   f"cd {build_dir} && "
             #   f"lcov --capture --directory . --output-file coverage_all.info --quiet --rc lcov_branch_coverage=1 && "
            #    f"lcov --summary coverage_all.info --rc lcov_branch_coverage=1"
           # )
        
        result = subprocess.run(
            cmd,
            shell=True,
            encoding="utf-8",
            text=True,
            capture_output=True,
            timeout=60
        )
        
        # Parse lcov output to get overall coverage
        for line in result.stdout.splitlines():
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
                print("📊 PostgreSQL detailed coverage information (src/ directory only)")
            else:
                print("📊 PostgreSQL detailed coverage information (entire build directory)")
            print("="*70)
            print(f"Line coverage:   {coverage_data['lines_hit']:,}/{coverage_data['lines_total']:,} ({coverage_data['lines_percent']:.1f}%)")
            print(f"Function coverage: {coverage_data['functions_hit']:,}/{coverage_data['functions_total']:,} ({coverage_data['functions_percent']:.1f}%)")
            print(f"Branch coverage: {coverage_data['branches_hit']:,}/{coverage_data['branches_total']:,} ({coverage_data['branches_percent']:.1f}%)")
            print("="*70)
    
    except subprocess.TimeoutExpired:
        if verbose:
            print("⚠️  lcov timeout")
    except Exception as e:
        if verbose:
            print(f"⚠️  Failed to collect coverage: {e}")
    
    return coverage_data


def clean_coverage(build_dir: str = None):
    """Clean PostgreSQL coverage counters
    
    Args:
        build_dir: PostgreSQL build directory path
    """
    if build_dir is None:
        build_dir = os.environ.get('PG_BUILD_DIR', '/opt/coverage/postgresql/build')
    
    try:
        # Delete all .gcda files
        for root, _dirs, files in os.walk(build_dir):
            for filename in files:
                if filename.endswith(".gcda"):
                    try:
                        os.remove(os.path.join(root, filename))
                    except OSError:
                        pass
    except Exception as e:
        print(f"⚠️  Failed to clean coverage: {e}")


def get_module_coverage(build_dir: str = None) -> Dict[str, Any]:
    """Get coverage information for different PostgreSQL modules
    
    Args:
        build_dir: PostgreSQL build directory path
        
    Returns:
        Dictionary containing module coverage information
    """
    if build_dir is None:
        build_dir = os.environ.get('PG_BUILD_DIR', '/opt/coverage/postgresql/build')
    
    modules = {
        'parser': {'lines_hit': 0, 'lines_total': 0, 'files': []},
        'optimizer': {'lines_hit': 0, 'lines_total': 0, 'files': []},
        'executor': {'lines_hit': 0, 'lines_total': 0, 'files': []},
        'storage': {'lines_hit': 0, 'lines_total': 0, 'files': []},
        'catalog': {'lines_hit': 0, 'lines_total': 0, 'files': []},
        'other': {'lines_hit': 0, 'lines_total': 0, 'files': []}
    }
    
    # PostgreSQL module path mapping
    module_patterns = {
        'parser': ['src/backend/parser/', '/parser/'],
        'optimizer': ['src/backend/optimizer/', '/optimizer/'],
        'executor': ['src/backend/executor/', '/executor/'],
        'storage': ['src/backend/storage/', 'src/backend/access/', '/storage/', '/access/'],
        'catalog': ['src/backend/catalog/', '/catalog/']
    }
    
    try:
        # Get coverage information for each source file
        result = subprocess.run(
            f"cd {build_dir}; lcov --capture --directory . --output-file coverage.info --quiet --rc lcov_branch_coverage=1",
            #f"cd {build_dir}; lcov --capture --directory . --output-file coverage.info --quiet",
            shell=True,
            encoding="utf-8",
            text=True,
            capture_output=True,
            timeout=30
        )
        
        # Generate coverage report grouped by directory
        result = subprocess.run(
           f"cd {build_dir}; lcov --list coverage.info --rc lcov_branch_coverage=1", 
           #f"cd {build_dir}; lcov --list coverage.info",
            shell=True,
            encoding="utf-8",
            text=True,
            capture_output=True,
            timeout=30
        )
        
        # Parse lcov output
        # Actual output format of lcov --list (lcov 1.14):
        # Filename                                       |Rate    Num|Rate  Num|Rate   Num
        # ================================================================================
        # backend/access/brin/brin.c                     |34.5%   591|40.7%  27|    -    0
        # 
        # That is: filename | "Rate% Num" | "Rate% Num" | "Rate% Num"
        for line in result.stdout.splitlines():
            line = line.strip()
            # Skip headers, separators, warnings, etc.
            if not line or line.startswith('Reading') or line.startswith('lcov:') or line.startswith('Writing'):
                continue
            if line.startswith('Filename') or line.startswith('=') or line.startswith('['):
                continue
            if 'Lines' in line and 'Functions' in line and 'Branches' in line:
                continue
            
            # Parse data lines
            if '|' in line:
                try:
                    parts = [p.strip() for p in line.split('|')]
                    if len(parts) >= 2:
                        filename = parts[0]
                        
                        # Skip empty filename or Total lines
                        if not filename or 'Total:' in filename:
                            continue
                        
                        # Parse Lines part: "Rate% Num"
                        lines_part = parts[1].strip()
                        if not lines_part or lines_part == '-' or '%' not in lines_part:
                            continue
                        
                        # Split "34.5% 591" -> ["34.5%", "591"]
                        lines_tokens = lines_part.split()
                        if len(lines_tokens) >= 2:
                            percent_str = lines_tokens[0].replace('%', '').strip()
                            lines_total_str = lines_tokens[1].strip()
                            
                            try:
                                percent = float(percent_str)
                                lines_total = int(lines_total_str)
                                lines_hit = int(lines_total * percent / 100.0)
                            except ValueError:
                                continue
                        else:
                            continue
                        
                        # Determine module
                        module = 'other'
                        for mod_name, patterns in module_patterns.items():
                            if any(pattern in filename for pattern in patterns):
                                module = mod_name
                                break
                        
                        modules[module]['lines_hit'] += lines_hit
                        modules[module]['lines_total'] += lines_total
                        modules[module]['files'].append({
                            'filename': filename,
                            'lines_hit': lines_hit,
                            'lines_total': lines_total,
                            'percent': percent
                        })
                        
                except (ValueError, IndexError):
                    continue
    
    except Exception:
        pass
    
    # Calculate module coverage percentage
    for module in modules:
        if modules[module]['lines_total'] > 0:
            modules[module]['percent'] = (modules[module]['lines_hit'] / modules[module]['lines_total']) * 100
        else:
            modules[module]['percent'] = 0.0
    
    return modules


def get_all_coverage(
    build_dir: str = None,
    lcov_path: str = None,
    gcov_path: str = None,
    collect_script: str = None,
) -> Dict[str, Any]:
    """Get all coverage information at once (overall + modules).

    Uses shared lcov_utils (same strategy chain as DuckDB collector).
    """
    if build_dir is None:
        build_dir = os.environ.get("PG_BUILD_DIR", "/opt/coverage/postgresql/build")

    info_file = os.path.join(build_dir, "coverage.info")
    filtered_info_file = os.path.join(build_dir, "coverage_filtered.info")
    all_info_file = os.path.join(build_dir, "coverage_all.info")
    source_root = os.path.dirname(build_dir.rstrip(os.sep)) or build_dir

    try:
        from TestDBMS.coverage.lcov_utils import (
            capture_and_summarize_shell,
            capture_coverage_info,
            list_coverage_info,
            parse_lcov_summary,
            summarize_coverage_info,
        )

        def _summarize_existing_info() -> Optional[Dict[str, Any]]:
            if not os.path.isfile(info_file) or os.path.getsize(info_file) <= 0:
                _diag(build_dir, f"summarize_existing_info skipped: {_file_state(info_file)}")
                return None
            try:
                _diag(build_dir, f"summarize_existing_info reading {_file_state(info_file)}")
                summarized, _ = summarize_coverage_info(
                    info_file,
                    lcov_bin=lcov_path,
                    gcov_bin=gcov_path,
                    cwd=build_dir,
                )
                if int(summarized.get("lines_total", 0)) > 0 or int(
                    summarized.get("branches_total", 0)
                ) > 0:
                    _diag(
                        build_dir,
                        "summarize_existing_info success: "
                        f"lines_total={summarized.get('lines_total', 0)} "
                        f"branches_total={summarized.get('branches_total', 0)}",
                    )
                    return summarized
            except Exception as exc:
                _diag(build_dir, f"summarize_existing_info failed: {exc}")
                return None
            return None

        def _run_collect_script(script: str) -> Dict[str, Any]:
            script_result = subprocess.run(
                ["bash", script],
                cwd=build_dir,
                encoding="utf-8",
                text=True,
                capture_output=True,
                timeout=600,
            )
            combined = (script_result.stdout or "") + "\n" + (script_result.stderr or "")
            _diag(
                build_dir,
                f"collect_script returncode={script_result.returncode} "
                f"output={_snippet(combined)} info={_file_state(info_file)}",
            )
            parsed = parse_lcov_summary(combined)
            if int(parsed.get("lines_total", 0)) > 0 or int(parsed.get("branches_total", 0)) > 0:
                return parsed
            summarized = _summarize_existing_info()
            if summarized is not None:
                return summarized
            return parsed

        overall_coverage = dict(
            lines_hit=0, lines_total=0, lines_percent=0.0,
            functions_hit=0, functions_total=0, functions_percent=0.0,
            branches_hit=0, branches_total=0, branches_percent=0.0,
        )

        for stale in (info_file, filtered_info_file, all_info_file, _diag_path(build_dir)):
            try:
                if os.path.exists(stale):
                    os.remove(stale)
            except OSError:
                pass
        _diag(
            build_dir,
            f"coverage_start build_dir={build_dir} lcov={lcov_path or 'auto'} gcov={gcov_path or 'auto'}",
        )
        _diag(build_dir, f"coverage_source_root={source_root}")

        # Strategy 1: shell capture (build root and src tree)
        for capture_dir in (".", "./src"):
            try:
                _diag(build_dir, f"capture_and_summarize_shell try capture_dir={capture_dir}")
                overall_coverage, _ = capture_and_summarize_shell(
                    build_dir,
                    "coverage.info",
                    lcov_bin=lcov_path,
                    gcov_bin=gcov_path,
                    capture_directory=capture_dir,
                    base_directory=source_root,
                    no_external=False,
                )
                _diag(
                    build_dir,
                    f"capture_and_summarize_shell success capture_dir={capture_dir} "
                    f"lines_total={overall_coverage.get('lines_total', 0)} "
                    f"branches_total={overall_coverage.get('branches_total', 0)} "
                    f"info={_file_state(info_file)}",
                )
                if int(overall_coverage.get("lines_total", 0)) > 0:
                    break
            except Exception as exc:
                _diag(
                    build_dir,
                    f"capture_and_summarize_shell failed capture_dir={capture_dir}: {exc} "
                    f"info={_file_state(info_file)}",
                )
                summarized = _summarize_existing_info()
                if summarized is not None:
                    overall_coverage = summarized
                    break
                continue

        # Strategy 2: programmatic capture
        if int(overall_coverage.get("lines_total", 0)) == 0:
            _diag(build_dir, "falling back to capture_coverage_info")
            capture_result = capture_coverage_info(
                build_dir,
                info_file,
                lcov_bin=lcov_path,
                gcov_bin=gcov_path,
                capture_directory=".",
                base_directory=source_root,
                no_external=False,
            )
            _diag(
                build_dir,
                f"capture_coverage_info returncode={capture_result.returncode} "
                f"stdout_stderr={_snippet((capture_result.stdout or '') + chr(10) + (capture_result.stderr or ''))} "
                f"info={_file_state(info_file)}",
            )
            summarized = _summarize_existing_info()
            if summarized is not None:
                overall_coverage = summarized
            elif capture_result.returncode == 0 and os.path.isfile(info_file) and os.path.getsize(info_file) > 0:
                overall_coverage, _ = summarize_coverage_info(
                    info_file,
                    lcov_bin=lcov_path,
                    gcov_bin=gcov_path,
                    cwd=build_dir,
                )

        # Strategy 3: project collect script (if configured)
        script = collect_script or os.path.join(build_dir, "collect_coverage.sh")
        if int(overall_coverage.get("lines_total", 0)) == 0 and os.path.isfile(script):
            _diag(build_dir, f"falling back to collect_script path={script}")
            parsed = _run_collect_script(script)
            if int(parsed.get("lines_total", 0)) > 0:
                overall_coverage = parsed
            elif os.path.isfile(info_file) and os.path.getsize(info_file) > 0:
                overall_coverage, _ = summarize_coverage_info(
                    info_file,
                    lcov_bin=lcov_path,
                    cwd=build_dir,
                )

        if int(overall_coverage.get("lines_total", 0)) == 0:
            _diag(
                build_dir,
                f"final failure before raise: info={_file_state(info_file)} "
                f"filtered={_file_state(filtered_info_file)} all={_file_state(all_info_file)}",
            )
            diag_log = _diag_path(build_dir)
            raise RuntimeError(
                f"lcov parsed 0 lines for PostgreSQL (build_dir={build_dir}, "
                f"lcov={lcov_path or 'auto'}, diag_log={diag_log})"
            )

        if not os.path.isfile(info_file) or os.path.getsize(info_file) == 0:
            _diag(build_dir, "info_file missing before list_coverage_info; recapturing")
            capture_coverage_info(
                build_dir,
                info_file,
                lcov_bin=lcov_path,
                gcov_bin=gcov_path,
                capture_directory=".",
                base_directory=source_root,
                no_external=False,
            )

        list_result = list_coverage_info(
            info_file,
            lcov_bin=lcov_path,
            cwd=build_dir,
        )
        _diag(
            build_dir,
            f"list_coverage_info returncode={list_result.returncode} "
            f"stdout_stderr={_snippet((list_result.stdout or '') + chr(10) + (list_result.stderr or ''))}",
        )
        if list_result.returncode != 0:
            raise RuntimeError(f"lcov list failed: {(list_result.stderr or '')[:500]}")
        
        # Initialize module data structure
        modules = {
            'parser': {'lines_hit': 0, 'lines_total': 0, 'files': []},
            'optimizer': {'lines_hit': 0, 'lines_total': 0, 'files': []},
            'executor': {'lines_hit': 0, 'lines_total': 0, 'files': []},
            'storage': {'lines_hit': 0, 'lines_total': 0, 'files': []},
            'catalog': {'lines_hit': 0, 'lines_total': 0, 'files': []},
            'other': {'lines_hit': 0, 'lines_total': 0, 'files': []}
        }
        
        # PostgreSQL module path mapping
        module_patterns = {
            'parser': ['src/backend/parser/', '/parser/'],
            'optimizer': ['src/backend/optimizer/', '/optimizer/'],
            'executor': ['src/backend/executor/', '/executor/'],
            'storage': ['src/backend/storage/', 'src/backend/access/', '/storage/', '/access/'],
            'catalog': ['src/backend/catalog/', '/catalog/']
        }
        
        # Parse lcov --list output
        for line in list_result.stdout.splitlines():
            line = line.strip()
            # Skip headers, separators, warnings, etc.
            if not line or line.startswith('Reading') or line.startswith('lcov:') or line.startswith('Writing'):
                continue
            if line.startswith('Filename') or line.startswith('=') or line.startswith('['):
                continue
            if 'Lines' in line and 'Functions' in line and 'Branches' in line:
                continue
            
            # Parse data lines
            if '|' in line:
                try:
                    parts = [p.strip() for p in line.split('|')]
                    if len(parts) >= 2:
                        filename = parts[0]
                        
                        # Skip empty filename or Total lines
                        if not filename or 'Total:' in filename:
                            continue
                        
                        # Parse Lines part: "Rate% Num"
                        lines_part = parts[1].strip()
                        if not lines_part or lines_part == '-' or '%' not in lines_part:
                            continue
                        
                        # Split "34.5% 591" -> ["34.5%", "591"]
                        lines_tokens = lines_part.split()
                        if len(lines_tokens) >= 2:
                            percent_str = lines_tokens[0].replace('%', '').strip()
                            lines_total_str = lines_tokens[1].strip()
                            
                            try:
                                percent = float(percent_str)
                                lines_total = int(lines_total_str)
                                lines_hit = int(lines_total * percent / 100.0)
                            except ValueError:
                                continue
                        else:
                            continue
                        
                        # Determine module
                        module = 'other'
                        for mod_name, patterns in module_patterns.items():
                            if any(pattern in filename for pattern in patterns):
                                module = mod_name
                                break
                        
                        modules[module]['lines_hit'] += lines_hit
                        modules[module]['lines_total'] += lines_total
                        modules[module]['files'].append({
                            'filename': filename,
                            'lines_hit': lines_hit,
                            'lines_total': lines_total,
                            'percent': percent
                        })
                        
                except (ValueError, IndexError):
                    continue
        
        # Calculate module coverage percentage
        for module in modules:
            if modules[module]['lines_total'] > 0:
                modules[module]['percent'] = (modules[module]['lines_hit'] / modules[module]['lines_total']) * 100
            else:
                modules[module]['percent'] = 0.0
        
        return {
            'overall': overall_coverage,
            'modules': modules
        }
        
    except Exception as e:
        import traceback
        print(f"❌ PostgreSQL get_all_coverage failed: {e}")
        print(traceback.format_exc())
        return {
            'overall': {
                'lines_hit': 0, 'lines_total': 0, 'lines_percent': 0.0,
                'functions_hit': 0, 'functions_total': 0, 'functions_percent': 0.0,
                'branches_hit': 0, 'branches_total': 0, 'branches_percent': 0.0
            },
            'modules': {},
            'error': str(e),
        }
