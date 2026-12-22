"""security_state.expires_at holds unix seconds exactly, on MySQL too.

It was Float, which SQLAlchemy creates as MySQL's FLOAT, and MySQL returns a
FLOAT rounded to six significant digits: 1797953891 came back as 1797950000.
Every pairing code, emailed sign-in code, lockout and rate-limit window was then
either dead on arrival or alive up to 83 minutes too long, and "Connect my
phone" refused every code as expired. The tests run on SQLite, whose REAL is
already a double, so these pin the type and the upgrade instead of the symptom.
"""
from types import SimpleNamespace

from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable

from app import models


def test_a_new_mysql_table_stores_the_expiry_as_double():
    ddl = str(CreateTable(models.SecurityState.__table__).compile(dialect=mysql.dialect()))
    (line,) = [ln for ln in ddl.splitlines() if "expires_at" in ln]
    assert "DOUBLE" in line and "FLOAT" not in line, line


class _Conn:
    """Answers the column-type question with `kind` and records every statement."""

    def __init__(self, kind):
        self.kind, self.sql = kind, []

    def execute(self, stmt, params=None):
        self.sql.append(str(stmt))
        return SimpleNamespace(scalar=lambda: self.kind)


def test_an_old_float_column_is_changed_to_double():
    from app.main import _security_expiry_to_double
    conn = _Conn("float")
    assert _security_expiry_to_double(conn) is True
    assert conn.sql[-1] == "ALTER TABLE security_state MODIFY COLUMN expires_at DOUBLE NOT NULL"


def test_a_double_column_or_a_missing_table_is_left_alone():
    from app.main import _security_expiry_to_double
    for kind in ("double", "DOUBLE", None):
        conn = _Conn(kind)
        assert _security_expiry_to_double(conn) is False
        assert not any("ALTER" in s for s in conn.sql), kind
