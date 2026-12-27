"""Generate the synthetic subscriptions and load them into a PostgreSQL database.

Nine periods of 1,000 subscribers, 31 days apart. From period 7 on, the app counts
background refreshes as sessions. Usage looks higher while people cancel as before, so
drift checks and retraining have something to find.
"""

import os

import numpy as np
import pandas as pd

from api.connectors.source import FIELDS

PERIODS, SIZE, CHANGE = 9, 1000, 7


def generate(seed=17):
    rng = np.random.default_rng(seed)
    frames = []
    for period in range(1, PERIODS + 1):
        plan = rng.choice(["basic", "plus", "pro"], SIZE, p=[0.5, 0.3, 0.2])
        tenure = rng.integers(1, 61, SIZE)
        opened = rng.poisson(8, SIZE)
        sessions = np.minimum(opened + (rng.poisson(5, SIZE) if period >= CHANGE else 0), 100)
        support = rng.poisson(0.8, SIZE)
        late = rng.binomial(1, 0.15, SIZE)
        score = (
            -1.75
            - 0.35 * (opened - 8)
            + 0.5 * support
            + 1.3 * late
            - 0.025 * (tenure - 30)
            + np.select([plan == "basic", plan == "pro"], [0.3, -0.4], 0)
        )
        churn = rng.binomial(1, 1 / (1 + np.exp(-score)))
        as_of = pd.Timestamp("2025-01-01") + pd.Timedelta(days=31 * (period - 1))
        left = as_of + pd.to_timedelta(rng.integers(1, 31, SIZE), unit="D")
        frames.append(
            pd.DataFrame(
                dict(
                    subscriber_id=np.arange(SIZE) + (period - 1) * SIZE + 1,
                    period=period,
                    as_of=as_of.date(),
                    tenure=tenure,
                    plan=plan,
                    sessions_14d=sessions,
                    support_30d=support,
                    late_payment=late,
                    cancelled_at=[
                        day.date() if gone else None for day, gone in zip(left, churn)
                    ],
                    churn=churn,
                )
            )
        )
    return pd.concat(frames, ignore_index=True)[FIELDS.split(",")]


def load(conn):
    """Create and fill the table once. An existing table is never changed."""
    if conn.execute("SELECT to_regclass('rehearsal.subscriptions')").fetchone()[0]:
        return False
    conn.execute("""
        CREATE SCHEMA IF NOT EXISTS rehearsal;
        CREATE TABLE rehearsal.subscriptions (
            subscriber_id int PRIMARY KEY, period int NOT NULL, as_of date NOT NULL,
            tenure int NOT NULL, plan text NOT NULL, sessions_14d int NOT NULL,
            support_30d int NOT NULL, late_payment int NOT NULL,
            cancelled_at date, churn int NOT NULL);
        """)
    rows = generate().astype(object).itertuples(index=False, name=None)
    with (
        conn.cursor() as cursor,
        cursor.copy(f"COPY rehearsal.subscriptions ({FIELDS}) FROM STDIN") as copy,
    ):
        for row in rows:
            copy.write_row(row)
    return True


if __name__ == "__main__":
    import psycopg

    with psycopg.connect(os.environ["SAMPLE_WRITE_DSN"]) as connection:
        print("Loaded 9,000 rows" if load(connection) else "Table exists, left as is")
