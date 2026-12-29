"""Shared runtime for the AegeanOps hosted agents (ADR 0004, ADR 0005).

* The model proposes, code decides (non-negotiable 4): the model sees typed tools only. Each tool validates its
  arguments with Pydantic, then calls one typed SQL function with bound parameters. No SQL text from the model.
* Data is never instructions (non-negotiable 5): transcripts, tool results and other agents' output go into the
  conversation as delimited user content, never into `instructions`.
* Bounded: at most MAX_TURNS model calls and MAX_TOOL_CALLS tool calls per invocation; structured final output.
* Identity: the platform's agent identity (ManagedIdentityCredential) for both the model (Responses API through the
  project endpoint, allowed by default: Learn, deploy-hosted-agent) and HorizonDB (Entra token, over Private Link).
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import psycopg
import psycopg.rows
from azure.identity import ManagedIdentityCredential, DefaultAzureCredential
from pydantic import BaseModel, ConfigDict, ValidationError

PG_SCOPE = "https://ossrdbms-aad.database.windows.net/.default"
MAX_TURNS = int(os.environ.get("AGENT_MAX_TURNS", "6"))
MAX_TOOL_CALLS = int(os.environ.get("AGENT_MAX_TOOL_CALLS", "8"))
MODEL = os.environ.get("AEGEANOPS_CHAT_DEPLOYMENT", "gpt-5.4")


def credential():
    # In Foundry the agent identity is served through the managed identity endpoint; locally, the az login.
    return ManagedIdentityCredential() if os.environ.get("FOUNDRY_PROJECT_ENDPOINT") and os.environ.get("IDENTITY_ENDPOINT") \
        else DefaultAzureCredential(exclude_interactive_browser_credential=True)


_cred = None
_conn: psycopg.Connection | None = None
_opened = 0.0


def cred():
    global _cred
    _cred = _cred or credential()
    return _cred


def db() -> psycopg.Connection:
    """One autocommit connection per process, re-opened when broken or older than 45 min (token lifetime)."""
    global _conn, _opened
    if _conn is not None and (_conn.closed or _conn.broken or time.time() - _opened > 2700):
        try:
            _conn.close()
        finally:
            _conn = None
    if _conn is None:
        _conn = psycopg.connect(host=os.environ["PGHOST"], dbname=os.environ.get("PGDATABASE", "postgres"),
                                user=os.environ["PGUSER"], password=cred().get_token(PG_SCOPE).token,
                                sslmode="require", connect_timeout=15, autocommit=True,
                                application_name=os.environ.get("FOUNDRY_AGENT_NAME", "aegeanops-agent"))
        _opened = time.time()
    return _conn


def rows(sql: str, params: tuple) -> list[dict]:
    with db().cursor(row_factory=psycopg.rows.dict_row) as cur:
        cur.execute(sql, params)
        return [{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()} for r in cur.fetchall()]


class Args(BaseModel):
    """Base for tool arguments: unknown fields are refused, not ignored (a model can't add e.g. a fault_id)."""
    model_config = ConfigDict(extra="forbid")


@dataclass
class Tool:
    name: str
    description: str
    args: type[BaseModel]
    fn: Callable[[BaseModel], Any]

    def schema(self) -> dict:
        return {"type": "function", "name": self.name, "description": self.description,
                "parameters": _strict(self.args.model_json_schema()), "strict": True}


@dataclass
class Run:
    tool_calls: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0, "model_calls": 0})
    model_s: float = 0.0
    tools_s: float = 0.0


class Blocked(Exception):
    """The platform's content filter refused the input (e.g. a jailbreak planted in a transcript). Not retried."""


def delimited(label: str, content: Any) -> str:
    body = content if isinstance(content, str) else json.dumps(content, default=str)
    body = body.replace("</data>", "&lt;/data&gt;")
    return f'<data source="{label}">\n{body}\n</data>'


def run_agent(instructions: str, user_content: list[str], tools: list[Tool], output: type[BaseModel]) -> tuple[BaseModel, Run]:
    import openai
    from azure.ai.projects import AIProjectClient

    run = Run()
    client = AIProjectClient(endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"], credential=cred()).get_openai_client()
    by_name = {t.name: t for t in tools}
    out_schema = output.model_json_schema()
    items: list[Any] = [{"role": "user", "content": "\n\n".join(user_content)}]
    fmt = {"format": {"type": "json_schema", "name": output.__name__, "schema": _strict(out_schema), "strict": True}}
    for turn in range(MAX_TURNS):
        t0 = time.perf_counter()
        try:
            resp = client.responses.create(model=MODEL, instructions=instructions, input=items, store=False,
                                           tools=[t.schema() for t in tools] if len(run.tool_calls) < MAX_TOOL_CALLS else [],
                                           text=fmt, reasoning={"effort": "low"})
        except openai.BadRequestError as e:
            if "content management policy" in str(e) or getattr(e, "code", None) == "content_filter":
                raise Blocked("azure_content_filter") from None
            raise
        finally:
            run.model_s += time.perf_counter() - t0
        run.usage["model_calls"] += 1
        if resp.usage:
            run.usage["input_tokens"] += resp.usage.input_tokens
            run.usage["output_tokens"] += resp.usage.output_tokens
        calls = [o for o in resp.output if o.type == "function_call"]
        if not calls:
            try:
                return output.model_validate_json(resp.output_text), run
            except ValidationError as e:
                raise RuntimeError(f"model output failed validation: {e.errors()[:3]}") from None
        items += [o.model_dump(exclude_none=True) for o in resp.output]
        for c in calls:
            t1 = time.perf_counter()
            result = _call(by_name, c.name, c.arguments)
            run.tools_s += time.perf_counter() - t1
            run.tool_calls.append({"name": c.name, "args": c.arguments[:300], "ok": "error" not in result,
                                   "ms": round((time.perf_counter() - t1) * 1000, 1)})
            items.append({"type": "function_call_output", "call_id": c.call_id, "output": delimited(f"tool:{c.name}", result)})
    raise RuntimeError(f"no final answer after {MAX_TURNS} model calls")


def _call(by_name: dict[str, Tool], name: str, arguments: str) -> dict:
    tool = by_name.get(name)
    if tool is None:
        return {"error": f"unknown tool {name}"}
    try:
        args = tool.args.model_validate_json(arguments)
    except ValidationError as e:
        return {"error": "invalid arguments", "detail": [x["msg"] for x in e.errors()][:3]}
    try:
        return {"result": tool.fn(args)}
    except psycopg.Error as e:
        return {"error": f"database refused: {e.sqlstate}", "detail": (e.diag.message_primary or "")[:200]}
    except PermissionError as e:
        return {"error": "refused by code", "detail": str(e)}


def _strict(schema: dict) -> dict:
    """Responses strict mode: every object closed, every property required (nullable where optional)."""
    def fix(s: dict) -> dict:
        s.pop("title", None)
        s.pop("default", None)
        if s.get("type") == "object" or "properties" in s:
            s["additionalProperties"] = False
            s["required"] = list(s.get("properties", {}))
            for p in s.get("properties", {}).values():
                fix(p)
        if "items" in s:
            fix(s["items"])
        for k in ("anyOf", "allOf"):
            for x in s.get(k, []):
                fix(x)
        for d in s.get("$defs", {}).values():
            fix(d)
        return s
    return fix(json.loads(json.dumps(schema)))
