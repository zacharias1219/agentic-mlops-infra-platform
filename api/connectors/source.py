"""Where a workspace's data comes from.

To add a source, subclass Source, fill in its four abstract methods, offer it in
api/settings.py and add it to checks/sources.py. Consent and row limits live in the base
class, so a new source cannot skip them. The agents never see which source is in use.

Runs read one fixed table with `sample` and `snapshot`. Looking at any other table goes
through `catalog` and `explore`.
"""

from abc import ABC, abstractmethod
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess

import psycopg
from psycopg import sql

from api.db.connection import db

TABLE = "rehearsal.subscriptions"
FIELDS = "subscriber_id,period,as_of,tenure,plan,sessions_14d,support_30d,late_payment,cancelled_at,churn"
ORDER = "subscriber_id"
SAMPLE_ROWS, SNAPSHOT_ROWS = 5, 9000
# Limits for looking at tables the platform has never seen.
CHECK_ROWS, CHECK_SECONDS, TEXT_LENGTH = 10_000, 15, 200
MAX_COLUMNS = 200
FILE_BYTES, MAX_FILES = 20_000_000, 20


class Source(ABC):
    id: str
    label: str  # Saved in each plan, so renaming a source pauses plans waiting to start.
    description: str
    protection: str  # What stops the platform from changing the data.
    records: str  # What lineage says about the origin.
    tables = (TABLE,)

    @abstractmethod
    def columns(self, table) -> dict[str, str]:
        """Each column this source may read, with its kind: number, date, boolean or text."""

    @abstractmethod
    def read(self, table, limit):
        """The first rows by ORDER as a data frame with the columns in FIELDS, and where
        exactly they came from. Never put a user name or password in the second part."""

    @abstractmethod
    def catalog(self) -> list[dict]:
        """Every table this source may read, from its description alone, without the rows.
        Each has a table name and columns with name, type, kind, key and references. The
        kind can also be "other" here, for contents that are never read. In a very wide
        table, left_out counts the columns that are not listed."""

    @abstractmethod
    def scan(self, entry, limit) -> dict:
        """Up to `limit` rows of a table from the catalog, spread over the table if possible.

        frame: numbers, booleans, text and dates (as seconds since 1970). Columns of the
          kind "other" only say whether there is a value.
        columns: as in the catalog. total: rows in the table, or None when unknown.
        spread: whether the rows come from all over the table.
        spans: first and last date by column in the whole table, or None when unknown."""

    def explore(self, table, *, approved=False):
        """A bounded look at any table in the catalog. The rows are for checks inside the
        platform. Do not store them, show them or put them in a prompt."""
        if approved is not True:
            raise PermissionError("Check table and read consent")
        entry = next((e for e in self.catalog() if e["table"] == table), None)
        if not entry:
            raise PermissionError("Check table and read consent")
        found = self.scan(entry, CHECK_ROWS)
        assert len(found["frame"]) <= CHECK_ROWS
        return found

    def capabilities(self):
        return {
            "Find tables": "Column names, types and keys",
            "Check a table": f"Up to {CHECK_ROWS:,} rows, after you allow it",
            "Sample": f"Up to {SAMPLE_ROWS} rows, after you allow it",
            "Copy for a run": f"Up to {SNAPSHOT_ROWS:,} rows, after approval",
            "Record the origin": self.records,
            "Protect your data": self.protection,
        }

    def discover(self):
        found = [(table, self.columns(table)) for table in self.tables]
        return [
            dict(
                table=table,
                columns=[dict(name=name, kind=kind) for name, kind in columns.items()],
            )
            for table, columns in found
            if columns
        ]

    def sample(self, table, limit=SAMPLE_ROWS, *, approved=False):
        self.check(table, approved)
        if not 0 < limit <= SAMPLE_ROWS:
            raise PermissionError("Sample too large")
        return self.read(table, limit)[0]

    def snapshot(self, table, *, approved=False):
        """The rows for one run, and where they came from."""
        self.check(table, approved)
        frame, origin = self.read(table, SNAPSHOT_ROWS)
        lineage = dict(
            source=self.id,
            label=self.label,
            origin=origin,
            table=table,
            columns=list(frame.columns),
            rows=len(frame),
            read_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        return frame, lineage

    def check(self, table, approved):
        if approved is not True or table not in self.tables:
            raise PermissionError("Check table and read consent")


def kind(data_type):
    if re.match(r"(small|big)?int(eger|\d*)$|numeric|real|double|float", data_type):
        return "number"
    if re.match(r"date|timestamp", data_type):
        return "date"
    return "boolean" if data_type.startswith("bool") else "text"


def column(name, type, kind, key=None, references=None):
    return dict(name=name, type=type, kind=kind, key=key, references=references)


# Privileges decide what is listed. pg_catalog itself shows everyone every table.
READABLE = """
SELECT c.oid, n.nspname, c.relname, c.relkind::text, c.reltuples::float8,
  a.attname, format_type(a.atttypid, a.atttypmod), coalesce(b.typname, t.typname), t.typcategory::text
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
JOIN pg_type t ON t.oid=a.atttypid LEFT JOIN pg_type b ON b.oid=t.typbasetype
WHERE c.relkind IN ('r','p','v','m','f') AND NOT c.relispartition
  AND n.nspname <> 'information_schema' AND n.nspname !~ '^(pg_|_?timescaledb_)'
  AND has_schema_privilege(n.oid, 'USAGE') AND has_column_privilege(c.oid, a.attnum, 'SELECT')
  AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_class'::regclass
                  AND d.objid=c.oid AND d.deptype='e')
ORDER BY n.nspname, c.relname, a.attnum"""
KEYS = """
SELECT k.conrelid, k.contype::text, k.confrelid,
  ARRAY(SELECT a.attname::text FROM unnest(k.conkey) WITH ORDINALITY u(num, i)
        JOIN pg_attribute a ON a.attrelid=k.conrelid AND a.attnum=u.num ORDER BY i),
  ARRAY(SELECT a.attname::text FROM unnest(k.confkey) WITH ORDINALITY u(num, i)
        JOIN pg_attribute a ON a.attrelid=k.confrelid AND a.attnum=u.num ORDER BY i)
FROM pg_constraint k WHERE k.contype IN ('p','u','f') AND k.conrelid = ANY(%s)
ORDER BY k.contype='p', k.oid"""


def postgres_kind(base, category):
    if base in ("int2", "int4", "int8", "numeric", "float4", "float8"):
        return "number"
    if base in ("date", "timestamp", "timestamptz"):
        return "date"
    if category == "B":
        return "boolean"
    return "text" if category in ("S", "E") or base == "uuid" else "other"


class Postgres(Source):
    protection = "Read-only database session"
    records = "Server, database, table and time"

    @abstractmethod
    def connect(self): ...

    def session(self):
        conn = self.connect()
        conn.read_only = True
        if conn.execute("SHOW transaction_read_only").fetchone()[0] != "on":
            conn.close()
            raise PermissionError("Read-only session required")
        return conn

    def columns(self, table):
        with self.session() as conn:
            # PostgreSQL lists only the columns that this role has a grant on.
            result = conn.execute(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position",
                table.split("."),
            )
            return {name: kind(data_type) for name, data_type in result}

    def read(self, table, limit):
        import pandas as pd

        fields = FIELDS.split(",")
        query = sql.SQL("SELECT {} FROM {} ORDER BY {} LIMIT %s").format(
            sql.SQL(",").join(map(sql.Identifier, fields)),
            sql.Identifier(*table.split(".")),
            sql.Identifier(ORDER),
        )
        with self.session() as conn:
            rows = conn.execute(query, (limit,)).fetchall()
            origin = f"{conn.info.host}/{conn.info.dbname}"
        return pd.DataFrame(rows, columns=fields), origin


    def catalog(self):
        tables = {}
        with self.session() as conn:
            conn.execute(f"SET statement_timeout='{CHECK_SECONDS}s'")
            for oid, schema, name, relation, rows, field, type, base, category in conn.execute(READABLE):
                entry = tables.get(oid)
                if not entry:
                    entry = tables[oid] = dict(
                        table=f"{schema}.{name}", parts=(schema, name), relation=relation, rows=rows,
                        columns=[], left_out=0,
                    )
                if len(entry["columns"]) < MAX_COLUMNS:
                    entry["columns"].append(column(field, type, postgres_kind(base, category)))
                else:
                    entry["left_out"] += 1
            fields = {oid: {c["name"]: c for c in e["columns"]} for oid, e in tables.items()}
            for oid, contype, target, names, targets in conn.execute(KEYS, (list(tables),)):
                own = fields[oid]
                if not set(names) <= set(own):
                    continue
                if contype != "f":
                    # The primary key comes last and wins.
                    for name in names:
                        own[name]["key"] = "primary" if contype == "p" else "unique"
                        own[name]["with"] = [n for n in names if n != name]
                # Say nothing about a table or column that this login may not read.
                elif set(targets) <= set(fields.get(target, ())):
                    for name, other in zip(names, targets):
                        own[name]["references"] = f"{tables[target]['table']}.{other}"
        return list(tables.values())

    def scan(self, entry, limit):
        import pandas as pd

        columns, place = entry["columns"], sql.Identifier(*entry["parts"])
        dates = [c["name"] for c in columns if c["kind"] == "date"]
        with self.session() as conn:
            conn.execute(f"SET statement_timeout='{CHECK_SECONDS}s'")
            count = sql.SQL("SELECT count(*){} FROM {}").format(
                sql.SQL("").join(
                    sql.SQL(", extract(epoch FROM {f}({c}) FILTER (WHERE isfinite({c})))::float8").format(
                        f=sql.SQL(f), c=sql.Identifier(name)
                    )
                    for name in dates
                    for f in ("min", "max")
                ),
                place,
            )
            total = spans = None
            try:
                with conn.transaction():
                    total, *ends = conn.execute(count).fetchone()
                    spans = {n: ends[2 * i : 2 * i + 2] for i, n in enumerate(dates)}
            except psycopg.errors.QueryCanceled:
                pass  # Too large to count in time. The sample still works.
            picked = []
            for c in columns:
                name = sql.Identifier(c["name"])
                form = {
                    "number": "{}" if re.match("(small|big)?int", c["type"]) else "{}::float8",
                    "date": "extract(epoch FROM {})::float8",
                    "boolean": "{}::boolean",
                    "text": f"left({{}}::text, {TEXT_LENGTH})",
                    "other": "CASE WHEN {} IS NOT NULL THEN 1 END",
                }[c["kind"]]
                picked.append(sql.SQL(form).format(name))
            query = sql.SQL("SELECT {} FROM {}").format(sql.SQL(",").join(picked), place)
            size = entry["rows"] if total is None else total
            rows, spread = None, total is not None and total <= limit
            if size > limit and entry["relation"] in "rpm":
                share = 90 * limit / size  # Below the limit, so that the end isn't cut off.
                # Picking single rows reads the whole table, which the count just did in time.
                # Otherwise pick whole pages, which is quick but less even.
                method = sql.SQL("SYSTEM" if total is None else "BERNOULLI")
                part = sql.SQL("{} TABLESAMPLE {} ({}) REPEATABLE (0) LIMIT {}").format(
                    query, method, sql.Literal(share), sql.Literal(limit)
                )
                try:
                    with conn.transaction():
                        rows = conn.execute(part).fetchall()
                except (psycopg.errors.FeatureNotSupported, psycopg.errors.QueryCanceled):
                    pass
                # A small table on a few large pages can come back nearly empty.
                spread = rows is not None and len(rows) >= limit / 4
            if not rows or (size > limit and not spread):
                rows = conn.execute(sql.SQL("{} LIMIT {}").format(query, sql.Literal(limit))).fetchall()
        frame = pd.DataFrame(rows, columns=[c["name"] for c in columns])
        for c in columns:
            if c["kind"] in ("number", "date"):
                frame[c["name"]] = pd.to_numeric(frame[c["name"]])
        return dict(frame=frame, columns=columns, total=total, spread=spread, spans=spans)


def tiger(*args):
    result = subprocess.run(["tiger", *args, "--skip-update-check", "--analytics=false", "--color=false"],
                            text=True, capture_output=True, timeout=30)
    if result.returncode:
        raise ConnectionError("Tiger CLI access unavailable")
    return result.stdout.strip()


class Tiger(Postgres):
    id = "tiger-data"
    label = "Tiger Data"
    description = "The Tiger Data account in .env."

    def connection_string(self):
        service = next((s for s in json.loads(tiger("service", "list", "-o", "json"))
                        if s["name"] == "mlops-churn-rehearsal"), None)
        if not service:
            raise ConnectionError("No selected service")
        dsn = tiger("db", "connection-string", service["service_id"], "--with-password", "--read-only")
        return dsn

    def connect(self):
        dsn = os.environ.get("TIGER_READ_DSN") or self.connection_string()
        return psycopg.connect(dsn, sslmode="require", connect_timeout=10)


class Bundled(Postgres):
    """The same table in the workspace's own database, read by a SELECT-only role."""

    id = "sample-database"
    label = "Sample database"
    description = "Synthetic subscriptions in the platform's own database."
    reader = "sample_reader"

    def connect(self):
        return db(self.reader)


def parse(raw, rows=None):
    """A CSV file as a data frame. Accepts what spreadsheets export in most countries."""
    import pandas as pd

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    header = text.lstrip().split("\n", 1)[0]
    separator = max(",;\t|", key=header.count)
    data = pd.read_csv(io.StringIO(text), sep=separator, nrows=rows, low_memory=False, index_col=False)
    return data.rename(columns=str)


def csv_kind(values):
    known = values.dropna().astype(str)
    dates = len(known) and known.str.fullmatch(r"\d{4}-\d\d-\d\d([ T].*)?").all()
    return "date" if dates else kind(str(values.dtype))


class Files(Source):
    """CSV files: the sample table, and the ones that people add to their workspace."""

    id = "csv-file"
    label = "CSV file"
    description = "CSV files you add, and the synthetic subscriptions as a file."
    protection = "The file is only opened for reading"
    records = "File name, checksum, table and time"

    def __init__(self, folder, added=None):
        self.folder = Path(folder)
        self.added = Path(added) if added else None

    def path(self, table):
        return self.folder / (table + ".csv")

    def columns(self, table):
        import pandas as pd

        return {name: csv_kind(values) for name, values in pd.read_csv(self.path(table)).items()}

    def read(self, table, limit):
        import pandas as pd

        raw = self.path(table).read_bytes()  # Once, so the checksum is of these rows.
        data = pd.read_csv(io.BytesIO(raw)).sort_values(
            ORDER, kind="stable", ignore_index=True
        )
        origin = f"{self.path(table).name} sha256:{hashlib.sha256(raw).hexdigest()}"
        return data[FIELDS.split(",")].head(limit), origin

    def write(self, table, frame):
        """Used by setup only. Readers never see a half-written file."""
        self.folder.mkdir(parents=True, exist_ok=True)
        pending = self.path(table).with_suffix(".tmp")
        frame.to_csv(pending, index=False)
        pending.replace(self.path(table))

    def catalog(self):
        paths = [self.path(t) for t in self.tables if self.path(t).exists()]
        paths += sorted(self.added.glob("*.csv")) if self.added else []
        tables = []
        for path in paths:
            # A file declares no types, so the first rows have to tell.
            data = parse(path.read_bytes(), rows=1000)
            columns = [column(n, k := csv_kind(v), k) for n, v in data.items()]
            added = path.parent == self.added
            tables.append(dict(table=path.stem, path=path, added=added, columns=columns))
        return tables

    def scan(self, entry, limit):
        import numpy as np
        import pandas as pd

        data = parse(entry["path"].read_bytes())
        columns, spans = [], {}
        for name, values in data.items():
            found = csv_kind(values)
            columns.append(column(name, found, found))
            if found == "date":
                moments = pd.to_datetime(values, utc=True, format="ISO8601", errors="coerce")
                seconds = (moments - pd.Timestamp(0, tz="UTC")).dt.total_seconds()
                # A date that does not exist, or is out of range, is not the same as no date.
                data[name] = seconds.mask(moments.isna() & values.notna(), np.inf)
                spans[name] = [seconds.min(), seconds.max()]
            elif found == "text":
                data[name] = values.astype(str).str.slice(0, TEXT_LENGTH).where(values.notna())
        total = len(data)
        frame = data.sample(limit, random_state=0) if total > limit else data
        return dict(frame=frame.reset_index(drop=True), columns=columns, total=total, spread=True, spans=spans)

    def add(self, name, raw):
        """Keep an uploaded file as it is. Returns the table's name."""
        name = re.sub(r"[^a-z0-9]+", "_", Path(name).stem.lower()).strip("_")[:60]
        if not name:
            raise ValueError("Give the file a name with letters or digits.")
        if len(raw) > FILE_BYTES:
            raise ValueError(f"Files can be up to {FILE_BYTES // 1_000_000} MB.")
        try:
            data = parse(raw)
        except (ValueError, RecursionError):  # pandas' own errors are ValueErrors.
            raise ValueError("This file can't be read as CSV.") from None
        if "\0" in raw[:1000].decode("latin-1") or data.empty or len(data.columns) < 2:
            raise ValueError("This needs a header row, two or more columns, and rows below it.")
        if len(data.columns) > MAX_COLUMNS:
            raise ValueError(f"Files can have up to {MAX_COLUMNS} columns.")
        self.added.mkdir(parents=True, exist_ok=True)
        target = self.added / (name + ".csv")
        if target.exists():
            raise ValueError(f"There is already a file called {name}. Remove it first, or rename yours.")
        if len(list(self.added.glob("*.csv"))) >= MAX_FILES:
            raise ValueError(f"A workspace can hold {MAX_FILES} files. Remove one first.")
        pending = target.with_suffix(".tmp")
        pending.write_bytes(raw)
        pending.replace(target)
        return name

    def remove(self, table):
        """Only files that people added. The sample table stays."""
        entry = next((e for e in self.catalog() if e["table"] == table and e["added"]), None)
        if entry:
            entry["path"].unlink(missing_ok=True)
        return bool(entry)
