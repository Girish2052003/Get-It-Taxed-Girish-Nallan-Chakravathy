"""One durable model-request and reservation budget shared by every run process."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from .config import cost_budget_receipt, effective_token_limit
from .providers import ProviderBudgetExhausted, ProviderError


class SharedBudget:
    @classmethod
    def for_run(cls, path, settings):
        return cls(path, settings.get("max_tool_calls", 100), settings.get("max_tokens_per_run", 1000000),
                   max_run_cost_usd=settings.get("max_run_cost_usd", ""),
                   max_usd_per_million_tokens=settings.get("max_usd_per_million_tokens", ""))

    def __init__(self, path, max_calls=100, max_tokens=1000000, *,
                 max_run_cost_usd="", max_usd_per_million_tokens=""):
        self.path = Path(path)
        self._policy = {"max_tokens_per_run": max_tokens, "max_run_cost_usd": max_run_cost_usd,
                        "max_usd_per_million_tokens": max_usd_per_million_tokens}
        if max_run_cost_usd != "" or max_usd_per_million_tokens != "":
            max_tokens = effective_token_limit(self._policy)
        for limit in (max_calls, max_tokens):
            if type(limit) is not int or not 0 <= limit < (1 << 63):
                raise ProviderError("Invalid run model budget.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS model_budget(
                       id INTEGER PRIMARY KEY CHECK(id=1), max_calls INTEGER NOT NULL,
                       max_tokens INTEGER NOT NULL, calls INTEGER NOT NULL, tokens INTEGER NOT NULL)""")
            inserted = db.execute(
                "INSERT OR IGNORE INTO model_budget VALUES(1,?,?,0,0)",
                (max_calls, max_tokens),
            ).rowcount
            stored = db.execute(
                "SELECT max_calls,max_tokens FROM model_budget WHERE id=1"
            ).fetchone()
            if stored != (max_calls, max_tokens):
                raise ProviderError("The model budget for this run is immutable.")
            # A pre-ceiling ledger represents an unpriced run. Pin the exact
            # policy along with the counters, including prices with equal floors.
            db.execute("""CREATE TABLE IF NOT EXISTS model_cost_policy(
                       id INTEGER PRIMARY KEY CHECK(id=1), policy TEXT NOT NULL)""")
            policy = json.dumps(self._policy, sort_keys=True) if max_run_cost_usd else ""
            db.execute("INSERT OR IGNORE INTO model_cost_policy VALUES(1,?)", (policy if inserted else "",))
            if db.execute("SELECT policy FROM model_cost_policy WHERE id=1").fetchone() != (policy,):
                raise ProviderError("The model cost policy for this run is immutable.")
        self.max_calls, self.max_tokens = max_calls, max_tokens

    def _connect(self):
        return sqlite3.connect(str(self.path), timeout=30)

    def reserve(self, prompt, output_tokens, *, attempt_key=None, attempt_limit=None):
        if (
            not isinstance(prompt, str)
            or type(output_tokens) is not int
            or output_tokens < 0
        ):
            raise ProviderError("Invalid model token reservation.")
        cost = len(prompt.encode("utf-8")) + output_tokens
        if cost >= 1 << 63:
            raise ProviderBudgetExhausted("The token reservation exceeds the run budget. No request was sent.",
                                         details={"budget_scope": "run", "requested_reserved_tokens": cost})
        with closing(self._connect()) as db, db:
            if attempt_key is not None:
                if not isinstance(attempt_key, str) or type(attempt_limit) is not int or attempt_limit < 0:
                    raise ProviderError("Invalid attempt request budget.")
                db.execute("CREATE TABLE IF NOT EXISTS model_attempt_calls(id TEXT PRIMARY KEY, calls INTEGER NOT NULL)")
                db.execute("INSERT OR IGNORE INTO model_attempt_calls VALUES(?,0)", (attempt_key,))
                if not db.execute("UPDATE model_attempt_calls SET calls=calls+1 WHERE id=? AND calls<?",
                                  (attempt_key, attempt_limit)).rowcount:
                    raise ProviderError("This attempt's tool budget is exhausted. No request was sent.")
            changed = db.execute(
                """UPDATE model_budget SET calls=calls+1,tokens=tokens+?
                                 WHERE id=1 AND calls<max_calls AND max_tokens>0 AND max_tokens-tokens>=?""",
                (cost, cost),
            )
            if changed.rowcount != 1:
                limits = db.execute("SELECT max_calls,max_tokens,calls,tokens FROM model_budget WHERE id=1").fetchone()
                raise ProviderBudgetExhausted("This run's model request or token budget is exhausted. No request was sent.",
                    details={"budget_scope": "run", "max_calls": limits[0], "max_reserved_tokens": limits[1],
                             "used_calls": limits[2], "reserved_tokens": limits[3],
                             "requested_reserved_tokens": cost})
        return cost

    def snapshot(self):
        with closing(self._connect()) as db:
            calls, tokens = db.execute(
                "SELECT calls,tokens FROM model_budget WHERE id=1"
            ).fetchone()
        return {
            "calls": calls,
            "reserved_tokens": tokens,
            "token_accounting": "conservative UTF-8 bytes plus maximum output tokens",
            **cost_budget_receipt(self._policy, tokens),
        }

    def record_response(self, metadata):
        """Persist the gateway's already redacted stop/usage receipt additively.

        This observation never changes reservations or substitutes provider
        usage estimates for the run's conservative charged budget.
        """
        with closing(self._connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS model_response_events(
                          id INTEGER PRIMARY KEY, received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                          metadata TEXT NOT NULL)""")
            db.execute("INSERT INTO model_response_events(metadata) VALUES(?)",
                       (json.dumps(metadata, ensure_ascii=True, sort_keys=True, allow_nan=False),))
