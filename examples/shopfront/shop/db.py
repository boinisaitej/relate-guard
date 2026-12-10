"""Thin persistence layer shared by every domain module."""
_TABLES = {}


def get_conn():
    return _TABLES


def query(table, **where):
    rows = get_conn().setdefault(table, [])
    return [r for r in rows if all(r.get(k) == v for k, v in where.items())]


def execute(table, row):
    get_conn().setdefault(table, []).append(row)
    return row
