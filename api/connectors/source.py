"""Where a workspace's data comes from.

To add a source, subclass Source, fill in its two abstract methods, offer it in
api/settings.py and add it to checks/sources.py. Consent and row limits live in the base
class, so a new source cannot skip them. The agents never see which source is in use.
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


class Source(ABC):
    id: str
    label: str  # Saved in each plan, so renaming a source pauses plans waiting to start.
    description: str
    protection: str  # What stops the platform from changing the data.
    records: str  # What lineage says about the origin.
    tables = (TABLE,)
    target = None  # Set when the same source can point at different data.

    @property
    def table(self):
        return self.tables[0]

    @abstractmethod
    def columns(self, table) -> dict[str, str]:
        """Each column this source may read, with its kind: number, date, boolean or text."""

    @abstractmethod
    def read(self, table, limit):
        """The first rows by ORDER as a data frame with the columns in FIELDS, and where
        exactly they came from. Never put a user name or password in the second part."""

    def capabilities(self):
        return {
            "Find tables": "Column names and types",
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

    def parts(self, table):
        """Schema and name."""
        return table.split(".")

    def columns(self, table):
        with self.session() as conn:
            # Only the columns that this role has a grant on.
            result = conn.execute(
                "SELECT a.attname, format_type(a.atttypid, NULL) FROM pg_attribute a "
                "JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname=%s AND c.relname=%s AND a.attnum>0 AND NOT a.attisdropped "
                "AND has_column_privilege(c.oid, a.attnum, 'SELECT') ORDER BY a.attnum",
                self.parts(table),
            )
            return {name: kind(data_type) for name, data_type in result}

    def read(self, table, limit):
        import pandas as pd

        fields = FIELDS.split(",")
        query = sql.SQL("SELECT {} FROM {} ORDER BY {} LIMIT %s").format(
            sql.SQL(",").join(map(sql.Identifier, fields)),
            sql.Identifier(*self.parts(table)),
            sql.Identifier(ORDER),
        )
        with self.session() as conn:
            rows = conn.execute(query, (limit,)).fetchall()
            origin = f"{conn.info.host}/{conn.info.dbname}"
        return pd.DataFrame(rows, columns=fields), origin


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


class Files(Source):
    """A folder with one CSV file per table, named after the table."""

    id = "csv-file"
    label = "CSV file"
    description = "The same synthetic subscriptions, read from a file."
    protection = "The file is only opened for reading"
    records = "File name, checksum, table and time"

    def __init__(self, folder):
        self.folder = Path(folder)

    def path(self, table):
        return self.folder / (table + ".csv")

    def columns(self, table):
        import pandas as pd

        found = {}
        for name, values in pd.read_csv(self.path(table)).items():
            known = values.dropna().astype(str)
            dates = len(known) and known.str.fullmatch(r"\d{4}-\d\d-\d\d([ T].*)?").all()
            found[name] = "date" if dates else kind(str(values.dtype))
        return found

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
