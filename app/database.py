
class _RowAccess(dict):
    def __getitem__(self, key):
        if isinstance(key, int):
            vals = list(self.values())
            return vals[key] if 0 <= key < len(vals) else None
        return super().__getitem__(key)

def _wrap_row(row):
    if row is None:
        return None
    if isinstance(row, dict):
        return _RowAccess(row)
    return row

def _wrap_rows(rows):
    return [_wrap_row(r) for r in rows]

import os
import re
import sqlite3
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = (os.getenv("DATABASE_URL") or "").strip()
DB_PATH = os.getenv("DB_PATH", "sabka_rozgar_local.db")

try:
    import psycopg2
    import psycopg2.extras
except ImportError:
    psycopg2 = None


class PgCursorWrapper:
    def __init__(self, cur):
        self._cur = cur

    @staticmethod
    def _adapt_sql(sql: str) -> str:
        s = sql.replace("?", "%s")
        s = s.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
        s = re.sub(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT INTO", s, flags=re.IGNORECASE)
        s = re.sub(r"\bDATETIME\b", "TIMESTAMP", s, flags=re.IGNORECASE)
        # PG_ID_SERIAL_FIX
        s = re.sub(r"\bid\s+(?:BIG)?INT(?:EGER)?\s+PRIMARY\s+KEY\b", "id SERIAL PRIMARY KEY", s, flags=re.IGNORECASE)
        # PG_IS_VERIFIED_PAREN_FIX
        if "is_verified" in s.lower() or "railway recruitment board" in s.lower():
            s = re.sub(r",\s*1\s*\)", ", TRUE)", s)
            s = re.sub(r",\s*0\s*\)", ", FALSE)", s)
            s = re.sub(r",\s*1(\s*,)", r", TRUE\1", s)
            s = re.sub(r",\s*0(\s*,)", r", FALSE\1", s)
        # PG_IS_VERIFIED_EXACT
        if "is_verified" in s.lower():
            s = re.sub(r"\bis_verified\s*=\s*1\b", "is_verified = TRUE", s, flags=re.IGNORECASE)
            s = re.sub(r"\bis_verified\s*=\s*0\b", "is_verified = FALSE", s, flags=re.IGNORECASE)
        # PG_BOOL_LITERAL_FIX
        if "is_verified" in s.lower():
            s = re.sub(r"(\bis_verified\s*=\s*)1\b", r"\1TRUE", s, flags=re.IGNORECASE)
            s = re.sub(r"(\bis_verified\s*=\s*)0\b", r"\1FALSE", s, flags=re.IGNORECASE)
            s = re.sub(r",\s*1(\s*,\s*['\"])", r", TRUE\1", s)
            s = re.sub(r",\s*0(\s*,\s*['\"])", r", FALSE\1", s)
        return s

    def execute(self, sql: str, params=()):
        adapted = self._adapt_sql(sql)
        if re.match(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b", sql, flags=re.IGNORECASE) and "ON CONFLICT" not in adapted.upper():
            adapted = adapted.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
        clean_params = params
        if params and ("is_verified" in adapted.lower() or "boolean" in adapted.lower()):
            clean_params = tuple(
                bool(v) if isinstance(v, int) and v in (0, 1) else v
                for v in params
            )
        if "create table" in adapted.lower():
            m = re.search(r"create\s+table\s+(?:if\s+not\s+exists\s+)?([a-zA-Z0-9_]+)", adapted, flags=re.IGNORECASE)
            if m:
                tbl_name = m.group(1)
                self._cur.execute(adapted, clean_params or ())
                try:
                    self._cur.execute(f"CREATE SEQUENCE IF NOT EXISTS {tbl_name}_id_seq; ALTER TABLE {tbl_name} ALTER COLUMN id SET DEFAULT nextval('{tbl_name}_id_seq'); ALTER SEQUENCE {tbl_name}_id_seq OWNED BY {tbl_name}.id;")
                except Exception:
                    self._conn.rollback()
                return
                self._cur.execute(adapted, clean_params or ())
                try:
                    self._cur.execute(f"CREATE SEQUENCE IF NOT EXISTS {tbl_name}_id_seq; ALTER TABLE {tbl_name} ALTER COLUMN id SET DEFAULT nextval('{tbl_name}_id_seq'); ALTER SEQUENCE {tbl_name}_id_seq OWNED BY {tbl_name}.id;")
                except Exception:
                    self._conn.rollback()
                return
                self._cur.execute(adapted, clean_params or ())
                try:
                    self._cur.execute(f"CREATE SEQUENCE IF NOT EXISTS {tbl_name}_id_seq; ALTER TABLE {tbl_name} ALTER COLUMN id SET DEFAULT nextval('{tbl_name}_id_seq'); ALTER SEQUENCE {tbl_name}_id_seq OWNED BY {tbl_name}.id;")
                except Exception:
                    self._conn.rollback()
                return
                self._cur.execute(adapted, clean_params or ())
                try:
                    self._cur.execute(f"CREATE SEQUENCE IF NOT EXISTS {tbl_name}_id_seq; ALTER TABLE {tbl_name} ALTER COLUMN id SET DEFAULT nextval('{tbl_name}_id_seq'); ALTER SEQUENCE {tbl_name}_id_seq OWNED BY {tbl_name}.id;")
                except Exception:
                    self._conn.rollback()
                return
            self._cur.execute(adapted, clean_params or ())
            try:
            self._cur.execute(f"CREATE SEQUENCE IF NOT EXISTS {tbl_name}_id_seq; ALTER TABLE {tbl_name} ALTER COLUMN id SET DEFAULT nextval('{tbl_name}_id_seq'); ALTER SEQUENCE {tbl_name}_id_seq OWNED BY {tbl_name}.id;")
            except Exception:
            self._conn.rollback()
            return
        self._cur.execute(adapted, clean_params or ())
            for tbl in ("govt_jobs", "private_jobs"):
                if tbl in adapted.lower():
                    try:
                        self._cur.execute(f"CREATE SEQUENCE IF NOT EXISTS {tbl}_id_seq; ALTER TABLE {tbl} ALTER COLUMN id SET DEFAULT nextval('{tbl}_id_seq'); ALTER SEQUENCE {tbl}_id_seq OWNED BY {tbl}.id;")
                    except Exception:
                        self._conn.rollback()
            return
        self._cur.execute(adapted, clean_params or ())
        return self

    def fetchone(self):
        return _wrap_row(self._cur.fetchone())

    def fetchall(self):
        return _wrap_rows(self._cur.fetchall())

    @property
    def lastrowid(self):
        return getattr(self._cur, "lastrowid", None)


class PgConnWrapper:
    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql: str, params=()):
        cur = self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        wrapper = PgCursorWrapper(cur)
        return wrapper.execute(sql, params)

    def cursor(self):
        return PgCursorWrapper(self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor))

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def executemany(self, sql: str, seq_of_params):
        for params in seq_of_params:
            self.execute(sql, params)

    def executescript(self, script: str):
        parts = [p.strip() for p in script.split(";") if p.strip()]
        for stmt in parts:
            try:
                self.execute(stmt)
                self._conn.commit()
            except Exception:
                self._conn.rollback()

    def close(self):
        self._conn.close()


def is_postgres() -> bool:
    return DATABASE_URL.startswith(("postgres://", "postgresql://"))


def get_db_connection(db_path: str = DB_PATH):
    if is_postgres():
        if psycopg2 is None:
            raise RuntimeError("psycopg2-binary is not installed")
        conn = psycopg2.connect(DATABASE_URL)
        return PgConnWrapper(conn)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn
