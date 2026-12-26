"""AI Assist: Claude as an assistant inside Prooflix.

The first place it helps is the SQL editor. When a query fails, the editor offers to
ask AI Assist. Only when the user accepts are the query, the error and the catalog's
tables and columns (never their rows) sent to Claude. Claude explains the failure
and suggests a corrected query. The suggestion is checked to be one read-only
SELECT, and it runs only when the user clicks Run.

The Claude account details are secrets, so they live in
``PROOFLIX_HOME/ai_assist.json`` (mode 600) and never in a repository. An admin sets
them in the AI Assist tab. When no key is saved, the server's ``ANTHROPIC_API_KEY``
environment variable is used if it is set. The key is never sent back to the
browser: the client only sees its last four characters.
"""

from __future__ import annotations

import json
import re
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import anthropic
import duckdb
from pydantic import BaseModel, Field

from .alerts import _write_private

log = logging.getLogger(__name__)

SETTINGS_FILE = "ai_assist.json"
DEFAULT_MODEL = "claude-opus-5-5"
# model id -> (label, input $ per million tokens, output $ per million tokens).
# Anthropic's list prices (platform.claude.com pricing, November 2026); update them here when they change.
MODELS = {
    "claude-opus-5-5": ("Claude Opus 5.5 (recommended)", 4.00, 20.00),
    "claude-sonnet-5-5": ("Claude Sonnet 5.5 (faster, cheaper)", 2.00, 10.00),
    "claude-haiku-5-5": ("Claude Haiku 5.5 (fastest, cheapest)", 0.10, 0.50),
    "claude-fable-5-2": ("Claude Fable 5.2 (most capable)", 8.00, 40.00),
}
EFFORTS = ("low", "medium", "high")
# models that take the server-side refusal fallback (Haiku has none)
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2"}
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TABLES = 300  # tables described to Claude; more are listed by name only
MAX_TEXT = 100_000  # characters of SQL or error text accepted


class AiAssistFileError(RuntimeError):
    """ai_assist.json exists but can't be read: refuse rather than treat it as empty."""


class AiAssistError(Exception):
    """Claude couldn't answer. ``status`` is the HTTP status to report."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


class Settings(BaseModel):
    enabled: bool = True
    api_key: str = ""
    model: str = DEFAULT_MODEL
    effort: Literal["low", "medium", "high"] = "medium"
    key_saved_at: str = ""  # when the saved key was set (UTC, ISO 8601)


class AiAssistStore:
    """The Claude account settings in ``<home>/ai_assist.json`` (in memory when home is None)."""

    def __init__(self, home: Path | None):
        self.file = home / SETTINGS_FILE if home is not None else None
        self._memory = Settings()
        self._lock = threading.RLock()

    def get(self) -> Settings:
        if self.file is None:
            return self._memory.model_copy()
        try:
            data = json.loads(self.file.read_text())
            return Settings.model_validate(data)
        except FileNotFoundError:
            return Settings()
        except (OSError, ValueError) as e:
            log.error("%s can't be read: %s", self.file, e)
            raise AiAssistFileError("The AI Assist settings file can't be read; fix or remove it (see the server log)") from None

    def update(
        self,
        *,
        enabled: bool,
        model: str,
        effort: str,
        api_key: str | None = None,
        remove_key: bool = False,
    ) -> Settings:
        """Change the settings. api_key None (or empty) keeps the saved key."""
        if model not in MODELS:
            raise ValueError(f"model: one of {', '.join(MODELS)}")
        if effort not in EFFORTS:
            raise ValueError(f"effort: one of {', '.join(EFFORTS)}")
        key = (api_key or "").strip()
        if key and (len(key) < 20 or len(key) > 500 or any(c.isspace() for c in key)):
            raise ValueError("api_key: this doesn't look like a Claude API key")
        with self._lock:
            current = self.get()
            new_key = "" if remove_key else (key or current.api_key)
            if remove_key:
                saved_at = ""
            elif key:
                saved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            else:
                saved_at = current.key_saved_at
            s = Settings(enabled=enabled, model=model, effort=effort, api_key=new_key, key_saved_at=saved_at)
            if self.file is None:
                self._memory = s
            else:
                _write_private(self.file, s.model_dump())
            return s


def env_key() -> str:
    import os

    return os.environ.get("ANTHROPIC_API_KEY", "").strip()


def key_of(s: Settings) -> tuple[str, Literal["saved", "environment", "none"]]:
    if s.api_key:
        return s.api_key, "saved"
    if env_key():
        return env_key(), "environment"
    return "", "none"


def _key_prefix(key: str) -> str:
    """The key's kind, e.g. "sk-ant-api03": not secret, and tells keys apart."""
    parts = key.split("-")
    prefix = "-".join(parts[:3])
    return prefix if key.startswith("sk-ant-") and len(parts) > 3 and len(prefix) <= 14 else ""


def public(s: Settings) -> dict:
    """The settings as the browser may see them: never the key itself."""
    key, source = key_of(s)
    return {
        "enabled": s.enabled,
        "model": s.model,
        "effort": s.effort,
        "key_source": source,
        "key_hint": f"…{key[-4:]}" if key else None,
        "key_prefix": _key_prefix(key) if key else None,
        "key_saved_at": (s.key_saved_at or None) if source == "saved" else None,
        "ready": s.enabled and bool(key),
        "models": [
            {"id": k, "label": label, "input_price": inp, "output_price": out}
            for k, (label, inp, out) in MODELS.items()
        ],
    }


def _client(s: Settings) -> anthropic.Anthropic:
    key, _ = key_of(s)
    if not s.enabled:
        raise AiAssistError("AI Assist is turned off; an admin can turn it on in the AI Assist tab", 409)
    if not key:
        raise AiAssistError("AI Assist has no Claude API key yet; an admin can add one in the AI Assist tab", 409)
    return anthropic.Anthropic(api_key=key, timeout=120.0, max_retries=2)


def _out_of_credit(e: Exception) -> bool:
    """The API refuses requests once the prepaid credit is used up (a 400 naming the balance, or a 402)."""
    if not isinstance(e, anthropic.APIStatusError):
        return False
    return e.status_code == 402 or (e.status_code == 400 and "credit balance" in str(e).lower())


def _api_error(e: Exception) -> AiAssistError:
    if isinstance(e, anthropic.AuthenticationError):
        return AiAssistError("Claude rejected the API key; check it in the AI Assist tab", 400)
    if _out_of_credit(e):
        return AiAssistError("The Claude account is out of credit; add credit in the Claude Console (Billing)", 402)
    if isinstance(e, anthropic.PermissionDeniedError):
        return AiAssistError("This API key isn't allowed to use the chosen model", 400)
    if isinstance(e, anthropic.NotFoundError):
        return AiAssistError("Claude doesn't know the chosen model; pick another in the AI Assist tab", 400)
    if isinstance(e, anthropic.RateLimitError):
        return AiAssistError("Claude's rate limit was reached; try again in a minute", 429)
    if isinstance(e, anthropic.APIStatusError):
        return AiAssistError(f"Claude answered with an error ({e.status_code}); try again", 502)
    if isinstance(e, anthropic.APIConnectionError):
        return AiAssistError("Claude can't be reached from the server; check its internet access", 502)
    return AiAssistError("Claude couldn't answer; see the server log", 502)


def test_connection(s: Settings) -> dict:
    """Check that the key works and can see the chosen model (no tokens are used)."""
    client = _client(s)
    try:
        model = client.models.retrieve(s.model)
    except anthropic.APIError as e:
        raise _api_error(e) from None
    return {"ok": True, "model": model.id, "display_name": model.display_name}


# ------------------------------------------------------------------ SQL editor
class SqlFix(BaseModel):
    """Claude's answer about a failed query."""

    diagnosis: str = Field(description="Why the query failed, in one to three plain sentences for the user.")
    explanation: str = Field(description="What the corrected query changes and why. Empty when there is no fix.")
    fixed_sql: str = Field(description="The complete corrected query, one DuckDB SELECT. Empty when it can't be fixed.")
    confidence: Literal["high", "medium", "low"]


SQL_SYSTEM = """You are AI Assist, the assistant built into Prooflix, a data platform. \
You help in its SQL editor. The editor runs read-only DuckDB SQL over Parquet and \
Delta tables in a catalog. Only one SELECT statement (WITH ... SELECT is fine) runs \
at a time; there is no INSERT, UPDATE, DDL, COPY, ATTACH or file access.

A user's query just failed. You get the query, DuckDB's error and the catalog's \
tables with their columns and types. Find the cause and write a corrected query that \
does what the user meant:
- Use only tables and columns that are in the catalog list, written as listed \
(qualified names such as schema.table, quoted with "" when needed).
- Keep the user's intent, formatting and comments; change only what the fix needs.
- Use DuckDB syntax and functions.
- If the intent is unclear, pick the most likely meaning and say which you chose. \
If the query can't be fixed (for example, the data it needs isn't in the catalog), \
leave fixed_sql empty and explain why in diagnosis.
Write diagnosis and explanation for a data analyst: short and plain, no preamble."""


def _catalog_text(tables: list[dict]) -> str:
    lines = []
    for t in tables[:MAX_TABLES]:
        cols = ", ".join(f"{c['name']} {c['type']}" for c in t["columns"])
        lines.append(f"- {t['qualified']} ({t.get('row_count', '?')} rows): {cols}")
    if len(tables) > MAX_TABLES:
        rest = ", ".join(t["qualified"] for t in tables[MAX_TABLES:])
        lines.append(f"(columns not listed for the other {len(tables) - MAX_TABLES} tables: {rest})")
    return "\n".join(lines) or "(the catalog has no tables)"


def check_select(sql: str) -> str | None:
    """None when sql is one read-only SELECT, else the reason it isn't."""
    conn = duckdb.connect(":memory:")
    try:
        statements = conn.extract_statements(sql)
    except duckdb.Error as e:
        return f"It doesn't parse: {str(e).splitlines()[0]}"
    finally:
        conn.close()
    if len(statements) != 1:
        return "It isn't exactly one statement"
    if statements[0].type != duckdb.StatementType.SELECT:
        return "It isn't a read-only SELECT"
    return None


def _ask(
    client: anthropic.Anthropic,
    s: Settings,
    system: str,
    prompt: str,
    output_format: type[BaseModel],
    history: list[dict] | None = None,
):
    """One request to Claude whose answer must match ``output_format``; errors become AiAssistError.
    ``history`` holds the earlier turns of a conversation (alternating user and assistant
    messages, starting with the user), sent before ``prompt``."""
    extra: dict = {}
    if s.model in FALLBACK_MODELS:
        extra = {"betas": [FALLBACK_BETA], "fallbacks": "default"}
    try:
        response = client.beta.messages.parse(
            model=s.model,
            max_tokens=16000,
            system=system,
            output_config={"effort": s.effort},
            messages=[*(history or []), {"role": "user", "content": prompt}],
            output_format=output_format,
            **extra,
        )
    except anthropic.APIError as e:
        log.warning("AI Assist request failed: %s", type(e).__name__)
        raise _api_error(e) from None
    if response.stop_reason == "refusal":
        raise AiAssistError("Claude declined to answer this one", 422)
    if response.stop_reason == "max_tokens" or response.parsed_output is None:
        raise AiAssistError("Claude's answer was cut off; try again", 502)
    return response


def suggest_sql_fix(s: Settings, sql: str, error: str, tables: list[dict]) -> dict:
    """Ask Claude why the query failed and for a corrected one."""
    if not sql.strip():
        raise AiAssistError("There is no query to look at", 422)
    if len(sql) > MAX_TEXT or len(error) > MAX_TEXT:
        raise AiAssistError("The query or error is too long to send (100,000 characters at most)", 413)
    client = _client(s)
    prompt = (
        f"<catalog>\n{_catalog_text(tables)}\n</catalog>\n\n"
        f"<query>\n{sql}\n</query>\n\n"
        f"<error>\n{error.strip() or '(no error text)'}\n</error>"
    )
    response = _ask(client, s, SQL_SYSTEM, prompt, SqlFix)
    fix: SqlFix = response.parsed_output
    fixed = fix.fixed_sql.strip().rstrip(";").strip()
    problem = check_select(fixed) if fixed else None
    return {
        "diagnosis": fix.diagnosis,
        "explanation": fix.explanation,
        "fixed_sql": fixed,
        "confidence": fix.confidence,
        "runnable": bool(fixed) and problem is None,
        "problem": problem,
        "model": response.model,
    }


class SqlWrite(BaseModel):
    """Claude's query for what a user described in words."""

    sql: str = Field(description="One complete DuckDB SELECT that answers the request. Empty when it can't be answered.")
    explanation: str = Field(description="What the query does, in one or two plain sentences, naming any assumption.")


SQL_WRITE_SYSTEM = """You are AI Assist, the assistant built into Prooflix, a data platform. \
You help in its SQL editor. The editor runs read-only DuckDB SQL over Parquet and \
Delta tables in a catalog. Only one SELECT statement (WITH ... SELECT is fine) runs \
at a time; there is no INSERT, UPDATE, DDL, COPY, ATTACH or file access.

A user describes in words what they want to find. You get their request, the catalog's \
tables with their columns and types, and the query in the editor, if any. Write one \
query that answers the request:
- Use only tables and columns that are in the catalog list, written as listed \
(qualified names such as schema.table, quoted with "" when needed). Prefer the most \
refined layer that has the data (gold, then silver, then bronze).
- Use DuckDB syntax and functions. Compare text case-insensitively unless told otherwise.
- When the request doesn't say how many rows, end with LIMIT 100 (not for a single \
aggregate row).
- When the request asks to change the query in the editor ("also filter…", "sort by…"), \
change that query; otherwise write a new one.
- If the request is ambiguous, pick the most likely meaning and say which you chose. If \
the catalog has no data for it, leave sql empty and say what is missing.
Write the explanation for a data analyst: short and plain, no preamble."""


def write_sql(s: Settings, request: str, tables: list[dict], current_sql: str = "") -> dict:
    """Ask Claude for one SELECT that does what the user described in words. Nothing is run here."""
    if not request.strip():
        raise AiAssistError("Describe what you want to find", 422)
    if len(request) > MAX_QUESTION or len(current_sql) > MAX_TEXT:
        raise AiAssistError("The description is too long to send (2,000 characters at most)", 413)
    client = _client(s)
    prompt = (
        f"<catalog>\n{_catalog_text(tables)}\n</catalog>\n\n"
        + (f"<editor_query>\n{current_sql.strip()}\n</editor_query>\n\n" if current_sql.strip() else "")
        + f"<request>\n{request.strip()}\n</request>"
    )
    response = _ask(client, s, SQL_WRITE_SYSTEM, prompt, SqlWrite)
    out: SqlWrite = response.parsed_output
    sql = out.sql.strip().rstrip(";").strip()
    problem = check_select(sql) if sql else None
    return {"sql": sql, "explanation": out.explanation, "runnable": bool(sql) and problem is None,
            "problem": problem, "model": response.model}


# ------------------------------------------------------------------ failed runs
class RunHelp(BaseModel):
    """Claude's answer about a failed pipeline run."""

    diagnosis: str = Field(description="What went wrong, in one to three plain sentences for the user.")
    failed_task: str = Field(description="The task where the failure started, as task (pipeline). Empty if unclear.")
    steps: list[str] = Field(description="What the user should do to fix it, in order; short imperative sentences.")
    confidence: Literal["high", "medium", "low"]


RUN_SYSTEM = """You are AI Assist, the assistant built into Prooflix, a data platform. \
Prooflix orchestrates pipelines: each pipeline is a DAG of tasks (Python functions in \
the workspace, shell commands, or sub-pipelines), and the data work runs in Spark, \
with Delta tables registered in Unity Catalog. A run can start sub-pipeline runs.

A pipeline run just failed. You get the run, its parameters, and for every task its \
status, error and the last lines it printed, including the runs of its sub-pipelines. \
Find where the failure started (later tasks are often only skipped because of it) and \
tell the user how to fix it:
- Separate the root cause from its consequences.
- Name concrete actions: a service to start, a setting or parameter to change, a \
file or task to fix. Say where in Prooflix to do it when you can tell (Pipelines, \
Workspace, System, Ingestion tabs). Don't invent settings, files or commands you can't \
see evidence for; when unsure, say what to check.
- If the cause can't be found from what you're given, say so and say what to look at next.
Write for a data engineer: short and plain, no preamble."""

MAX_LOG_LINES = 40  # last lines of each task's printout sent to Claude
MAX_LINE = 500  # characters per printed line
_SECRET = re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key)(\s*[=:]\s*)(\S+)")
_ANTHROPIC_KEY = re.compile(r"sk-ant-[A-Za-z0-9_-]+")


def _redact(text: str) -> str:
    """Hide values that look like secrets before anything is sent (task printouts can contain anything)."""
    return _ANTHROPIC_KEY.sub("sk-ant-********", _SECRET.sub(r"\1\2********", text))


def _run_text(node: dict, indent: str = "") -> list[str]:
    """A run tree (``RunStore.tree``) as plain text: the run, then each task, then its sub-run nested."""
    lines = [f"{indent}Run {node['id']} of pipeline {node['pipeline']}: {node['status']}"]
    if node.get("parameters"):
        lines.append(f"{indent}  parameters: {json.dumps(node['parameters'], default=str)}")
    if node.get("error"):
        lines.append(f"{indent}  error: {node['error']}")
    children = {c["id"]: c for c in node.get("children", []) if c}
    for key, task in node.get("tasks", {}).items():
        head = f"{indent}  - task {key} ({task['type']}): {task['status']}"
        if task.get("max_attempts", 1) > 1:
            head += f", attempt {task.get('attempt')} of {task['max_attempts']}"
        if task.get("depends_on"):
            head += f", after {', '.join(task['depends_on'])}"
        lines.append(head)
        if task.get("error"):
            lines.append(f"{indent}      error: {task['error']}")
        printed = task.get("logs") or []
        if printed:
            lines.append(f"{indent}      printed (last {min(len(printed), MAX_LOG_LINES)} of {len(printed)} lines):")
            lines += [f"{indent}        {line[:MAX_LINE]}" for line in printed[-MAX_LOG_LINES:]]
        child = children.get(task.get("child_run_id") or "")
        if child:
            lines += _run_text(child, indent + "      ")
    return lines


def _failed_run_text(tree: dict) -> str:
    """The failed run as text for Claude, secrets masked and cut to MAX_TEXT; 409 if it didn't fail."""
    if tree.get("status") != "FAILED":
        raise AiAssistError("Only a failed run can be looked at", 409)
    text = _redact("\n".join(_run_text(tree)))
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + "\n(cut off: the run is too long to send in full)"
    return text


def explain_run(s: Settings, tree: dict) -> dict:
    """Ask Claude why the run failed and what to do about it. Nothing is changed or re-run here."""
    text = _failed_run_text(tree)
    client = _client(s)
    response = _ask(client, s, RUN_SYSTEM, f"<run>\n{text}\n</run>", RunHelp)
    help_: RunHelp = response.parsed_output
    return {
        "diagnosis": help_.diagnosis,
        "failed_task": help_.failed_task,
        "steps": [step for step in help_.steps if step.strip()],
        "confidence": help_.confidence,
        "model": response.model,
    }


# ------------------------------------------------------------------ follow-up questions on a failed run
class RunReply(BaseModel):
    """Claude's answer to a follow-up question about a failed run."""

    answer: str = Field(description="The answer, short and plain; numbered steps when the user should do something.")


RUN_FOLLOW_UP_SYSTEM = (
    RUN_SYSTEM
    + """

Answer the user's questions about this run (you may have explained the failure \
already): what an error means, how to do one of the steps, what to check next. Use \
only the run and the conversation; say so when they don't tell. You can't change \
anything or run anything yourself: tell the user what to do. Stay on this run, \
Prooflix and the data work it does; politely decline anything else."""
)

MAX_QUESTION = 2_000  # characters in one question
MAX_TURNS = 20  # earlier questions and answers kept in a conversation


def _explanation_text(explanation: dict) -> str:
    """The first explanation as the assistant said it, for the conversation's history."""
    steps = [str(x) for x in explanation.get("steps") or [] if str(x).strip()]
    lines = [str(explanation.get("diagnosis") or "").strip()]
    if explanation.get("failed_task"):
        lines.append(f"Started in {explanation['failed_task']}.")
    if steps:
        lines.append("How to fix it:\n" + "\n".join(f"{i}. {step}" for i, step in enumerate(steps, 1)))
    return "\n\n".join(line for line in lines if line) or "(no explanation)"


def ask_about_run(s: Settings, tree: dict, explanation: dict | None, turns: list[dict], question: str) -> dict:
    """Answer a question about a failed run. The run is sent again (masked, as in
    explain_run), then the explanation when there is one and the earlier questions and
    answers, which come from the browser and are only ever shown back to the same user.
    Nothing is changed or re-run here."""
    question = question.strip()
    if not question:
        raise AiAssistError("Type a question first", 422)
    if len(question) > MAX_QUESTION:
        raise AiAssistError(f"The question is too long ({MAX_QUESTION:,} characters at most)", 413)
    turns = turns[-MAX_TURNS:]
    earlier = sum(len(t.get("question", "")) + len(t.get("answer", "")) for t in turns)
    if earlier > MAX_TEXT:
        raise AiAssistError("The conversation is too long; reload the page to start a new one", 413)
    text = _failed_run_text(tree)
    messages: list[dict] = [{"role": "user", "content": f"<run>\n{text}\n</run>"}]
    if explanation:
        messages.append({"role": "assistant", "content": _explanation_text(explanation)})
    for t in turns:
        messages.append({"role": "user", "content": _redact(t.get("question", ""))})
        messages.append({"role": "assistant", "content": t.get("answer", "") or "(no answer)"})
    messages.append({"role": "user", "content": _redact(question)})
    # without an explanation the run and the first question are one user message (roles alternate)
    merged: list[dict] = []
    for m in messages:
        if merged and merged[-1]["role"] == m["role"]:
            merged[-1] = {"role": m["role"], "content": merged[-1]["content"] + "\n\n" + m["content"]}
        else:
            merged.append(m)
    client = _client(s)
    response = _ask(client, s, RUN_FOLLOW_UP_SYSTEM, merged[-1]["content"], RunReply, history=merged[:-1])
    reply: RunReply = response.parsed_output
    return {"answer": reply.answer.strip(), "model": response.model}


# ------------------------------------------------------------------ general questions, from any screen
GENERAL_BASE = """You are AI Assist, the assistant built into Prooflix, a data platform. \
Prooflix orchestrates pipelines (DAGs of Python, shell and sub-pipeline tasks) whose data \
work runs in Spark, writing Delta tables registered in Unity Catalog (catalog = tenant, \
schemas bronze, silver, gold). Its screens: Pipelines (pipelines, runs, Run with \
parameters), Ingestion (jobs copying source databases into bronze), Workspace (the \
project files), SQL Editor (read-only DuckDB SQL over the data lake), Catalog (catalogs, \
schemas and tables; import, download, drop), Exports (copies gold tables to PostgreSQL, \
MySQL, SQL Server, Oracle or ClickHouse, by hand or on a schedule), \
Alerts, System (server parameters), Users and AI Assist (admins).

The user asks from one of these screens; you get which one and, when the screen shows \
an error, its text. Answer questions about using Prooflix, about that error, and about \
the data engineering it does (SQL, Spark, Delta, Unity Catalog). You can't see their \
data or files and can't change or run anything: tell the user what to do and where. \
Don't invent settings, screens or commands you have no evidence for; when unsure, say \
what to check. Politely decline unrelated requests. Write short and plain, no preamble."""

GENERAL_SYSTEM = GENERAL_BASE + """

When the user asks to go to a screen, or the answer sends them to one, set open_screen: \
Prooflix shows a button that opens it, so say "Use the button below" rather than \
describing the menu. Set can_fix only when there is a problem a setting might fix: \
Prooflix then offers to propose setting changes."""

MAX_PAGE = 200  # characters naming the screen


class GeneralReply(BaseModel):
    """Claude's answer to a question asked from any screen."""

    answer: str = Field(description="The answer, short and plain; numbered steps when the user should do something.")
    can_fix: bool = Field(description=(
        "True only when the user has a problem (an error, something not working) that changing one of the "
        "server's settings in the System tab might fix. False for questions, explanations and navigation."))
    open_screen: Literal["none", "pipelines", "ingestion", "workspace", "sql", "catalog", "alerts",
                         "system", "users", "ai-assist"] = Field(description=(
        "The screen to offer a button to, when the user asks to go to one or the answer sends them there; "
        "otherwise none."))


def ask_general(s: Settings, page: str, error: str, turns: list[dict], question: str) -> dict:
    """Answer a question asked from the AI Assist panel of any screen: the screen's name,
    the error it shows (if any), the earlier questions and answers (from the browser,
    shown back only to the same user) and the question, secret-looking values masked.
    Nothing is changed or run here."""
    question = question.strip()
    if not question:
        raise AiAssistError("Type a question first", 422)
    if len(question) > MAX_QUESTION:
        raise AiAssistError(f"The question is too long ({MAX_QUESTION:,} characters at most)", 413)
    if len(error) > MAX_TEXT:
        raise AiAssistError("The error is too long to send (100,000 characters at most)", 413)
    turns = turns[-MAX_TURNS:]
    if sum(len(t.get("question", "")) + len(t.get("answer", "")) for t in turns) > MAX_TEXT:
        raise AiAssistError("The conversation is too long; reload the page to start a new one", 413)
    context = f"<screen>{page.strip()[:MAX_PAGE] or 'unknown'}</screen>"
    if error.strip():
        context += f"\n<error_on_screen>\n{_redact(error.strip())}\n</error_on_screen>"
    messages: list[dict] = []
    for i, t in enumerate(turns):
        q = _redact(t.get("question", ""))
        messages.append({"role": "user", "content": f"{context}\n\n{q}" if i == 0 else q})
        messages.append({"role": "assistant", "content": t.get("answer", "") or "(no answer)"})
    prompt = _redact(question) if turns else f"{context}\n\n{_redact(question)}"
    if turns:  # the screen may have changed since the first question: say where the user is now
        prompt = f"{context}\n\n{prompt}"
    client = _client(s)
    response = _ask(client, s, GENERAL_SYSTEM, prompt, GeneralReply, history=messages)
    reply: GeneralReply = response.parsed_output
    return {
        "answer": reply.answer.strip(),
        "can_fix": reply.can_fix,
        "open_screen": "" if reply.open_screen == "none" else reply.open_screen,
        "model": response.model,
    }


# ------------------------------------------------------------------ proposed fixes for a failed run
class FileChange(BaseModel):
    path: str = Field(description="One of the given files' paths, exactly as given.")
    reason: str = Field(description="Why this file changes, in one short sentence.")
    content: str = Field(description="The complete new content of the file, not a diff or an excerpt.")


class RunFix(BaseModel):
    """Claude's proposed changes to the workspace files for a failed run."""

    summary: str = Field(description="What the fix does, or why no file change can fix it, in one to three sentences.")
    changes: list[FileChange] = Field(description="Files to change; empty when the fix is not in these files.")


RUN_FIX_SYSTEM = (
    RUN_SYSTEM
    + """

Now the user asked you to fix it. You also get the workspace files behind the run: \
the pipelines' YAML and the Python files their tasks call. Propose the smallest \
change to these files that fixes the root cause:
- Change only the files you are given, by their exact path; give each changed file's \
complete new content, keeping everything else (comments, formatting) as it is.
- Don't change behaviour you weren't asked about, don't add features, don't weaken \
checks to hide an error unless the error is the check's purpose and the user clearly \
wants it gone.
- When the cause is outside these files (a service that is down, a setting, missing \
data), change nothing and say in the summary what the user has to do.
The user reviews every change before it is saved; nothing runs until they run it."""
)

MAX_FIX_FILE = 100_000  # characters per file sent for a fix
MAX_FIX_FILES = 20


def fix_files(ws, tree: dict) -> dict[str, str]:
    """The workspace files behind a run: each pipeline's YAML in the run tree and the
    Python files its python tasks call, as {path relative to the workspace: content}.
    Files that look like they hold secrets, are not text or are too big are left out."""
    pipelines: list[str] = []

    def walk(node: dict) -> None:
        if node and node.get("pipeline") and node["pipeline"] not in pipelines:
            pipelines.append(node["pipeline"])
        for child in node.get("children", []) or []:
            if child:
                walk(child)

    walk(tree)
    paths: list = []
    for pid in pipelines:
        path = ws.path_for(pid)
        if path is None:
            continue
        paths.append(path)
        try:
            spec = ws.load(pid).spec
        except Exception:  # an invalid pipeline still sends its YAML
            spec = None
        for task in getattr(spec, "tasks", []) or []:
            if getattr(task, "type", None) != "python":
                continue
            module = task.entrypoint.split(":", 1)[0].replace(".", "/")
            src = ws.src_dir_for(pid)
            for candidate in (src / f"{module}.py", src / module / "__init__.py"):
                if candidate.is_file():
                    paths.append(candidate)
                    break
    out: dict[str, str] = {}
    root = ws.root.resolve()
    for path in paths:
        resolved = path.resolve()
        if not resolved.is_relative_to(root) or len(out) >= MAX_FIX_FILES:
            continue
        rel = resolved.relative_to(root).as_posix()
        if rel in out:
            continue
        try:
            text = resolved.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        # never send a file with what looks like a secret: masking it would break the file when saved back
        if len(text) > MAX_FIX_FILE or "\0" in text or _redact(text) != text:
            continue
        out[rel] = text
    return out


def propose_run_fix(s: Settings, tree: dict, explanation: dict | None, files: dict[str, str]) -> dict:
    """Ask Claude for changes to the run's workspace files that fix it. Returns the
    changes for the user to review; nothing is saved or run here."""
    text = _failed_run_text(tree)
    if not files:
        raise AiAssistError("There are no workspace files behind this run that AI Assist can change", 422)
    parts = [f"<run>\n{text}\n</run>"]
    if explanation:
        parts.append(f"<explanation>\n{_explanation_text(explanation)}\n</explanation>")
    for path, content in files.items():
        parts.append(f'<file path="{path}">\n{content}\n</file>')
    client = _client(s)
    response = _ask(client, s, RUN_FIX_SYSTEM, "\n\n".join(parts), RunFix)
    fix: RunFix = response.parsed_output
    changes = []
    for c in fix.changes:
        if c.path not in files or c.content == files[c.path] or any(x["path"] == c.path for x in changes):
            continue  # only the files sent, once each, and only real changes
        content = c.content if c.content.endswith("\n") or not files[c.path].endswith("\n") else c.content + "\n"
        changes.append({"path": c.path, "reason": c.reason.strip(), "before": files[c.path], "after": content})
    return {"summary": fix.summary.strip(), "changes": changes, "model": response.model}


# ------------------------------------------------------------------ proposed setting changes, from any screen
class SettingChange(BaseModel):
    name: str = Field(description="One of the given parameters' names, exactly as given.")
    value: str = Field(description="The new value; an empty string removes the saved value (back to the default).")
    reason: str = Field(description="Why this setting changes, in one short sentence.")


class SettingsFix(BaseModel):
    """Claude's proposed fix from any screen: setting changes and the steps the user does by hand."""

    summary: str = Field(description="What the fix does, in one to three sentences.")
    changes: list[SettingChange] = Field(description="Settings to change; empty when no setting fixes it.")
    steps: list[str] = Field(description="What the user has to do by hand (start a service, ...); short imperative.")


SETTINGS_FIX_SYSTEM = (
    GENERAL_BASE
    + """

Now the user asked you to fix the problem. You get the server's settings (the System \
tab's parameters, without secrets): name, current value, default and what each does. \
Propose the smallest fix:
- Change a setting only when the error shows it is wrong (a wrong URL, folder or \
port); give the exact new value. Never guess values you have no evidence for.
- Everything you can't change (a service that is down, a password, data) goes in \
steps, as concrete actions the user takes.
The user reviews every change before it is saved, then restarts the server."""
)


def propose_settings_fix(s: Settings, page: str, error: str, turns: list[dict], params: list[dict]) -> dict:
    """Ask Claude for setting changes (and manual steps) that fix the problem shown on a screen.
    Only editable, non-secret parameters are sent and may change; nothing is saved here."""
    usable = {p["name"]: p for p in params if p.get("editable") and p.get("kind") != "secret"}
    if not error.strip() and not turns:
        raise AiAssistError("There is nothing to fix yet: ask a question or open a screen that shows an error", 422)
    if len(error) > MAX_TEXT:
        raise AiAssistError("The error is too long to send (100,000 characters at most)", 413)
    turns = turns[-MAX_TURNS:]
    lines = [f"<screen>{page.strip()[:MAX_PAGE] or 'unknown'}</screen>"]
    if error.strip():
        lines.append(f"<error_on_screen>\n{_redact(error.strip())}\n</error_on_screen>")
    for t in turns:
        lines.append(f"<question>{_redact(t.get('question', ''))}</question>\n<answer>{t.get('answer', '')}</answer>")
    rows = [
        f"- {p['name']} = {_redact(p.get('value') or '') or '(not set)'} (default {p.get('default') or 'none'}): "
        f"{p.get('description', '')}"
        for p in usable.values()
    ]
    lines.append("<settings>\n" + "\n".join(rows) + "\n</settings>")
    client = _client(s)
    response = _ask(client, s, SETTINGS_FIX_SYSTEM, "\n\n".join(lines), SettingsFix)
    fix: SettingsFix = response.parsed_output
    changes = []
    for c in fix.changes:
        p = usable.get(c.name)
        value = c.value.strip()
        if p is None or value == (p.get("saved") or p.get("value") or "") or any(x["name"] == c.name for x in changes):
            continue  # only the settings sent, once each, and only real changes
        changes.append({"name": c.name, "current": p.get("value"), "value": value, "reason": c.reason.strip(),
                        "live": bool(p.get("live"))})
    return {
        "summary": fix.summary.strip(),
        "changes": changes,
        "steps": [x.strip() for x in fix.steps if x.strip()],
        "model": response.model,
    }
