"""SQLite coverage collector

Uses lcov/gcov to collect SQLite coverage information
Requires SQLite to be compiled with CFLAGS="--coverage"
"""
import subprocess
import os
from typing import Dict, Any, Optional


def _diag(msg: str) -> None:
    print(f"[sqlite_cov_diag] {msg}")


def _file_state(path: str) -> str:
    if not path:
        return "<none>"
    if not os.path.exists(path):
        return f"{path} [missing]"
    try:
        size = os.path.getsize(path)
    except OSError:
        size = -1
    return f"{path} [size={size}]"


def _snippet(text: str, limit: int = 400) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "...<truncated>"


def _detect_gcc_major_version() -> Optional[int]:
    """Detect the default gcc major version on this machine."""
    import re

    try:
        result = subprocess.run(
            ["gcc", "--version"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        match = re.search(r"(\d+)\.\d+", (result.stdout or "") + (result.stderr or ""))
        if match:
            return int(match.group(1))
    except Exception:
        pass
    return None


def _resolve_gcov_path() -> Optional[str]:
    """Return a gcov binary that matches the compiler used for coverage builds."""
    import shutil

    env_gcov = os.environ.get("GCOV")
    if env_gcov and os.path.isfile(env_gcov):
        return env_gcov

    gcc_major = _detect_gcc_major_version()
    candidates = []
    if gcc_major is not None:
        candidates.append(f"gcov-{gcc_major}")
    candidates.extend(
        f"gcov-{ver}" for ver in range(14, 7, -1) if f"gcov-{ver}" not in candidates
    )

    for candidate in candidates:
        resolved = shutil.which(candidate)
        if resolved:
            return resolved
        for prefix in ("/usr/bin", "/usr/local/bin"):
            path = os.path.join(prefix, candidate)
            if os.path.isfile(path):
                return path
    return None


def _coverage_subprocess_env() -> dict:
    """Environment for running SQLite coverage-instrumented binaries."""
    env = os.environ.copy()
    gcov = _resolve_gcov_path()
    if gcov:
        env["GCOV"] = gcov
    gcc_major = _detect_gcc_major_version()
    if gcc_major is not None:
        lib_dir = f"/usr/lib/gcc/x86_64-linux-gnu/{gcc_major}"
        if os.path.isdir(lib_dir):
            env["LD_LIBRARY_PATH"] = (
                f"{lib_dir}:{env['LD_LIBRARY_PATH']}"
                if env.get("LD_LIBRARY_PATH")
                else lib_dir
            )
    return env


def get_detailed_coverage(build_dir: str = None, src_only: bool = True, verbose: bool = False) -> Dict[str, Any]:
    """Get detailed SQLite coverage information
    
    Args:
        build_dir: SQLite build directory path
        src_only: Whether to only count src directory (default True)
        verbose: Whether to print detailed information (default False)
        
    Returns:
        Dictionary containing detailed coverage information
    """
    import time
    start_time = time.time()
    
    if build_dir is None:
        # Try to get from environment variable
        build_dir = os.environ.get('SQLITE_BUILD_DIR', '/opt/coverage/sqlite/build')
    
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
            # SQLite is usually single file or few files, count entire directory
            cmd = (
                f"cd {build_dir} && "
                f"lcov --capture --directory . --output-file coverage.info --quiet --rc lcov_branch_coverage=1 && "
                f"lcov --summary coverage.info --rc lcov_branch_coverage=1"
            )
        else:
            cmd = (
                f"cd {build_dir} && "
                f"lcov --capture --directory . --output-file coverage_all.info --quiet --rc lcov_branch_coverage=1 && "
                f"lcov --summary coverage_all.info --rc lcov_branch_coverage=1"
            )
        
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
            print("📊 SQLite detailed coverage information")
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
    """Clean SQLite coverage counters
    
    Args:
        build_dir: SQLite build directory path
    """
    if build_dir is None:
        build_dir = os.environ.get('SQLITE_BUILD_DIR', '/opt/coverage/sqlite/build')
    
    try:
        # Delete all .gcda files
        subprocess.run(
            f"find {build_dir} -name '*.gcda' -delete",
            shell=True,
            encoding="utf-8",
            capture_output=True,
            timeout=30
        )
    except Exception as e:
        print(f"⚠️  Failed to clean coverage: {e}")


def get_module_coverage(build_dir: str = None) -> Dict[str, Any]:
    """Get coverage information for different SQLite modules
    
    SQLite is monolithic architecture, module division is not as clear as PostgreSQL
    Here we do simple classification based on function name prefixes
    
    Args:
        build_dir: SQLite build directory path
        
    Returns:
        Dictionary containing module coverage information
    """
    if build_dir is None:
        build_dir = os.environ.get('SQLITE_BUILD_DIR', '/opt/coverage/sqlite/build')
    
    # SQLite uses amalgamation build, all code in one file
    # Therefore only use one "main" module to represent the whole
    modules = {
        'main': {'lines_hit': 0, 'lines_total': 0, 'files': []}
    }
    
    try:
        # Get coverage information for each source file
        result = subprocess.run(
            f"cd {build_dir}; lcov --capture --directory . --output-file coverage.info --quiet",
            shell=True,
            encoding="utf-8",
            text=True,
            capture_output=True,
            timeout=30
        )
        
        # Generate coverage report grouped by directory
        result = subprocess.run(
            f"cd {build_dir}; lcov --list coverage.info",
            shell=True,
            encoding="utf-8",
            text=True,
            capture_output=True,
            timeout=30
        )
        
        # Parse lcov output
        # Actual output format of lcov --list (lcov 1.14):
        # Filename     |Rate     Num|Rate    Num|Rate     Num
        # ===================================================
        # shell.c      |11.9%   8902|19.9%   413|    -      0
        # sqlite3.c    |36.3%  64390|45.1%  3548|    -      0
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
                        
                        # Split "11.9% 8902" -> ["11.9%", "8902"]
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
                        
                        # All files go into main module
                        modules['main']['lines_hit'] += lines_hit
                        modules['main']['lines_total'] += lines_total
                        modules['main']['files'].append({
                            'filename': filename,
                            'lines_hit': lines_hit,
                            'lines_total': lines_total,
                            'percent': percent
                        })
                        
                except (ValueError, IndexError):
                    continue
    
    except Exception:
        pass
    
    # Calculate main module coverage percentage
    if modules['main']['lines_total'] > 0:
        modules['main']['percent'] = (modules['main']['lines_hit'] / modules['main']['lines_total']) * 100
    else:
        modules['main']['percent'] = 0.0
    
    return modules


def get_all_coverage(
    build_dir: str = None,
    lcov_path: str = None,
    gcov_path: str = None,
    collect_script: str = None,
) -> Dict[str, Any]:
    """Get all coverage information at once (overall + modules).

    Uses shared lcov_utils (same strategy chain as DuckDB/PostgreSQL collectors).
    """
    if build_dir is None:
        build_dir = os.environ.get("SQLITE_BUILD_DIR", "/opt/coverage/sqlite/build")

    info_file = os.path.join(build_dir, "coverage.info")
    filtered_info_file = os.path.join(build_dir, "coverage_filtered.info")
    all_info_file = os.path.join(build_dir, "coverage_all.info")

    try:
        from TestDBMS.coverage.lcov_utils import (
            capture_and_summarize_shell,
            capture_coverage_info,
            list_coverage_info,
            parse_lcov_summary,
            summarize_coverage_info,
        )
        _diag(
            f"get_all_coverage start build_dir={build_dir} "
            f"lcov_path={lcov_path} gcov_path={gcov_path} collect_script={collect_script}"
        )
        _diag(
            f"initial files: info={_file_state(info_file)} "
            f"filtered={_file_state(filtered_info_file)} all={_file_state(all_info_file)}"
        )

        def _run_detailed_collect_script(script_path: str) -> Dict[str, Any]:
            """Run the build helper in detailed mode and parse its summary output."""
            if not script_path or not os.path.isfile(script_path):
                _diag(f"detailed_collect_script skipped: script missing path={script_path}")
                return dict(overall_coverage)
            for stale in (info_file, filtered_info_file, all_info_file):
                try:
                    if os.path.exists(stale):
                        os.remove(stale)
                        _diag(f"detailed_collect_script removed stale file {stale}")
                except OSError:
                    pass
            _diag(f"detailed_collect_script running: bash {script_path} detailed (cwd={build_dir})")
            script_result = subprocess.run(
                f"bash {script_path} detailed",
                shell=True,
                cwd=build_dir,
                encoding="utf-8",
                text=True,
                capture_output=True,
                timeout=600,
            )
            combined = (script_result.stdout or "") + "\n" + (script_result.stderr or "")
            _diag(
                f"detailed_collect_script returncode={script_result.returncode} "
                f"info={_file_state(info_file)} filtered={_file_state(filtered_info_file)} "
                f"stdout_stderr={_snippet(combined)}"
            )
            parsed = parse_lcov_summary(combined)
            _diag(
                "detailed_collect_script parsed summary: "
                f"lines_total={parsed.get('lines_total', 0)} "
                f"branches_total={parsed.get('branches_total', 0)}"
            )
            if (
                script_result.returncode == 0
                and os.path.isfile(info_file)
                and os.path.getsize(info_file) > 0
            ):
                try:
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
                            "detailed_collect_script summarized info_file successfully: "
                            f"lines_total={summarized.get('lines_total', 0)} "
                            f"branches_total={summarized.get('branches_total', 0)}"
                        )
                        return summarized
                except Exception:
                    _diag("detailed_collect_script summarize_info failed")
                    pass
            if int(parsed.get("lines_total", 0)) > 0 or int(parsed.get("branches_total", 0)) > 0:
                return parsed
            return parsed

        def _summarize_existing_info() -> Optional[Dict[str, Any]]:
            """Summarize a tracefile if capture produced one, even with non-zero exit."""
            if not os.path.isfile(info_file) or os.path.getsize(info_file) <= 0:
                _diag(f"summarize_existing_info skipped: {_file_state(info_file)}")
                return None
            try:
                _diag(f"summarize_existing_info reading {_file_state(info_file)}")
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
                        "summarize_existing_info success: "
                        f"lines_total={summarized.get('lines_total', 0)} "
                        f"branches_total={summarized.get('branches_total', 0)}"
                    )
                    return summarized
            except Exception:
                _diag("summarize_existing_info failed")
                return None
            return None

        overall_coverage = dict(
            lines_hit=0, lines_total=0, lines_percent=0.0,
            functions_hit=0, functions_total=0, functions_percent=0.0,
            branches_hit=0, branches_total=0, branches_percent=0.0,
        )

        for stale in (info_file, filtered_info_file, all_info_file):
            try:
                if os.path.exists(stale):
                    os.remove(stale)
                    _diag(f"removed stale tracefile before capture: {stale}")
            except OSError:
                pass

        for capture_dir in (".", "./src"):
            try:
                _diag(f"capture_and_summarize_shell try capture_dir={capture_dir}")
                overall_coverage, _ = capture_and_summarize_shell(
                    build_dir,
                    "coverage.info",
                    lcov_bin=lcov_path,
                    gcov_bin=gcov_path,
                    capture_directory=capture_dir,
                    no_external=False,
                )
                _diag(
                    f"capture_and_summarize_shell success capture_dir={capture_dir} "
                    f"lines_total={overall_coverage.get('lines_total', 0)} "
                    f"branches_total={overall_coverage.get('branches_total', 0)} "
                    f"info={_file_state(info_file)}"
                )
                if int(overall_coverage.get("lines_total", 0)) > 0:
                    break
            except Exception as exc:
                _diag(
                    f"capture_and_summarize_shell failed capture_dir={capture_dir}: {exc} "
                    f"info={_file_state(info_file)} filtered={_file_state(filtered_info_file)}"
                )
                summarized = _summarize_existing_info()
                if summarized is not None:
                    overall_coverage = summarized
                    break
                continue

        if int(overall_coverage.get("lines_total", 0)) == 0:
            _diag("falling back to capture_coverage_info")
            capture_result = capture_coverage_info(
                build_dir,
                info_file,
                lcov_bin=lcov_path,
                gcov_bin=gcov_path,
                capture_directory=".",
                no_external=False,
            )
            _diag(
                f"capture_coverage_info returncode={capture_result.returncode} "
                f"stdout_stderr={_snippet((capture_result.stdout or '') + chr(10) + (capture_result.stderr or ''))} "
                f"info={_file_state(info_file)}"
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

        script = collect_script or os.path.join(build_dir, "collect_coverage.sh")
        if int(overall_coverage.get("lines_total", 0)) == 0 and os.path.isfile(script):
            _diag(f"falling back to collect_script path={script}")
            parsed = _run_detailed_collect_script(script)
            if int(parsed.get("lines_total", 0)) > 0:
                overall_coverage = parsed
            elif os.path.isfile(info_file) and os.path.getsize(info_file) > 0:
                overall_coverage, _ = summarize_coverage_info(
                    info_file,
                    lcov_bin=lcov_path,
                    gcov_bin=gcov_path,
                    cwd=build_dir,
                )

        # If line/function coverage was collected but branch coverage is still missing,
        # retry using the detailed helper. The default summary mode does not provide
        # branch totals for SQLite.
        if int(overall_coverage.get("branches_total", 0)) == 0 and os.path.isfile(script):
            _diag("branch totals still missing; retrying detailed collect script")
            detailed_coverage = _run_detailed_collect_script(script)
            if int(detailed_coverage.get("branches_total", 0)) > 0:
                overall_coverage = detailed_coverage

        if int(overall_coverage.get("lines_total", 0)) == 0:
            _diag(
                f"final failure before raise: info={_file_state(info_file)} "
                f"filtered={_file_state(filtered_info_file)} all={_file_state(all_info_file)}"
            )
            raise RuntimeError(
                f"lcov parsed 0 lines for SQLite (build_dir={build_dir}, "
                f"lcov={lcov_path or 'auto'})"
            )

        if not os.path.isfile(info_file) or os.path.getsize(info_file) == 0:
            _diag("info_file missing before list_coverage_info; recapturing")
            capture_coverage_info(
                build_dir,
                info_file,
                lcov_bin=lcov_path,
                gcov_bin=gcov_path,
                capture_directory=".",
                no_external=False,
            )

        _diag(f"calling list_coverage_info on {_file_state(info_file)}")
        list_result = list_coverage_info(
            info_file,
            lcov_bin=lcov_path,
            cwd=build_dir,
        )
        _diag(
            f"list_coverage_info returncode={list_result.returncode} "
            f"stdout_stderr={_snippet((list_result.stdout or '') + chr(10) + (list_result.stderr or ''))}"
        )
        if list_result.returncode != 0:
            raise RuntimeError(f"lcov list failed: {(list_result.stderr or '')[:500]}")
        
        # SQLite uses amalgamation build, all code in one file
        # Therefore only use one "main" module to represent the whole
        modules = {
            'main': {'lines_hit': 0, 'lines_total': 0, 'files': []}
        }
        
        # Parse lcov --list output, put all files into main module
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
                        
                        # Split "11.9% 8902" -> ["11.9%", "8902"]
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
                        
                        # All files go into main module
                        modules['main']['lines_hit'] += lines_hit
                        modules['main']['lines_total'] += lines_total
                        modules['main']['files'].append({
                            'filename': filename,
                            'lines_hit': lines_hit,
                            'lines_total': lines_total,
                            'percent': percent
                        })
                        
                except (ValueError, IndexError):
                    continue
        
        # Calculate main module coverage percentage
        if modules['main']['lines_total'] > 0:
            modules['main']['percent'] = (modules['main']['lines_hit'] / modules['main']['lines_total']) * 100
        else:
            modules['main']['percent'] = 0.0
        
        return {
            'overall': overall_coverage,
            'modules': modules
        }
        
    except Exception as e:
        import traceback
        print(f"❌ SQLite get_all_coverage failed: {e}")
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
