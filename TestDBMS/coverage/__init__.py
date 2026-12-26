"""Coverage analysis module."""


def get_duckdb_coverage(*args, **kwargs):
    from TestDBMS.coverage.duckdb_coverage_collector import get_all_coverage

    return get_all_coverage(*args, **kwargs)


def get_postgresql_coverage(*args, **kwargs):
    from TestDBMS.coverage.postgresql_coverage_collector import get_all_coverage

    return get_all_coverage(*args, **kwargs)


def get_sqlite_coverage(*args, **kwargs):
    from TestDBMS.coverage.sqlite_coverage_collector import get_all_coverage

    return get_all_coverage(*args, **kwargs)

__all__ = [
    "get_duckdb_coverage",
    "get_postgresql_coverage",
    "get_sqlite_coverage",
]
