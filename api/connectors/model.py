import json
import math
import os
import re
import time
import uuid

import httpx

from api.db.connection import db

# Spending on the same allowance that this database has no record of.
OPENING_MICRO_USD = int(os.getenv("OPENING_SPEND_MICRO_USD") or 0)


class AuthenticationError(Exception):
    """The provider does not accept the API key."""


class RateLimitError(Exception):
    """The provider's request or token limit is used up."""


def spending(conn, workspace):
    """What a workspace has spent, in micro-USD."""
    return int(
        conn.execute(
            "SELECT coalesce(sum(cost),0) FROM calls WHERE workspace=%s", (workspace,)
        ).fetchone()[0]
    )


class Paid:
    """Reserve the highest possible cost before each call, then record the actual cost."""

    # Set by each provider. Prices are USD per million tokens, so also micro-USD per token.
    name = label = key = None
    input_price = output_price = max_tokens = 0
    rejected = ()  # Errors that mean the provider did no work and charges nothing.

    def __init__(self, ceiling=5_000_000, require_approval=False):
        self.require_approval = require_approval
        self.ceiling = min(5_000_000, ceiling)

    def complete(self, prompt):
        """Return the reply, input tokens and output tokens."""
        raise NotImplementedError

    def price(self, tokens_in, tokens_out):
        return math.ceil(tokens_in * self.input_price + tokens_out * self.output_price)

    def ask(self, prompt, request):
        key = uuid.uuid4().hex
        reserve = self.price(len(json.dumps(prompt).encode()) * 2 + 2000, self.max_tokens)
        with db() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(483044)")
            if self.require_approval:
                from api.db.store import permitted

                if not permitted(conn, request):
                    raise PermissionError("Plan approval required")
            if conn.execute(
                "SELECT 1 FROM calls WHERE request=%s AND NOT confirmed", (request,)
            ).fetchone():
                raise PermissionError("Resolve outstanding model call before retry")
            spent = (
                OPENING_MICRO_USD
                + conn.execute("SELECT coalesce(sum(cost),0) FROM calls").fetchone()[0]
            )
            if spent + reserve > self.ceiling:
                raise PermissionError("Allowance exhausted")
            # Evaluations run outside any request and count toward the total only.
            row = conn.execute(
                "SELECT w.id, w.budget FROM requests r JOIN workspaces w ON w.id=r.workspace WHERE r.id=%s",
                (request,),
            ).fetchone()
            if row and spending(conn, row[0]) + reserve > row[1]:
                raise PermissionError("Workspace allowance exhausted")
            conn.execute(
                "INSERT INTO calls(id,request,cost,confirmed,workspace) VALUES (%s,%s,%s,false,%s)",
                (key, request, reserve, row and row[0]),
            )
        try:
            reply, tokens_in, tokens_out = self.complete(prompt)
        except self.rejected:
            with db() as conn:
                conn.execute("DELETE FROM calls WHERE id=%s", (key,))
            raise
        self.usage = dict(input_tokens=tokens_in, output_tokens=tokens_out)
        cost = self.price(tokens_in, tokens_out)
        with db() as conn:
            conn.execute(
                "UPDATE calls SET cost=%s,confirmed=true WHERE id=%s", (cost, key)
            )
        return reply, cost


class Haiku(Paid):
    name = "claude-haiku-4-5-20251001"
    label, key = "Anthropic", "ANTHROPIC_API_KEY"
    input_price, output_price, max_tokens = 1, 5, 350

    def __init__(self, **options):
        import anthropic

        super().__init__(**options)
        self.client = anthropic.Anthropic(max_retries=0, timeout=40)
        self.rejected = (anthropic.AuthenticationError, anthropic.RateLimitError)

    def complete(self, prompt):
        result = self.client.messages.create(
            model=self.name,
            max_tokens=self.max_tokens,
            messages=[{"role": "user", "content": prompt}],
        )
        return (
            result.content[0].text,
            result.usage.input_tokens,
            result.usage.output_tokens,
        )


class Groq(Paid):
    name = "openai/gpt-oss-120b"
    label, key = "Groq", "GROQ_API_KEY"
    # The model reasons before it answers, and that counts as output.
    input_price, output_price, max_tokens = 0.33, 0.71, 1000
    rejected = (AuthenticationError, RateLimitError)

    def complete(self, prompt):
        for attempt in range(5):
            response = httpx.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": "Bearer " + os.environ[self.key]},
                json=dict(
                    model=self.name,
                    messages=[{"role": "user", "content": prompt}],
                    max_completion_tokens=self.max_tokens,
                    reasoning_effort="low",
                ),
                timeout=40,
            )
            if response.status_code != 429:
                break
            # The per-minute limit clears in seconds. The daily one is not worth waiting for.
            wait = float(response.headers.get("retry-after") or 5)
            if wait > 60 or attempt == 4:
                raise RateLimitError
            time.sleep(wait)
        if response.status_code == 401:
            raise AuthenticationError
        response.raise_for_status()
        result = response.json()
        usage = result["usage"]
        return (
            result["choices"][0]["message"]["content"] or "",
            usage["prompt_tokens"],
            usage["completion_tokens"],
        )


class Offline:
    """Fixed rules for running without an API key. It makes no judgement of its own."""

    name = "offline-rules"

    def ask(self, prompt, request):
        choices = re.search(r"Return only one \w+ from (\[.*?\])\.", prompt)
        if choices:
            allowed = re.findall(r"'(\w+)'", choices[1])
            return ("RUN" if "RUN" in allowed else allowed[0]), 0
        # Otherwise this is the plan. Order the steps so dependencies come first.
        waiting = json.JSONDecoder().raw_decode(prompt[prompt.index("{") :])[0]
        order = []
        while waiting:
            ready = next(n for n, needs in waiting.items() if set(needs) <= set(order))
            order.append(ready)
            del waiting[ready]
        return json.dumps(order), 0
