from __future__ import annotations

import asyncio
import base64
import contextvars
import functools
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import socket
import sys
import threading
import time
import traceback
import uuid
import xml.etree.ElementTree as ET
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
from weakref import WeakValueDictionary

import anyio
import httpx
import uvicorn
from uvicorn.main import STARTUP_FAILURE
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.cloud import storage
from mcp.server.apps import Apps, ResourceCsp
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, Icon, ImageContent, TextContent, ToolAnnotations
from opentelemetry import context as trace_context
from opentelemetry import trace
from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import NonRecordingSpan, SpanContext, StatusCode, TraceFlags
from pydantic import BaseModel, ConfigDict
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from engine import correct, draft, from_notes, pictures, read_ahead, read_homr, verovio_workers
from engine import read_pdf as pdf_reader
from engine import check_analysis, midi_score, output_checks, page_key, page_pictures, picture_check
from engine import jobs, reduce
from engine.annotate import AnnotationError
from engine.performance import unclear_tempos
from engine.annotations import AnnotationList, view_named
from engine.errors import LabelsDoNotFit, MarksOnACleanCopy, NoMarkOnThePage, NothingToDraw, UserError
from engine.file_kind import PICTURES, kind_of
from engine.file_numbers import UnreadableNumbers
from engine.jobs import CARD_PAGES, fits_an_id, id_for, score_and_part
from server import careful_pages
from server.measuring import Busy, Measuring
from engine.render import ScoreError, TooManyStaffLines, parse_measures, read_by_homr, require_notes, xml_text
from engine.score import Measure, ScoreIndex, read_key
from engine.verovio_workers import add_to_the_call, current_call
from kit import note_rules
from server import IMPORTS_BEGUN, SERVER_FILES

PORT = int(os.environ.get("PORT", "8080"))
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", f"http://localhost:{PORT}").rstrip("/")
BUCKET = os.environ.get("BUCKET")
MOST_MEGABYTES = 25
MAX_SCORE_BYTES = MOST_MEGABYTES * 1024 * 1024
DOWNLOAD_SECONDS = 30
MAX_REDIRECTS = 5
RATING_AFTER_ANALYSES = 3
DAYS_BETWEEN_FEEDBACK_QUESTIONS = 30
PERSON_SCORE_LIMIT = int(os.environ.get("PERSON_SCORE_LIMIT", "10"))
FREE_UNREAD_FILES = 5
DAILY_LIMITS = {"score": 100, "draft": 300, "render": 200, "pdf_page": 75} | json.loads(os.environ.get("DAILY_LIMITS", "{}"))
CARD_URI = "ui://sheet-music-analysis/card-v3.html"
PDF_CARD_URI = "ui://sheet-music-analysis/pdf-card-v4.html"
HELD_CARD_URIS = {"ui://sheet-music-analysis/card-v2.html": ("Analysis card", "card-v2.html"),
                  "ui://sheet-music-analysis/pdf-card-v2.html": ("PDF reading card", "card-v2.html"),
                  "ui://sheet-music-analysis/pdf-card-v3.html": ("PDF reading card", "pdf-card-v3.html")}
PLAYER_URI = "ui://sheet-music-analysis/player-v3.html"
UPLOAD_CARD_URI = "ui://sheet-music-analysis/upload-card-v1.html"
OWN_TEST_CARD = b"ours"
CONNECTOR_URL = os.environ.get("CONNECTOR_URL", "https://mcp.sheetmusicanalysis.com/mcp")
PROXY_KEYS = [key.encode() for key in (os.environ.get("PROXY_KEY"), os.environ.get("PROXY_KEY_PREVIOUS")) if key]
REFUSED_BODY_SECONDS = 3
OWN_ADDRESS = os.environ.get("OWN_ADDRESS", "").rstrip("/")
HOMR_READS_SCANS = os.environ.get("SCAN_READER") == "homr"
ASKS_FOR_FEEDBACK = os.environ.get("ASK_FOR_FEEDBACK") == "yes"
SOURCE = os.environ.get("SOURCE", "https://github.com/Vedat-Ozkan/sheet-music-analysis")
CLAUDE_UI_DOMAIN = hashlib.sha256(CONNECTOR_URL.encode()).hexdigest()[:32] + ".claudemcpcontent.com"
HERE = Path(__file__).parent

def read_only(title: str) -> ToolAnnotations:
    return ToolAnnotations(title=title, read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def stores(title: str, open_world: bool = False, again: bool = False) -> ToolAnnotations:
    return ToolAnnotations(title=title, read_only_hint=False, destructive_hint=False, idempotent_hint=again, open_world_hint=open_world)


class LocalStore:
    def __init__(self, folder: Path):
        self.folder = folder
        self.writing = threading.RLock()

    def put(self, key: str, data: bytes) -> None:
        path = self.folder / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get(self, key: str) -> bytes | None:
        path = self.folder / key
        return path.read_bytes() if path.is_file() else None

    def exists(self, key: str) -> bool:
        return (self.folder / key).is_file()

    def delete(self, key: str) -> None:
        (self.folder / key).unlink(missing_ok=True)

    def get_versioned(self, key: str) -> tuple[bytes | None, int]:
        path = self.folder / key
        with self.writing:
            return (path.read_bytes(), path.stat().st_mtime_ns) if path.is_file() else (None, 0)

    def put_if(self, key: str, data: bytes, version: int) -> bool:
        with self.writing:
            if self.get_versioned(key)[1] != version:
                return False
            self.put(key, data)
            return True

    def add(self, key: str, data: bytes) -> None:
        path = self.folder / key
        path.parent.mkdir(parents=True, exist_ok=True)
        draft_path = path.with_name(f"{path.name}.{secrets.token_hex(8)}")
        draft_path.write_bytes(data)
        try:
            os.link(draft_path, path)
        except FileExistsError:
            pass
        finally:
            draft_path.unlink()


class BucketStore:

    def __init__(self, name: str):
        self.bucket = storage.Client().bucket(name)

    def put(self, key: str, data: bytes) -> None:
        self.bucket.blob(key).upload_from_string(data)

    def get(self, key: str) -> bytes | None:
        try:
            return self.bucket.blob(key).download_as_bytes()
        except NotFound:
            return None

    def exists(self, key: str) -> bool:
        return self.bucket.blob(key).exists()

    def delete(self, key: str) -> None:
        try:
            self.bucket.blob(key).delete()
        except NotFound:
            pass

    def get_versioned(self, key: str) -> tuple[bytes | None, int]:
        blob = self.bucket.get_blob(key)
        if blob is None:
            return None, 0
        try:
            return blob.download_as_bytes(if_generation_match=blob.generation), blob.generation
        except (NotFound, PreconditionFailed):
            return self.get_versioned(key)

    def put_if(self, key: str, data: bytes, version: int) -> bool:
        try:
            self.bucket.blob(key).upload_from_string(data, if_generation_match=version)
            return True
        except PreconditionFailed:
            return False

    def add(self, key: str, data: bytes) -> None:
        try:
            self.bucket.blob(key).upload_from_string(data, if_generation_match=0)
        except PreconditionFailed:
            pass


store = BucketStore(BUCKET) if BUCKET else LocalStore(Path(os.environ.get("DATA_DIR", "out/server")))
counter_lock = asyncio.Lock()
pdf_lock = asyncio.Lock()
heavy_work = asyncio.Lock()
midi_work = asyncio.Lock()
TURN_WAIT = 60
DRAWING_WAIT = 60


async def in_turn(job, *args):
    if job not in [getattr(jobs, name) for name in jobs.__all__]:
        raise ValueError(f"{job.__name__} is not a job of engine/jobs.py")
    await anyio.to_thread.run_sync(verovio_workers.claim)
    return await anyio.to_thread.run_sync(verovio_workers.run, job, *args, abandon_on_cancel=True)


async def alone(turns: asyncio.Lock, function, *args):
    try:
        with anyio.fail_after(TURN_WAIT):
            await turns.acquire()
    except TimeoutError as error:
        raise verovio_workers.WorkersBusy(f"no turn came within {TURN_WAIT} s") from error
    try:
        return await anyio.to_thread.run_sync(function, *args)
    finally:
        turns.release()


@asynccontextmanager
async def verovio_request(wait: float):
    request = verovio_workers.Request(wait)
    token = verovio_workers.current.set(request)
    try:
        yield
    finally:
        verovio_workers.current.reset(token)
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(request.release)


def platform(ctx: Context | None) -> str:
    try:
        headers = ctx.headers if ctx else None
    except Exception:
        headers = None
    return client_of(headers)


def for_product(texts: dict[str, str], source: str) -> str:
    return texts["claude" if source == "claude" else "other"]


pseudonym_key: bytes | None = None
months_recorded: set[str] = set()


def pseudonym(value: str) -> str:
    global pseudonym_key
    if pseudonym_key is None:
        store.add("pseudonym-key", secrets.token_bytes(32))
        pseudonym_key = store.get("pseudonym-key")
        if not pseudonym_key:
            raise ValueError("no pseudonym key")
    return hmac.new(pseudonym_key, value.encode(), hashlib.sha256).hexdigest()[:16]


CLAUDE_BROWSER = "claude-"


def user_code(subject: str, product: str = "") -> str:
    code = product + pseudonym(subject)
    month_record = f"users/{code}/{datetime.now(timezone.utc):%Y-%m}"
    if month_record not in months_recorded:
        store.add(month_record, b"")
        months_recorded.add(month_record)
    return code


def client_of(headers) -> str:
    agent = (dict(headers or {}).get("user-agent") or "").lower()
    return "claude" if "claude" in agent else "chatgpt" if "openai" in agent else "other"


def chatgpt_route(headers, meta: dict) -> str | None:
    if client_of(headers) != "chatgpt":
        return None
    agent = (dict(headers or {}).get("user-agent") or "").lower()
    client = str((meta.get("io.modelcontextprotocol/clientInfo") or {}).get("name", "")).lower()
    if "codex" in agent or "codex" in client or "callId" in meta:
        return "agent"
    return "ordinary" if "openai/userAgent" in meta else "unknown"


def request_parts(ctx: Context | None) -> tuple[dict | None, dict]:
    try:
        headers = ctx.headers
    except Exception:
        headers = None
    try:
        meta = dict(ctx.request_context.meta or {})
    except Exception:
        meta = {}
    return headers, meta


PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT", "sheet-music-analysis")
STARTED = time.monotonic()
SEVERITY = {"ok": "INFO", "degraded": "ERROR", "user_error": "WARNING", "limit": "WARNING", "busy": "WARNING", "server_error": "ERROR", "cancelled": "WARNING"}
current_chat: contextvars.ContextVar[str | None] = contextvars.ContextVar("current_chat", default=None)
own_ui_domain_name: contextvars.ContextVar[str | None] = contextvars.ContextVar("own_ui_domain_name", default=None)
calls_served = 0


def write_line(entry: dict) -> None:
    print(json.dumps(entry), file=sys.stdout, flush=True)


class FileRefused(ScoreError):
    def __init__(self, message: str, kind: str, size: int):
        super().__init__(message)
        self.kind, self.size = kind, size


def logged(error: Exception) -> dict:
    if isinstance(error, FileRefused):
        return {"error": "FileRefused", "reason": str(error), "file_kind": error.kind, "file_bytes": error.size,
                **({"cause": str(error.__cause__)} if error.__cause__ else {})}
    return {"error": type(error).__name__, **({"reason": str(error)} if type(error) is ScoreError else {}),
            **({"kind": error.kind} if isinstance(error, correct.CorrectionError) else {})}


def log(event: str, **details) -> None:
    call = current_call.get()
    if call is None:
        write_line({"event": event, **details})
        return
    call["event"] = event
    call.update(details)
    if details.get("outcome") == "server_error":
        call["stack_trace"] = traceback.format_exc()


tracer = trace.get_tracer("sheet-music-analysis")


def remote_parent(headers: dict[str, str]) -> SpanContext:
    trace_hex, span = uuid.uuid4().hex, 0
    if match := re.fullmatch(r"[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}", headers.get("traceparent", "")):
        trace_hex, span = match[1], int(match[2], 16)
    elif match := re.match(r"([0-9a-f]{32})(?:/(\d{1,20}))?", headers.get("x-cloud-trace-context", "")):
        trace_hex, span = match[1], int(match[2] or 0) % 2**64
    return SpanContext(int(trace_hex, 16), span or secrets.randbits(63) + 1, is_remote=True,
                       trace_flags=TraceFlags(TraceFlags.SAMPLED))


def traced(app):
    async def with_trace(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)
        headers = {name.decode("latin-1"): value.decode("latin-1") for name, value in scope["headers"]}
        token = trace_context.attach(trace.set_span_in_context(NonRecordingSpan(remote_parent(headers))))
        try:
            await app(scope, receive, send)
        finally:
            trace_context.detach(token)

    return with_trace


ANSWERED_HERE = (b"x-answered-by", b"sheet-music-analysis")


def marked_as_ours(app):
    async def marking(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)

        async def marked(message):
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), ANSWERED_HERE]
            await send(message)

        await app(scope, receive, marked)

    return marking


def only_through_the_proxy(app):
    refusal = Response(f"This address is not public; use {CONNECTOR_URL}", status_code=403)

    async def checking_the_key(scope, receive, send):
        if PROXY_KEYS and scope["type"] == "http" and scope["path"] != "/health":
            sent = dict(scope["headers"]).get(b"x-proxy-key", b"")
            if not any([hmac.compare_digest(sent, key) for key in PROXY_KEYS]):
                with anyio.move_on_after(REFUSED_BODY_SECONDS):
                    while (await receive()).get("more_body"):
                        pass
                return await refusal(scope, receive, send)
        return await app(scope, receive, send)

    return checking_the_key


def own_tests_known(app):
    async def knowing(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)
        sent = dict(scope["headers"])
        name = sent.get(b"x-own-ui-domain", b"").decode("latin-1")
        ours = bool(PROXY_KEYS) and sent.get(b"x-own-test") == b"1" and re.fullmatch(r"[0-9a-f]{32}", name) is not None
        token = own_ui_domain_name.set(name if ours else None)
        try:
            await app(scope, receive, send)
        finally:
            own_ui_domain_name.reset(token)

    return knowing


def ours() -> dict:
    return {"ours": True} if own_ui_domain_name.get() else {}


def without_event_stream(app):
    refusal = Response("This server sends no event stream; use POST.", status_code=405, headers={"Allow": "POST"})

    async def refusing_get(scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "GET" and scope["path"] == "/mcp":
            return await refusal(scope, receive, send)
        return await app(scope, receive, send)

    return refusing_get


@contextmanager
def stage(name: str):
    started = time.perf_counter()
    try:
        with tracer.start_as_current_span(name, record_exception=False, set_status_on_exception=False) as span:
            try:
                yield
            except Exception as error:
                span.set_status(StatusCode.ERROR, type(error).__name__)
                raise
    finally:
        draft.add_timing(name, time.perf_counter() - started)


def flush_traces() -> None:
    provider = trace.get_tracer_provider()
    if hasattr(provider, "force_flush"):
        provider.force_flush(5000)


def observed(fn):
    tool = fn.__name__

    @functools.wraps(fn)
    async def wrapper(ctx: Context, *args, **kwargs):
        global calls_served
        headers, meta = request_parts(ctx)
        span = tracer.start_span(tool)
        request_id = f"{span.get_span_context().trace_id:032x}"
        call = {"event": tool, "tool": tool, "platform": client_of(headers), "request_id": request_id,
                "logging.googleapis.com/trace": f"projects/{PROJECT}/traces/{request_id}",
                "logging.googleapis.com/spanId": f"{span.get_span_context().span_id:016x}",
                "cold": calls_served == 0, "uptime_s": round(time.monotonic() - STARTED),
                "meta_keys": sorted(meta), "header_names": sorted(dict(headers or {})), "reference": secrets.token_hex(4)}
        if route := chatgpt_route(headers, meta):
            call["route"] = route
        call.update(ours())
        chat = None
        if subject := meta.get("openai/subject"):
            try:
                call["user"] = await anyio.to_thread.run_sync(user_code, str(subject))
                if session := meta.get("openai/session"):
                    chat = await anyio.to_thread.run_sync(pseudonym, f"{subject}/{session}")
            except Exception as error:
                call["user_code_error"] = f"{type(error).__name__}: {error}"
        calls_served += 1
        timings = {}
        call_token, chat_token, timings_token = current_call.set(call), current_chat.set(chat), draft.timings.set(timings)
        started = time.perf_counter()
        result, stopped_as_it_loaded = None, False
        try:
            with trace.use_span(span, end_on_exit=False, record_exception=False, set_status_on_exception=False):
                async with verovio_request(DRAWING_WAIT):
                    result = await fn(ctx, *args, **kwargs)
        except verovio_workers.WorkersBusy:
            call["busy"] = True
            result = busy(kept=not (kwargs.get("score_file") or kwargs.get("pdf_file")))
        except Exception as error:
            call["outcome"] = "server_error"
            call["stack_trace"] = traceback.format_exc()
            if isinstance(error, verovio_workers.VerovioFailed):
                call["verovio"] = error.reason
                stopped_as_it_loaded = error.crashed_in == "loadData"
        except BaseException:
            call["outcome"] = "cancelled"
            raise
        finally:
            current_call.reset(call_token)
            current_chat.reset(chat_token)
            draft.timings.reset(timings_token)
            timings["total"] = round((time.perf_counter() - started) * 1000)
            outcome = call.pop("outcome", None) or (
                "limit" if call["event"] == "limit" else "busy" if call.get("busy")
                else "user_error" if result is not None and result.is_error else "ok")
            span.set_attributes({"outcome": outcome, "platform": call["platform"], "cold": call["cold"],
                                 **{f"timings_ms.{name}": value for name, value in timings.items()}})
            if outcome == "server_error":
                span.set_status(StatusCode.ERROR, call.get("error", ""))
            span.end()
            write_line({**call, "outcome": outcome, "severity": SEVERITY[outcome],
                        "message": f"{tool} {outcome}", "timings_ms": timings})
            with anyio.move_on_after(5):
                await anyio.to_thread.run_sync(flush_traces, abandon_on_cancel=True)
        return our_error(call["reference"], tool, call["platform"], stopped_as_it_loaded) if outcome == "server_error" else result

    return wrapper


async def take(kind: str, source: str, amount: int = 1) -> bool:
    return await count(f"usage/{today()}.json", kind, amount, DAILY_LIMITS[kind], f"{kind}:{source}")


async def room_left(kind: str) -> bool:
    used = json.loads(await anyio.to_thread.run_sync(store.get, f"usage/{today()}.json") or b"{}")
    return used.get(kind, 0) < DAILY_LIMITS[kind]


async def take_for(person: str | None, amount: int = 1) -> bool:
    return person is None or await count(f"limits/{today()}.json", person, amount, PERSON_SCORE_LIMIT)


async def take_score(person: str | None, source: str) -> str | None:
    if not await take_for(person):
        return "person"
    if not await take("score", source):
        await take_for(person, -1)
        return "shared"
    return None


async def give_back_score(person: str | None, source: str) -> None:
    await take_for(person, -1)
    await take("score", source, -1)


async def give_back_unread(person: str | None, source: str) -> None:
    if person is None or await count(f"limits/{today()}.json", f"unread:{person}", 1, FREE_UNREAD_FILES):
        await give_back_score(person, source)


def sent_key(person: str, data: bytes) -> str:
    return f"scores/sent-{pseudonym(f'{person}/{hashlib.sha256(data).hexdigest()}')}"


async def sent_before(person: str | None, data: bytes) -> str | None:
    kept = person and await anyio.to_thread.run_sync(store.get, sent_key(person, data))
    return kept.decode() if kept else None


async def remember_sent(person: str | None, data: bytes, code: str) -> None:
    if person:
        await anyio.to_thread.run_sync(store.put, sent_key(person, data), code.encode())


async def counted_score(score: bytes, person: str | None, source: str) -> tuple[str, str | None]:
    try:
        music = await in_turn(jobs.music, score) if person else b""
    except (UserError, verovio_workers.WorkersBusy):
        raise
    except Exception:
        digest = hashlib.sha256(score).hexdigest()
        current_call.get()["digest"] = digest
        await anyio.to_thread.run_sync(store.put, f"failed/{digest}", score)
        raise
    if not (code := await sent_before(person, music)):
        if refused := await take_score(person, source):
            return "", refused
        code = secrets.token_hex(8).upper()
        await remember_sent(person, music, code)
    await anyio.to_thread.run_sync(store.put, f"scores/{code}", score)
    return code, None


def caller() -> str | None:
    return (current_call.get() or {}).get("user")


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def with_reset(message: str) -> str:
    now = datetime.now(timezone.utc)
    midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), timezone.utc)
    hours = math.ceil((midnight - now) / timedelta(hours=1))
    return message.format(hours="less than an hour" if hours == 1 else f"about {hours} hours")


async def count(key: str, name: str, amount: int, limit: int, also: str | None = None) -> bool:
    with stage("counter"):
        async with counter_lock:
            while True:
                raw, version = await anyio.to_thread.run_sync(store.get_versioned, key)
                counts = json.loads(raw) if raw else {}
                if counts.get(name, 0) + amount > limit:
                    return False
                for field in filter(None, (name, also)):
                    counts[field] = counts.get(field, 0) + amount
                if await anyio.to_thread.run_sync(store.put_if, key, json.dumps(counts).encode(), version):
                    return True


OUR_ERROR_MESSAGE = (
    "Something went wrong on our side, not with the user's score or request (reference {reference}).\n"
    "Note for the user: \"Sorry, something went wrong on our side, not with your score. To tell us what happened or "
    "get help, email support@sheetmusicanalysis.com and mention reference {reference}; a link to this chat, made "
    "with the chat's Share button, helps us see what happened, as long as the chat holds no personal details. "
    "We read every message, and your feedback helps us fix it.\""
)
OUR_ERROR_FOR_CARD = "Something went wrong on our side, not with your score."
CANNOT_BE_DRAWN = (
    "This score could not be drawn: something in it stops the drawing, so the same call fails again (reference {reference}).\n"
    "Note for the user: \"I could not draw this score: something in it stops the drawing. If it comes from a music program, "
    "exporting it again as MusicXML may work, and so may another copy of the score. If not, email "
    "support@sheetmusicanalysis.com and mention reference {reference}.\""
)
CANNOT_BE_DRAWN_FOR_CARD = "This score could not be drawn: something in it stops the drawing."
UNREAD_PDF_FOR_CARD = (
    "The music in this PDF could not be read. If it has printed music, a PDF exported from notation software reads "
    "best, and a scan should be straight and sharp. A MusicXML file needs no reading at all."
)
FAILED_CALL = "This call failed and produced nothing, so there is no result to describe. "
UNREAD_PDF = "This call failed: no music was read, so there is no score_id and nothing to analyse. "
READING_SHOWN = "This is what I read from your score."
PHOTO_WARNING = " A reading from a photo often has mistakes, so the analysis may be wrong where the reading is."
CARD_SHOWS_PROBLEM = " The card shows the user this problem with a button that sends it to us."
FAILURES_IN_CARD = {"read_pdf", "render_analysis"}

UPLOAD_LIMIT_MESSAGE = "Today's limit of new scores has been reached; it resets in {hours}. Please try again then."
PERSON_LIMIT_MESSAGE = (
    f"The user has reached today's limit of {PERSON_SCORE_LIMIT} new scores per person; it resets in {{hours}}. "
    "The scores they already sent can still be analysed, and new ones can be sent again then."
)
UPLOAD_PERSON_MESSAGE = (f"You have reached today's limit of {PERSON_SCORE_LIMIT} new scores; it resets in {{hours}}. "
                         "Scores you already sent can still be analysed, and choosing one of them again does not count.")
LIMIT_MESSAGE = (
    "Sheet Music Analysis, a free service, has reached its daily limit for everyone; it resets in {hours}, "
    "so it can be used again then."
)
NEW_SCORES_LIMIT_MESSAGE = (
    "Sheet Music Analysis, a free service, has reached its daily limit of new scores for everyone; it resets in {hours}. "
    "Scores the user already sent can still be analysed."
)
PAGES_LIMIT_MESSAGE = (
    "Sheet Music Analysis, a free service, has reached its daily limit of PDF pages and photos for everyone; it resets in {hours}. "
    "A MusicXML or MIDI file can still be analysed, and so can scores the user already sent."
)
KEPT_UNTIL_THEN = " This file is kept, so it may not have to be attached again then."


def new_score_refused(limit: str) -> str:
    return with_reset({"person": PERSON_LIMIT_MESSAGE, "pages": PAGES_LIMIT_MESSAGE}.get(limit, NEW_SCORES_LIMIT_MESSAGE))

NOTES_FILES = "a MusicXML file (.mxl or .musicxml), a MIDI file (.mid)"
PICTURE_NAMES = " or ".join(", ".join(picture.name for picture in PICTURES.values()).rsplit(", ", 1))
FILES_TAKEN = (f"{NOTES_FILES}, a PDF of printed music or a photo of one printed page ({PICTURE_NAMES})"
               if HOMR_READS_SCANS else f"{NOTES_FILES} or a PDF of printed music")
PDF_OR_PHOTO = "a PDF or a photo" if HOMR_READS_SCANS else "a PDF"
ONE_PHOTO = "One photo is one page: several photos are not joined, so a piece of several pages needs one PDF. "
SCORE_INPUT_HELP = (
    "The score is given in one of two ways. score_file: a MusicXML or MIDI file the user attached to the chat. "
    "score_id: the id returned by an earlier draft_analysis, read_pdf or correct_bars. "
    "The tool takes a file or an id, not a file's contents."
)


class AttachedFile(BaseModel):
    """A chat attachment as ChatGPT passes it for parameters listed in openai/fileParams."""

    model_config = ConfigDict(extra="ignore")

    download_url: str
    file_id: str
    mime_type: str | None = None
    file_name: str | None = None


def is_public_https(url: str) -> bool:
    try:
        parsed = urlparse(url)
        return parsed.scheme == "https" and bool(parsed.hostname) and parsed.port in (None, 443)
    except ValueError:
        return False


def public_address(host: str) -> str | None:
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except (socket.gaierror, UnicodeError, ValueError):
        return None
    if not addresses or not all(ipaddress.ip_address(address).is_global for address in addresses):
        return None
    return min(addresses)


def in_brackets_if_ipv6(host: str) -> str:
    return f"[{host}]" if ":" in host else host


IMSLP_REFUSED = (
    "This is an IMSLP link. IMSLP asks each person to accept its copyright notice and, without a membership, to wait "
    "before a download starts, so this server does not download from IMSLP. What works: the user downloads the PDF in "
    "their own browser and sends that file here: in ChatGPT attached to the message, in Claude chosen in the card that "
    "choose_score shows. Where no card appears, a Google Drive or Dropbox link that anyone can open works too."
)
FOLDER_REFUSED = "This is a link to a folder; the link to the score file itself is needed."


def is_imslp(host: str) -> bool:
    labels = host.lower().split(".")
    return "imslp" in labels or any(label.startswith("petruccimusiclibrary") for label in labels)


def direct_link(url: str) -> str:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    query = parse_qs(parsed.query)
    if is_imslp(host):
        raise ScoreError(IMSLP_REFUSED)
    if host in ("drive.google.com", "docs.google.com"):
        if "/folders/" in parsed.path:
            raise ScoreError(FOLDER_REFUSED)
        match = re.search(r"/file/d/([\w-]+)", parsed.path)
        file_id = match[1] if match else query.get("id", [None])[0]
        if file_id:
            kept = {"export": "download", "id": file_id} | {key: query[key][0] for key in ("resourcekey",) if key in query}
            return f"https://drive.google.com/uc?{urlencode(kept)}"
    if host in ("dropbox.com", "www.dropbox.com"):
        if parsed.path.startswith(("/sh/", "/scl/fo/")):
            raise ScoreError(FOLDER_REFUSED)
        kept = {key: values[0] for key, values in query.items() if key not in ("dl", "raw")} | {"dl": "1"}
        return parsed._replace(query=urlencode(kept)).geturl()
    return parsed.geturl()


TOO_LARGE = f"This file is larger than {MOST_MEGABYTES} MB. Choose a smaller one."


def bytes_named(text: str | None) -> int:
    return int(text) if re.fullmatch(r"\d{1,15}", text or "", re.ASCII) else 0


async def within_limit(chunks, size: int) -> bytes:
    data = bytearray()
    async for chunk in chunks:
        data += chunk
        if max(size, len(data)) > MAX_SCORE_BYTES:
            raise FileRefused(TOO_LARGE, kind_of(bytes(data)), max(size, len(data)))
    return bytes(data)


async def download(url: str) -> bytes:
    try:
        with anyio.fail_after(DOWNLOAD_SECONDS):
            async with httpx.AsyncClient(timeout=20, limits=httpx.Limits(max_keepalive_connections=0)) as client:
                for _ in range(MAX_REDIRECTS + 1):
                    if is_imslp(urlparse(url).hostname or ""):
                        raise ScoreError(IMSLP_REFUSED)
                    parsed = urlparse(url)
                    address = await anyio.to_thread.run_sync(public_address, parsed.hostname) if is_public_https(url) else None
                    if address is None:
                        raise ScoreError("The file's link is not a public https URL")
                    port = f":{parsed.port}" if parsed.port else ""
                    checked = parsed._replace(netloc=in_brackets_if_ipv6(address) + port).geturl()
                    async with client.stream("GET", checked, headers={"Host": in_brackets_if_ipv6(parsed.hostname) + port},
                                             extensions={"sni_hostname": parsed.hostname}) as response:
                        if response.has_redirect_location:
                            url = urljoin(url, response.headers["location"])
                            continue
                        response.raise_for_status()
                        return await within_limit(response.aiter_bytes(), bytes_named(response.headers.get("content-length")))
    except TimeoutError as error:
        raise ScoreError(f"The file took longer than {DOWNLOAD_SECONDS} seconds to download") from error
    raise ScoreError("The file's link redirects too many times")


ATTACHMENT_ANSWERED = (
    "The attached file could not be downloaded from the chat (HTTP {status}). Attaching it again in a new message "
    "usually works."
)
ATTACHMENT_UNREACHABLE = ("The attached file could not be downloaded from the chat. The same call made once more may work; if it fails "
                          "too, attaching the file again in a new message usually works.")


async def download_attachment(url: str) -> bytes:
    try:
        return await download(url)
    except httpx.HTTPStatusError as error:
        log("download", host=urlparse(url).hostname, status=error.response.status_code)
        raise ScoreError(ATTACHMENT_ANSWERED.format(status=error.response.status_code)) from error
    except httpx.HTTPError as error:
        log("download", host=urlparse(url).hostname, download_error=type(error).__name__)
        raise ScoreError(ATTACHMENT_UNREACHABLE) from error


NOT_A_SCORE = f"This file cannot be read here. What works: {FILES_TAKEN}. Most music programs can export MusicXML."
EXPORT_IT = ("This is a {program} file, which only {program} can open. In {program}, choose File, then Export, then MusicXML, and use the "
             "file it saves.")
A_RECORDING = f"This is a recording. The analysis works from the sheet music, not from sound. What works: {FILES_TAKEN}."
OTHER_KINDS = {**{name.lower(): EXPORT_IT.format(program=name) for name in ("MuseScore", "Sibelius", "Finale", "Dorico")},
               "audio": A_RECORDING, "video": A_RECORDING}
PICTURES_NOT_READ = ("This is a picture, and pictures of sheet music cannot be read here yet. A PDF of the printed page works, and so does "
                     "a MusicXML file (.mxl or .musicxml).")
PICTURE_REFUSED = {
    pictures.TooManyPixels: "This picture is too large to open. The same picture saved as a JPEG, or a smaller one, works.",
    pictures.TooManyPages: f"This file holds more than {pictures.MOST_TIFF_PAGES} pages. A PDF of the same pages works.",
    pictures.TookTooLong: "Opening this picture took too long. A smaller picture of the same page may work.",
    pictures.PictureRefused: "This picture could not be opened; it may be damaged. The same picture saved again as a JPEG may work.",
}

MIDI_REFUSED = {
    midi_score.PlayedIn: ("This MIDI file was recorded by playing, not written note by note, so its bars and beats cannot be worked out. "
                          "A MusicXML file or a PDF of the score works; a music program that shows the music as notes can export one."),
    midi_score.NoNotes: "This MIDI file has no notes to show.",
    midi_score.NotMidi: "This MIDI file could not be read; it may be damaged. The same music exported again may work.",
    midi_score.TooLarge: (f"This MIDI file is too large to analyse in one go: the most is {midi_score.MAX_NOTES:,} notes, "
                          f"{midi_score.MAX_BARS:,} bars and {midi_score.MAX_STAVES} tracks. A file of just the movement or section works."),
}


@dataclass(frozen=True)
class Arrival:
    kind: str
    data: bytes

    @property
    def needs_reading(self) -> bool:
        return self.kind == "pdf" or self.kind in PICTURES


async def arrived(sent: bytes) -> Arrival:
    kind = kind_of(sent)
    if kind in PICTURES and HOMR_READS_SCANS:
        try:
            made = await alone(heavy_work, pictures.as_pdf, sent, kind)
        except pictures.PictureRefused as error:
            raise FileRefused(PICTURE_REFUSED[type(error)], kind, len(sent)) from error
        if len(made) > MAX_SCORE_BYTES:
            raise FileRefused(PICTURE_REFUSED[pictures.TooManyPixels], kind, len(sent))
        return Arrival(kind, made)
    if kind == "midi":
        try:
            return Arrival(kind, await alone(midi_work, midi_score.rebuild_apart, sent))
        except tuple(MIDI_REFUSED) as error:
            raise FileRefused(MIDI_REFUSED[type(error)], kind, len(sent)) from error
    if kind not in ("pdf", "musicxml"):
        raise FileRefused(PICTURES_NOT_READ if kind in PICTURES else OTHER_KINDS.get(kind, NOT_A_SCORE), kind, len(sent))
    return Arrival(kind, sent)


def fact_of_pdf(fact, data: bytes) -> bool:
    try:
        return fact(pdf_reader.open_pdf(data))
    except pdf_reader.ReadError:
        return False


def clean_id(score_id: str) -> str:
    return score_and_part(score_id)[0]


def bars_asked(measure_range: str, score_id: str | None, whole: bool = False) -> tuple[str, str] | None:
    if measure_range.strip().lower() == "whole":
        return None
    return parse_measures(measure_range) or (score_and_part(score_id)[1] if score_id and not whole else None)


READ_IT_FIRST = ("This file is {file}. Next, in this turn: read_pdf with the same file reads it and returns the score_id to use here.")
NO_SCORE_GIVEN = {
    "claude": "No score was provided. choose_score shows a card in which the user chooses their score file.",
    "other": "No score was provided. The user can attach " + FILES_TAKEN + " to the chat.",
}
LAST_SCORE = (" The score worked on last in this chat is still stored: score_id {score_id}. If the user means that piece, the tools take "
              "this id and no file has to be sent again.")
LAST_CORRECTION = " With the correction made to it, for after the user's yes to the redrawn bars, it is score_id {corrected}."


async def remember_last_score(score_id: str, corrected: str | None = None) -> None:
    if chat := current_chat.get():
        last = {"score_id": score_id, "corrected": corrected}
        await anyio.to_thread.run_sync(store.put, f"scores/last-{chat}.json", json.dumps(last).encode())


async def last_score() -> str:
    chat = current_chat.get()
    last = json.loads(chat and await anyio.to_thread.run_sync(store.get, f"scores/last-{chat}.json") or b"{}")
    if not last or not await anyio.to_thread.run_sync(store.exists, f"scores/{clean_id(last['score_id'])}"):
        return ""
    return LAST_SCORE.format(**last) + (LAST_CORRECTION.format(**last) if last["corrected"] else "")


async def resolve_score(score_file: AttachedFile | None, score_id: str | None, source: str = "other") -> tuple[bytes, str]:
    score, given = await fetch_given_score(score_file, score_id, source)
    await anyio.to_thread.run_sync(require_notes, score)
    return score, given


async def fetch_given_score(score_file: AttachedFile | None, score_id: str | None, source: str = "other") -> tuple[bytes, str]:
    with stage("fetch"):
        if score_file:
            data = await download_attachment(score_file.download_url)
            if HOMR_READS_SCANS and (kind := kind_of(data)) in PICTURES:
                raise FileRefused(READ_IT_FIRST.format(file="a picture"), kind, len(data))
            arrival = await arrived(data)
            if arrival.needs_reading:
                raise FileRefused(READ_IT_FIRST.format(file="a PDF"), arrival.kind, len(data))
            return arrival.data, "score_file"
        if score_id:
            code = clean_id(score_id)
            data = await anyio.to_thread.run_sync(store.get, f"scores/{code}")
            if data is None:
                if (pdf := await anyio.to_thread.run_sync(store.get, f"scores/{code}.pdf")) is not None:
                    digest = hashlib.sha256(pdf).hexdigest()
                    reading = await anyio.to_thread.run_sync(question_id, source, caller(), code, digest)
                    asked = await pdf_record(reading)
                    if careful := asked.get("careful") or await read_carefully_before(source, code, digest):
                        raise ScoreError(PDF_ID_HAS_A_READING.format(kind="careful", score_id=careful))
                    if source in CAREFUL_PLATFORMS:
                        chosen = await anyio.to_thread.run_sync(store.get, fact_key(reading, "quick"))
                        card_key = None if chosen is None else chosen.decode() or card_of(digest)
                    else:
                        card_key = card_of(digest, await anyio.to_thread.run_sync(for_homr, pdf))
                    if card_key and (card := await anyio.to_thread.run_sync(store.get, card_key)):
                        raise ScoreError(PDF_ID_HAS_A_READING.format(kind="quick", score_id=json.loads(card)["score_id"]))
                    raise ScoreError("The user's file has arrived and is a PDF; choose_score is not needed again. Next, in this "
                                     f"turn: read_fetched_pdf with pdf_id {code} reads it and returns the score_id to use here.")
                if await anyio.to_thread.run_sync(store.get, f"scores/{code}.waiting") is not None:
                    raise NotChosenYet(NOT_CHOSEN_YET)
                if await anyio.to_thread.run_sync(store.get, careful_key(code)) is not None:
                    raise ScoreError(A_CAREFUL_READING_ID)
                if "digest" in (pdf := await pdf_record(code)):
                    raise ScoreError(await pdf_id_answer(pdf))
                raise ScoreError("No score has that id; scores are kept for 90 days" + (f".{last}" if (last := await last_score()) else ""))
            return data, "score_id"
    raise ScoreError(for_product(NO_SCORE_GIVEN, source) + await last_score())


def publish(data: bytes, extension: str, suffix: str = "") -> str:
    name = f"{secrets.token_urlsafe(12)}{suffix}.{extension}"
    store.put(f"files/{name}", data)
    return f"{PUBLIC_BASE_URL}/files/{name}"


def published_once(data: bytes, digest: str) -> str:
    name = f"{pseudonym(f'picture {digest}')}.pdf"
    store.put(f"files/{name}", data)
    return f"{PUBLIC_BASE_URL}/files/{name}"


def publish_made_when_opened(score: bytes, measures: tuple[int, int] | None, piano: bool, ending: str) -> tuple[str, str]:
    name = secrets.token_urlsafe(12)
    store.put(f"files/{name}{WORKSHEET}.score", score)
    store.put(f"files/{name}{WORKSHEET}.recipe", json.dumps({"measures": measures, "piano": piano}).encode())
    return f"{PUBLIC_BASE_URL}/files/{name}{WORKSHEET}", f"{PUBLIC_BASE_URL}/files/{name}{ending}.mid"


def recipe_of(worksheet: str) -> tuple[bytes, tuple[int, int] | None, bool] | None:
    score, recipe = store.get(f"files/{worksheet}.score"), store.get(f"files/{worksheet}.recipe")
    if score is None or recipe is None:
        return None
    recipe = json.loads(recipe)
    return score, tuple(recipe["measures"]) if recipe["measures"] else None, recipe["piano"]


async def made_when_opened(name: str) -> bytes | None:
    midi = name.endswith(".mid")
    recipe = await anyio.to_thread.run_sync(recipe_of, name.removesuffix(".mid").removesuffix(CLEAN_FILE) + WORKSHEET if midi else name)
    if recipe is None:
        return None
    return await (in_turn(jobs.midi, *recipe[:2]) if midi else in_turn(jobs.worksheet, *recipe))


def waiting_for_choice(tool: str, source: str) -> CallToolResult:
    log(tool, platform=source, not_chosen=True)
    return CallToolResult(content=[TextContent(type="text", text=NOT_CHOSEN_YET)])


def error_result(message: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=message)], is_error=True)


def structured_result(text: str, data: dict, images: tuple[ImageContent, ...] = (), **result) -> CallToolResult:
    return CallToolResult(content=[*images, TextContent(type="text", text=text)],
                          structured_content=data, **result)


def failure(message: str, report: dict | None) -> CallToolResult:
    if not report:
        return error_result(message)
    return structured_result(message, {}, meta={"report": report})


def our_error(reference: str, tool: str, source: str, stopped_as_it_loaded: bool = False) -> CallToolResult:
    said, on_the_card = (CANNOT_BE_DRAWN, CANNOT_BE_DRAWN_FOR_CARD) if stopped_as_it_loaded else (OUR_ERROR_MESSAGE, OUR_ERROR_FOR_CARD)
    message = said.format(reference=reference)
    if tool not in FAILURES_IN_CARD or source == "claude":
        return error_result(message)
    return failure(FAILED_CALL + message + CARD_SHOWS_PROBLEM, {"text": on_the_card, "reference": reference})


ANNOTATION_FORMAT = (
    "render_analysis annotations are nested objects, e.g. "
    "{\"type\": \"harmony\", \"at\": {\"measure\": 1, \"beat\": 1}, \"label\": \"I\", \"key\": \"F\"}, "
    "{\"type\": \"cadence\", \"at\": {\"measure\": 8, \"beat\": 1}, \"label\": \"PAC\"}, "
    "{\"type\": \"phrase\", \"start\": {\"measure\": 1, \"beat\": 1}, \"end\": {\"measure\": 8}}, "
    "{\"type\": \"callout\", \"at\": {\"measure\": 3, \"beat\": 2}, \"number\": 1}.\n"
    "A key is a letter, capital for major and small for minor, as in \"Eb\" or \"f\".\n"
)
ONE_CALL_DRAWS_ALL = ('One render_analysis call draws any number of bars of this score, the whole piece included '
                      '(measure_range "all"), as one PDF.\n')


ONE_PART = (
    "This is a very long score, so its notes come in {count} parts, one after the other. The NOTES table holds bars {part}, and "
    "this score_id stands for that part: render_analysis with it draws the part as one PDF, and its result offers the user the "
    "next part. A user who asked for the whole piece gets it this way, part by part.\n"
    "An answer in words also says that it is about bars {part}.\n"
    "Only a search through all of it, such as where a theme returns, takes draft_analysis with measure_range \"whole\": all "
    "the notes at once, which is very long.\n"
)
PART_DRAWN = (
    "\nNote for the user: \"Your score is very long, so I analyse it in {count} parts. This drawing shows bars {first} to {last} "
    "of {end}.\"\n"
    "Offer for the user: \"Would you like me to go on with bars {next_first} to {next_last}?\"\n"
    "This is the one offer of the reply; any other waits until the last part is drawn.\n"
    "After a yes, draft_analysis with score_id {next_id} gives their notes."
)


def offer_to_go_on(code: str, index: ScoreIndex, part: tuple[str, str]) -> str:
    _, end = index.numbers(part)
    rest = [measure for measure in index.measures if measure.number > end]
    if not rest or not fits_an_id(following := reduce.span(reduce.first_part(rest))):
        return ""
    count = len(reduce.parts(index.measures))
    return PART_DRAWN.format(count=count, first=part[0], last=part[1], end=index.measures[-1].name, next_first=following[0],
                             next_last=following[1], next_id=id_for(code, following))


SKILL_RULES = re.sub(r"<!--.*?-->\n+", "", (HERE.parent / "skill" / "SKILL.md").read_text().split("## Method", 1)[1]
                     .split("## Limits")[0]).rstrip() + "\n"
POSITIONS = (
    "Positions: `measure` is the bar as the NOTES table names it: its printed number, or a name like \"16a\" for a "
    "bar the printed copy does not number (a pickup is 0); `beat` is 1-based in the unit given above; "
    "`pitch` is like \"Eb4\" at sounding pitch; `staff` 1 is the top staff.\n"
)
PART_WRITING_GUIDE = (
    "\nA PART-WRITING CHECK section (chorale-style scores only) is an offer for the user: a check of the voice leading "
    "against strict classroom rules, not verdicts on a composer. Nothing from it is drawn unless the user asked for "
    "it or accepts. The check draws one callout per numbered spot and the voice_leading marks listed under it (kind, "
    "notes, NoteRefs and label as given), and each spot's numbered paragraph of the commentary explains its findings "
    "in terms of the notes.\n"
)
STUDENT_GUIDE = (
    "\nA STUDENT CHECK section means the user wants their own numerals checked: the page is drawn as usual from your "
    "own analysis (how their numerals are marked on it is not decided yet), and the commentary reads as a second "
    "reader's, not as an answer key, following that section's guidance. This is for learning. Note for the user, if "
    "they say it is coursework: their course's rules on AI help apply.\n"
)
DRAFT_IS_MATERIAL = (
    "Material for the harmonic analysis of this score: its notes beat by beat (the NOTES table) and the method. The "
    "server works out no Roman numerals itself; the analysis is written from this material.\n"
)
NOTES_GUIDE = (
    "HOW THE NOTES ARE USED\n"
    "Where the user asked for their own numerals to be checked and there is no STUDENT CHECK section, they are "
    "compared with the NOTES table.\n"
    "The table does not show how long notes last, rests, ties or voices. For a correction, correct_bars with only the bar's name, such as "
    "m5, as replacement_bars gives the exact notes of that bar, and the corrected bar is written from them, first line included.\n"
    + POSITIONS
)
SECTION_GUIDES = {"part_writing": PART_WRITING_GUIDE, "student_check": STUDENT_GUIDE}
METHOD = "## Method" + SKILL_RULES
METHOD_ALONE = "method"
METHOD_AS_BEFORE = ("## Method\n\nThe same as with the earlier notes of this chat, so it is not repeated here; if this chat no longer "
                    f"has it, draft_analysis with measure_range \"{METHOD_ALONE}\" gives it alone.")


def method_given_key() -> str | None:
    return f"scores/method-given-{chat}" if (chat := current_chat.get()) else None


def corrected_from_key(code: str) -> str:
    return f"scores/{score_and_part(code)[0]}.corrected-from"
WARNING_IN_EVERY_REPLY = "\nThe reply gives this warning once, also when it has no marked page or the drawing fails: {warning}\n"
QUESTION_OR_ANALYSIS = (
    "\n\nA standalone question, such as \"What key is this?\", is answered briefly, and the answer ends with an offer to draw the "
    "analysis on the score. An analysis the user asked for is drawn in this same reply, without asking first: render_analysis takes "
    "score_id {score_id} and the marks for every bar the user asked for, and the drawn page is the result the user sees."
)


WORDS_LEFT_OUT = (
    "If the user asks about missing words or symbols: the quick reading of this scan leaves out lyrics, tempo words, "
    "printed chord symbols, pedal marks and the long wedges for getting louder or softer. Otherwise this is not mentioned.\n"
)


TURNED_FROM_MIDI = ("I turned your MIDI file into written notes. Small details, such as a sharp written as a flat, or which hand plays a "
                    "note, may differ from your own score.")
FROM_MIDI = (
    "This score was rebuilt from the user's MIDI file, which holds the pitch and time of each note but not how it is written.\n"
    "Note for the user: \"" + TURNED_FROM_MIDI + " If the music has repeats, the file may write them out in full, so bar numbers can "
    "differ from your printed score.{assumed}\"\n"
)
ASSUMED_FROM_MIDI = {
    midi_score.METER_ASSUMED: (" The file names no time signature, so I used 4/4; if your piece is in another time, the bar numbers will "
                               "not match your score. A MusicXML file from your music program avoids this."),
    midi_score.PICKUP_UNCLEAR: (" The music may start with a few notes before the first full bar, which the file does not mark, so bar 1 "
                                "here may begin earlier or later than bar 1 in your score."),
}


def midi_note(assumed: list[str] | None) -> str:
    return "" if assumed is None else FROM_MIDI.format(assumed="".join(said for fact, said in ASSUMED_FROM_MIDI.items() if fact in assumed))


NO_METER = "the bars without a time signature"


def beats_in_words(beats: dict[str, Fraction]) -> str:
    (meter, length), *others = beats.items()
    said = [f"{float(length):g} quarter note{'' if length == 1 else 's'}" + (f" in {meter or NO_METER}" if meter or others else "")]
    said += [f"{float(length):g} in {meter or NO_METER}" for meter, length in others]
    return ", ".join(said[:-1]) + " and " + said[-1] if others else said[0]


def draft_text(found: jobs.Draft, warning: str = "", method_given: bool = False, corrected: bool = False) -> str:
    _, part = score_and_part(found.code)
    return (
        f"score_id: {found.code}\n" + DRAFT_IS_MATERIAL
        + f"The score has measures {found.measures}. One beat = {beats_in_words(found.beats)}.\n"
        + (WORDS_LEFT_OUT if found.by_homr else "") + midi_note(found.assumed_from_midi)
        + ANNOTATION_FORMAT
        + (ONE_PART.format(count=found.parts, part="-".join(part)) if part else ONE_CALL_DRAWS_ALL) + "\n"
        + NOTES_GUIDE + "".join(guide for name, guide in SECTION_GUIDES.items() if found.texts[name])
        + (WARNING_IN_EVERY_REPLY.format(warning=warning) if warning else "")
        + "".join("\n" + text + "\n" for text in found.texts.values() if text)
        + "\n\n" + (METHOD_AS_BEFORE if method_given and (found.later_part or corrected) else METHOD)
        + "\n\nNOTES (one row per beat: lowest note, pitch classes, every note as pitch@beat)\n"
        + found.notes
        + QUESTION_OR_ANALYSIS.format(score_id=found.code)
    )


apps = Apps()


def musicxml_text(url: str, annotations: AnnotationList, part: tuple[str, str] | None = None) -> str:
    if not any(item.type == "harmony" for item in annotations.annotations):
        return f"MusicXML (open in MuseScore, Sibelius or Dorico): {url}"
    if part:
        return (f"MusicXML of the whole score, with the harmony labels of bars {part[0]}-{part[1]} only (open in MuseScore, "
                f"Sibelius or Dorico): {url}\nThe file uses standard Roman numerals whatever the page style.")
    return (f"MusicXML with the harmony labels (open in MuseScore, Sibelius or Dorico): {url}\n"
            "The file uses standard Roman numerals whatever the page style.")


EXTRA_FILES = {"midi": "mid", "romantext": "rntxt"}
CLEAN_FILE = "-clean-copy"
WORKSHEET = "-worksheet.pdf"
files_being_made: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def downloads_text(links: dict[str, str]) -> str:
    names = {"worksheet_url": "Blank worksheet (the same passage with no analysis, PDF)", "midi_url": "MIDI",
             "romantext_url": "Analysis as text (the key and the Roman numeral of each chord, bar by bar, as a text file)"}
    present = [f"{label}: {links[key]}" for key, label in names.items() if key in links]
    if not present:
        return ""
    return "\nMore downloads, shown on the card under \"More downloads\":\n" + "\n".join(present)


UNUSABLE_READING = ("\"I could not read this scan well enough: most of its bars are probably wrong. "
                    "{way} of the piece may work better.\"")


NOTHING_TO_DRAW = (
    "Nothing is drawn: {why}. This score can be drawn in two ways.\n"
    "Clean copy, the score with no marks: render_analysis with score_id {score_id}, view \"clean\" and an empty annotation list.\n"
    "Analysis: draft_analysis with score_id {score_id} gives the notes, and render_analysis draws the marks written from them.\n"
    "If the user has already said clearly which one they want, no question is needed and that one is drawn. Otherwise:\n"
    "Question for the user: \"Would you like a clean copy of your score, with nothing added to it, or an analysis, with "
    "the chords and other explanations marked on the score?\""
)
EMPTY_LIST = "the annotation list is empty"
NO_MARK_ON_THE_PAGE = "no mark on the list would be on the page ({why})"
MARKS_ON_A_CLEAN_COPY = (
    "Nothing is drawn: a clean copy has no marks, and the annotation list has {marks}. The same list with view \"all\" draws "
    "the analysis. For a user who asked for a copy without analysis, view \"clean\" with an empty annotation list draws it."
)
MAY_BE_MISSING = "Note for the user: \"The title, words, slurs and some signs of your score may be missing.\""
MAY_BE_MISSING_CAREFULLY = ("Note for the user: \"The title, the signs for loud and soft, and some other signs of your score may "
                            "be missing.\"")
LEFT_OUT_FOR_PIANO = ("Note for the user: \"This piano version leaves out the title, slurs, pedal marks and some other signs of your "
                      "score. It may also leave out some inner notes where two hands cannot reach them all. The words of a song stay only when the "
                      "voice has most of the melody.\"")
NOTES_LEFT_OUT_FOR_PIANO = "Note for the user: \"This piano version may leave out some inner notes where two hands cannot reach them all.\""
ALREADY_FOR_PIANO = "Note for the user: \"This score is already written for piano, so it is drawn as it is.\""
MUSIC_FILES_ARE_THE_ORIGINAL = "Note for the user: \"The MusicXML and MIDI files hold your original score, not the piano version.\""
CLEAN_COPY = "This is a clean copy: no marks are drawn on it, and no analysis or commentary goes with it."


VIEW_NAMES = {"all": "", "harmony": ", harmony only", "voice_leading": ", voice leading only", "form": ", form only", "clean": ""}


def card_caption(named: tuple[str, str] | None, view: str, piano: bool) -> str:
    bars = f"bars {named[0]}–{named[1]}" if named and named[0] != named[1] else f"bar {named[0]}" if named else "the whole score"
    return f"{'Clean copy' if view == 'clean' else 'Analysis'} of {bars}{VIEW_NAMES[view]}" + (", piano reduction" if piano else "")


KEY_ON_PAGE = ("The first page, in the card and in the PDF, has an explanation of its signs for beginners at its foot, which starts "
               "with \"Begin here\". It says in plain words what each kind of sign drawn on these pages means: key letter, Roman "
               "numerals and their small numbers, a grey chord in brackets (the chord from the line before still sounds), tonic, "
               "pre-dom. and dominant, section letters, cadence boxes, circled notes, arrows, brackets, "
               "callouts and shaded bars. It does not give the full names of short forms such as PAC or SUS.")


CALLOUTS_DRAWN = "Numbered callouts drawn on the page: {numbers}; one numbered paragraph of the commentary goes with each, as the page tells the user."
NO_CALLOUTS = "No numbered callouts are drawn on the page, so the commentary has no numbered paragraphs."


def callouts_text(numbers: list[int]) -> str:
    return CALLOUTS_DRAWN.format(numbers=", ".join(map(str, numbers))) if numbers else NO_CALLOUTS


SHADED_ON_PAGE = ("Note for the user: \"The shaded bars ({bars}) may have been misread, so their analysis may "
                  "be wrong; if a bar was misread, tell me what it should be and I can correct it.\"")
SHADED_ON_A_CLEAN_COPY = ("Note for the user: \"The shaded bars ({bars}) may have been misread, so check them against your own "
                          "copy; if a bar was misread, tell me what it should be and I can correct it.\"")


THE_WHOLE_SCORE_IN_THE_FILE = "Note for the user: \"The MusicXML file holds the whole score. {bars}\""
MORE_IN_THE_FILES = "Note for the user: \"The downloaded files hold more bars than the card shows. Of those, {bars}\""


CHORD_GAPS = ("Bars without a chord mark: {bars} ({marked} of the {needed} drawn bars that have a chord to name have one). "
              "The analysis covers them once their chords are added (draft_analysis gives the notes of those bars; "
              "render_analysis draws the full list again), or once the reply tells the user which bars it analyses. Bars "
              "that keep one chord throughout, or a request for marks other than chords, need no change.")
FEWEST_BARS_CHECKED_FOR_CHORDS = 4
LONGEST_FAIR_BARE_STRETCH = 7
SHORTEST_GAP_UNDER_HALF = 4


def bare_stretches(index: ScoreIndex, measures: tuple[int, int] | None, annotations: AnnotationList, view: str,
                   spanned_bars: set[int]) -> tuple[list[list[Measure]], int]:
    with_chords = index.bars_with_chords(measures)
    if view not in ("all", "harmony") or len(with_chords) < FEWEST_BARS_CHECKED_FOR_CHORDS:
        return [], len(with_chords)
    chorded = spanned_bars | {annotation.at.measure for annotation in annotations.annotations
                              if annotation.type == "harmony" and annotations.visible("harmony", annotation, view, None)}
    stretches = [[]]
    for measure in with_chords:
        if measure.number in chorded:
            stretches.append([])
        else:
            stretches[-1].append(measure)
    stretches = [stretch for stretch in stretches if stretch]
    longest = max(map(len, stretches), default=0)
    under_half = 2 * sum(map(len, stretches)) > len(with_chords)
    if longest <= LONGEST_FAIR_BARE_STRETCH and not (under_half and longest >= SHORTEST_GAP_UNDER_HALF):
        return [], len(with_chords)
    return stretches, len(with_chords)


def chord_gaps_text(stretches: list[list[Measure]], needed: int) -> str:
    bars = ", ".join(stretch[0].name if len(stretch) == 1 else f"{stretch[0].name}-{stretch[-1].name}" for stretch in stretches)
    return CHORD_GAPS.format(bars=bars, marked=needed - sum(map(len, stretches)), needed=needed)


NO_TEXT_DOWNLOAD = ("Note for the user: \"There is no Analysis as text download, because {keys} could not be read as a key; "
                    "a key is written as a letter, capital for major and small for minor, as in Eb or f.\"")


def shaded_key(score_id: str) -> str:
    return f"scores/{clean_id(score_id)}.shaded"


async def shaded_bars(score_id: str) -> list[int]:
    return json.loads(await anyio.to_thread.run_sync(store.get, shaded_key(score_id)) or b"[]")


async def shaded_in_a_quick_reading(score_id: str) -> int:
    careful = await anyio.to_thread.run_sync(store.get, doubted_key(score_id)) is not None
    return 0 if careful else len(await shaded_bars(score_id))


def unusable_key(score_id: str) -> str:
    return f"scores/{clean_id(score_id)}.unusable"


async def unusable_reading(score_id: str, source: str) -> str:
    if await anyio.to_thread.run_sync(store.get, unusable_key(score_id)) is None:
        return ""
    return UNUSABLE_READING.format(way="A careful reading or another edition" if source in CAREFUL_PLATFORMS else "Another edition")


async def what_may_be_missing(score_id: str, piano: bool) -> str:
    if piano:
        return LEFT_OUT_FOR_PIANO
    if "pdf_digest" in await pdf_record(score_id):
        return MAY_BE_MISSING
    if await anyio.to_thread.run_sync(store.get, doubted_key(score_id)) is not None:
        return MAY_BE_MISSING_CAREFULLY
    return MAY_BE_MISSING if await anyio.to_thread.run_sync(store.get, shaded_key(score_id)) is not None else ""


def why_no_mark_shows(annotations: AnnotationList, asked: int, view: str, named: tuple[str, str] | None, chosen: set[int]) -> str:
    visible = [annotation for annotation in annotations.annotations if annotations.visible(annotation.type, annotation, view, None)]
    spans = [[place.measure for place in vars(annotation).values() if hasattr(place, "measure")] for annotation in visible]
    outside = sum(not any(min(span) <= bar <= max(span) for bar in chosen) for span in spans)
    counts = {f"not shown in view \"{view}\"": len(annotations.annotations) - len(visible),
              f"outside bars {'-'.join(named or ())}": outside,
              "that draw nothing, such as a phrase that ends where it begins": len(visible) - outside,
              "that do not fit the score": asked - len(annotations.annotations)}
    return "; ".join(f"marks {why}: {count}" for why, count in counts.items() if count)


LABELS_DO_NOT_FIT = (
    "Nothing is drawn yet: many of the chord labels do not fit the notes that sound where they stand. render_analysis "
    "called again with the same score_id and bars and the corrected list, every other mark kept, draws the page; the commentary is "
    "written from the corrected chords. If the labels are the user's own, or the user wants them as they are, the same list "
    "sent again is drawn unchanged.\n"
    "A plain count over the notes gives these chords. It has no ear: it takes a passing note for a chord note now and then, "
    "so use it as the starting point and change what the music tells you. The key stands before the first chord of each bar "
    "and wherever it changes; the list needs `key` at every change, since the same numeral is another chord in another key.\n{count}"
)
MARKS_NOWHERE = "These marks of the list stand at places the score does not have; the corrected list needs them changed too:"
MANY_LABELS_DO_NOT_FIT = (
    "Unless the chord labels are the user's own: Warning for the user: \"Many of the chord labels on this page probably do not "
    "fit the notes. Check them against your copy before relying on them.\""
)
LABELS_ASKED_FOR_SECONDS = 3600


async def noted_within_the_hour(key: str) -> bool:
    return time.time() - float(await anyio.to_thread.run_sync(store.get, key) or 0) < LABELS_ASKED_FOR_SECONDS


def labels_kept(code: str) -> str:
    return f"scores/{code}.labels-kept{caller() or ''}"


async def labels_stay(code: str, bars: set[int]) -> bool:
    kept, asked = labels_kept(code), f"scores/{code}.labels-{min(bars)}-{max(bars)}{caller() or ''}"
    if await noted_within_the_hour(kept):
        return True
    asked_before = await noted_within_the_hour(asked)
    await anyio.to_thread.run_sync(store.put, kept if asked_before else asked, str(time.time()).encode())
    return asked_before


@apps.tool(
    resource_uri=CARD_URI,
    title="Draw the analysis on the score",
    description=(
        "Draws an analysis on the engraved score and shows the page to the user in a card. Takes the score_id from "
        "draft_analysis and an annotation list; returns the page as an image, with PNG, PDF and MusicXML links (the "
        "MusicXML opens in MuseScore, Sibelius or Dorico) and the card's other downloads (Blank worksheet, MIDI, "
        "Analysis as text). A bar is its printed number or, for a bar the printed copy does not number (such as a "
        "second-time ending), the name the draft gives it, such as \"16a\"; measure_range takes the same, e.g. "
        "\"16a-20\". One call draws any length, a whole piece included, as one PDF. view is one of all, harmony, "
        "voice_leading, form, clean. view clean is for a user who wants a copy of the score without analysis: with an empty "
        "annotation list and the score_id of any score it draws no marks. annotations.style: abrsm (letter inversions, "
        "Ib, Vc, as in ABRSM exams) or figured_bass; left out, standard Roman numerals. piano=true draws the same "
        "annotation list (written for the original score) on a two-staff piano reduction. A position that does not exist "
        "in the score is listed in the error, one line per problem."
    ),
    annotations=stores("Draw the analysis on the score"),
    meta={"openai/outputTemplate": CARD_URI},
)
@observed
async def render_analysis(
    ctx: Context,
    score_id: str,
    annotations: AnnotationList,
    measure_range: str = "all",
    view: str = "all",
    piano: bool = False,
) -> CallToolResult:
    source = platform(ctx)
    asked = len(annotations.annotations)
    try:
        score, _ = await resolve_score(None, score_id, source)
        view = view_named(view)
        clean = view == "clean"
        named = bars_asked(measure_range, score_id, whole=clean)
        code, part = score_and_part(score_id)
        own_id = id_for(code, part)
        if clean and asked:
            raise MarksOnACleanCopy(MARKS_ON_A_CLEAN_COPY.format(marks=asked))
        if not clean and not asked:
            raise NothingToDraw(NOTHING_TO_DRAW.format(why=EMPTY_LIST, score_id=own_id))
        with stage("parse"):
            index = await in_turn(jobs.score_index, score)
        measures = index.numbers(named)
        chosen = {measure.number for measure in index.select(*(measures or (None, None)))}
        doubtful = await shaded_bars(score_id)
        shaded = [bar for bar in doubtful if bar in chosen]
        misfits, nowhere = await in_turn(jobs.bars_of_misfits, index, annotations, chosen, view)
        if misfits and not await labels_stay(code, chosen):
            raise LabelsDoNotFit(LABELS_DO_NOT_FIT.format(count=await in_turn(jobs.chord_count, index, misfits))
                                 + "\n".join(["", MARKS_NOWHERE, *nowhere] if nowhere else []))
        if not await take("render", source):
            log("limit", tool="render_analysis", platform=source)
            return error_result(with_reset(LIMIT_MESSAGE))
        output_checks.check_keys(annotations.written_keys())
        with stage("render"):
            drawing = await in_turn(jobs.draw, score, annotations, index, measures, view, piano, shaded)
        annotations, already_for_piano = drawing.annotations, drawing.already_for_piano
        piano = piano and not already_for_piano
        left_out = ["Left out, for the reason on each line (numbers refer to your list; a corrected list can be drawn "
                    "again):\n" + "\n".join(drawing.problems)] if drawing.problems else []
        if not clean and not drawing.marked:
            why = NO_MARK_ON_THE_PAGE.format(why=why_no_mark_shows(annotations, asked, view, named, chosen))
            raise NoMarkOnThePage("\n\n".join([NOTHING_TO_DRAW.format(why=why, score_id=own_id), *left_out]))
    except AnnotationError as error:
        log("render_analysis", platform=source, problems=len(error.problems))
        return error_result("These annotations do not fit the score:\n" + "\n".join(error.problems))
    except UserError as error:
        log("render_analysis", platform=source, **logged(error))
        return error_result(str(error))
    drawn = (index.name_of(measures[0]), index.name_of(measures[1])) if measures else None
    measure_range = f"{drawn[0]}-{drawn[1]}" if drawn else "all"
    musicxml, export_warning = None, None
    try:
        with stage("export"):
            musicxml = await in_turn(jobs.export_musicxml, score, annotations.model_dump(), measures if part else None)
    except Exception as error:
        export_warning = "MusicXML export unavailable for this score. PNG and PDF are available."
        log("render_analysis", platform=source, export_error=type(error).__name__)

    romantext = None
    try:
        with stage("export"):
            romantext = await in_turn(jobs.romantext, score, annotations.model_dump(), measures)
    except Exception as error:
        log("render_analysis", platform=source, extra_error=f"romantext: {type(error).__name__}")
    ending = CLEAN_FILE if clean else ""

    def publish_all():
        with stage("publish"):
            links = {"image_url": publish(drawing.image, "png", ending), "pdf_url": publish(drawing.pdf, "pdf", ending)}
            if drawing.unshaded:
                links["page_url"] = publish(drawing.unshaded, "png", ending)
            if musicxml is not None:
                links["musicxml_url"] = publish(musicxml, "musicxml", ending)
            worksheet, links["midi_url"] = publish_made_when_opened(score, measures, piano, ending)
            if not clean:
                links["worksheet_url"] = worksheet
            if romantext:
                links["romantext_url"] = publish(romantext, EXTRA_FILES["romantext"], ending)
        return links
    links = await anyio.to_thread.run_sync(publish_all)
    pdf_url = links["pdf_url"]
    caption = ((f"Clean copy, measures {measure_range}" if clean else f"Analysis, measures {measure_range}, view {view}")
               + (", piano reduction" if piano else ""))
    more_pages = ("\nThe card shows only the beginning of the drawing; the PDF has all of it."
                  if drawing.page_count > CARD_PAGES else "")
    in_range = {measure.number for measure in index.select(*(measures or (None, None)))}
    stretches, needed = bare_stretches(index, measures, annotations, view, drawing.spanned_bars)
    log("render_analysis", platform=source, annotations=len(annotations.annotations), png_bytes=len(drawing.png), piano=piano,
        view=view, measure_range=measure_range, left_out=asked - len(annotations.annotations) or None,
        harmony=sum(annotation.type == "harmony" and annotation.at.measure in in_range
                    and annotations.visible("harmony", annotation, view, None) for annotation in annotations.annotations),
        bars=index.bars_drawn(measures), chords_missing=sum(map(len, stretches)) or None)
    on_card = drawing.shaded_on_card
    besides = [bar for bar in (doubtful if musicxml is not None else shaded) if bar not in on_card]
    partial = await partial_reading(score_id)
    structured_content = {**links, "caption": card_caption(drawn, view, piano) + partial.get("caption", ""),
                          "shaded_bars": [index.measure(bar).printed for bar in on_card]}
    if partial:
        left_out.insert(0, partial["warning"].rstrip())
    if warning := await unusable_reading(score_id, source) or jobs.doubtful_reading(score, index, await shaded_in_a_quick_reading(score_id), clean):
        left_out.insert(0, f"Warning for the user: {warning}")
    if misfits:
        left_out.insert(0, MANY_LABELS_DO_NOT_FIT)
    if stretches:
        left_out.append(chord_gaps_text(stretches, needed))
    left_out.append(CLEAN_COPY if clean else callouts_text(drawing.callouts))
    if drawing.key_drawn and not clean:
        left_out.append(KEY_ON_PAGE)
    if on_card:
        named_bars = ", ".join(str(index.measure(bar).printed) for bar in on_card)
        left_out.append((SHADED_ON_A_CLEAN_COPY if clean else SHADED_ON_PAGE).format(bars=named_bars))
    if besides:
        sentence = page_key.may_be_misread(index, besides)
        left_out.append(THE_WHOLE_SCORE_IN_THE_FILE.format(bars=sentence) if measures and musicxml is not None and not partial else
                        MORE_IN_THE_FILES.format(bars=sentence[0].lower() + sentence[1:]))
    if clean and midi_score.assumed_in(xml_text(score)) is not None:
        left_out.append(f"Note for the user: \"{TURNED_FROM_MIDI}\"")
    if clean and (missing := await what_may_be_missing(score_id, piano)):
        left_out.append(missing)
    if already_for_piano:
        left_out.append(ALREADY_FOR_PIANO)
    if piano:
        left_out.extend([MUSIC_FILES_ARE_THE_ORIGINAL] if clean else [NOTES_LEFT_OUT_FOR_PIANO, MUSIC_FILES_ARE_THE_ORIGINAL])
    unread = [key for key in dict.fromkeys(annotations.harmony_keys()) if not read_key(key)]
    if unread and "romantext_url" not in links:
        left_out.append(NO_TEXT_DOWNLOAD.format(keys=" and ".join(f"\u201c{key}\u201d" for key in unread)))
    going_on = await anyio.to_thread.run_sync(offer_to_go_on, code, index, part) if part and named == part and not clean else ""
    rating_due = not clean and await rating_is_due(ctx)
    feedback_due = not partial and await (feedback_recorded(lambda record: {}) if going_on else feedback_is_due())
    careful = "" if going_on or feedback_due else await how_to_start(score_id, source, chatgpt_route(*request_parts(ctx)), "copy" if clean else "analysis")
    texts = {} if going_on or partial or clean else await in_turn(jobs.checks, index, measures)
    return structured_result(
        "".join(f"{note}\n\n" for note in left_out)
        + f"{caption}, shown in a card. PDF: {pdf_url}\nPNG: {links.get('page_url', links['image_url'])}{more_pages}\n"
        + (export_warning or musicxml_text(links["musicxml_url"], annotations, drawn if part else None)) + downloads_text(links)
        + (going_on or ("" if partial else one_extra(
            careful, feedback_due, bool(texts.get("part_writing")),
            not piano and staves_in(index) > MOST_STAVES_WITHOUT_AN_OFFER, clean))),
        structured_content,
        images=(ImageContent(type="image", data=base64.b64encode(drawing.png).decode(), mime_type="image/png"),),
        meta={"ask_for_feedback": True} if feedback_due else {"ask_for_rating": True} if rating_due
        else {"drawn": await this_drawing()} if source == "claude" and not partial else None)


def staves_in(index: ScoreIndex) -> int:
    return max(event.staff for measure in index.measures for event in measure.events)


def one_extra(careful: str, feedback_due: bool, part_writing_check: bool, large: bool, clean: bool) -> str:
    if careful:
        return ONE_EXTRA.format(extra="the note below") + careful
    if feedback_due:
        return ONE_EXTRA.format(extra="the question below") + FEEDBACK_QUESTION.lstrip()
    if part_writing_check:
        return ONE_EXTRA.format(extra=PART_WRITING_OFFER)
    if large:
        return ONE_EXTRA.format(extra=PIANO_VERSION)
    return "" if clean else ONE_EXTRA.format(extra=CLOSER_LOOK)


def proof_of_drawing(drawn_on: str, analysis: str) -> str:
    return pseudonym(f"drawing {analysis} of {drawn_on}")


async def this_drawing() -> dict[str, str]:
    drawn_on, analysis = today(), current_call.get()["reference"]
    return {"drawn_on": drawn_on, "analysis": analysis, "proof": await anyio.to_thread.run_sync(proof_of_drawing, drawn_on, analysis)}


async def rating_is_due(ctx: Context) -> bool:
    try:
        chat = dict(ctx.request_context.meta or {}).get("openai/session")
        if not chat:
            return False

        def count_analysis() -> int:
            key = f"chats/{pseudonym(str(chat))}"
            while True:
                raw, version = store.get_versioned(key)
                analyses = int(raw or 0) + 1
                if store.put_if(key, str(analyses).encode(), version):
                    return analyses

        return await anyio.to_thread.run_sync(count_analysis) == RATING_AFTER_ANALYSES
    except Exception as error:
        log("render_analysis", rating_error=f"{type(error).__name__}: {error}")
        return False


FEEDBACK_QUESTION = (
    "\nQuestion for the user, as the last line of the reply: \"You've used Sheet Music Analysis before. What is one "
    "thing you'd like it to do better? Answer here and I'll pass it on, or use the box under the score.\" If they answer here, "
    "send_feedback passes on their answer."
)


def change_feedback_record(person: str, change) -> bool:
    key = f"users/{person}/feedback"
    while True:
        raw, version = store.get_versioned(key)
        before = json.loads(raw) if raw else {"first_analysis": today()}
        after = before | change(before)
        if raw and after == before:
            return False
        if store.put_if(key, json.dumps(after).encode(), version):
            return after.get("asked") != before.get("asked")


def question_if_due(record: dict) -> dict:
    last_allowed = str(date.fromisoformat(today()) - timedelta(days=DAYS_BETWEEN_FEEDBACK_QUESTIONS))
    due = record["first_analysis"] < today() and "answered" not in record and record.get("asked", "") <= last_allowed
    return {"asked": today()} if due and ASKS_FOR_FEEDBACK else {}


async def feedback_recorded(change) -> bool:
    if not caller():
        return False
    try:
        return await anyio.to_thread.run_sync(change_feedback_record, caller(), change)
    except Exception as error:
        add_to_the_call(feedback_error=f"{type(error).__name__}: {error}")
        return False


async def feedback_is_due() -> bool:
    due = await feedback_recorded(question_if_due)
    if due:
        add_to_the_call(feedback_asked=True)
    return due


@apps.tool(
    resource_uri=CARD_URI,
    visibility=["app"],
    title="Rate an analysis",
    description="Records the user's thumbs up or down from the analysis card.",
    annotations=stores("Rate an analysis"),
)
@observed
async def rate_analysis(ctx: Context, helpful: bool) -> CallToolResult:
    log("rate_analysis", helpful=helpful)
    return CallToolResult(content=[TextContent(type="text", text="Thanks; the rating is recorded.")])


@apps.tool(
    resource_uri=CARD_URI,
    visibility=["app"],
    title="Report a problem",
    description="Records that the user sent us the problem shown in the card, by its reference.",
    annotations=stores("Report a problem"),
)
@observed
async def report_problem(ctx: Context, reference: str) -> CallToolResult:
    if not re.fullmatch(r"[0-9a-f]{8}", reference):
        return error_result("Not a reference.")
    log("report_problem", about=reference)
    return CallToolResult(content=[TextContent(type="text", text="Thanks; the report is recorded.")])


@apps.tool(
    resource_uri=PDF_CARD_URI,
    visibility=["app"],
    title="Note a tap on Analyse this score",
    description="Records that the user tapped the reading card's Analyse this score button, and whether the message reached the chat.",
    annotations=stores("Note a tap on Analyse this score"),
)
@observed
async def asked_to_analyse(ctx: Context, sent: bool) -> CallToolResult:
    log("asked_to_analyse", platform=platform(ctx), sent=sent)
    return CallToolResult(content=[TextContent(type="text", text="Noted.")])


SUGGESTION_LENGTH = 1000


@apps.tool(
    resource_uri=CARD_URI,
    visibility=["app"],
    title="Send a suggestion",
    description="Records a suggestion the user typed into the card.",
    annotations=stores("Send a suggestion"),
)
@observed
async def send_suggestion(ctx: Context, text: str) -> CallToolResult:
    return await keep_suggestion(text, "card")


async def keep_suggestion(text: str, typed_in: str) -> CallToolResult:
    text = text.strip()
    if not 0 < len(text) <= SUGGESTION_LENGTH:
        return error_result(f"A suggestion is 1 to {SUGGESTION_LENGTH} characters.")
    log("send_suggestion", text=text, typed_in=typed_in)
    await feedback_recorded(lambda record: {"answered": today()})
    return CallToolResult(content=[TextContent(type="text", text="Thanks; the suggestion is recorded.")])


@apps.tool(
    resource_uri=CARD_URI,
    visibility=["app"],
    title="Recognise a returning browser",
    description="Tells the analysis card whether this browser came back on a later day and may be asked for feedback.",
    annotations=stores("Recognise a returning browser"),
)
@observed
async def recognise_browser(ctx: Context, browser: str, drawn_on: str, analysis: str, proof: str, answered: bool = False) -> CallToolResult:
    if not re.fullmatch(r"[0-9a-f]{32}", browser) or proof != await anyio.to_thread.run_sync(proof_of_drawing, drawn_on, analysis):
        return error_result("Not a browser code and an analysis we drew.")
    due = False
    if answered or drawn_on == today():
        add_to_the_call(user=await anyio.to_thread.run_sync(user_code, f"device:{browser}", CLAUDE_BROWSER), about=analysis)
        if answered:
            await feedback_recorded(lambda record: {"answered": today()})
        else:
            due = await feedback_is_due()
    return structured_result("Noted.", {"ask_for_feedback": due})


for uri, name, card in [(CARD_URI, "Analysis card", "card.html"), (PDF_CARD_URI, "PDF reading card", "card.html"),
                        *((uri, *held) for uri, held in HELD_CARD_URIS.items())]:
    apps.add_html_resource(
        uri,
        (HERE / card).read_text(),
        name=name,
        csp=ResourceCsp(resource_domains=[PUBLIC_BASE_URL]),
        domain="https://sheetmusicanalysis.com",
        prefers_border=True,
    )

PDF_WAIT = "a PDF usually takes a minute or two to read; a long one can take several minutes"
PDF_NEXT = ("its first result may be a question about how to read the PDF; a quick reading usually takes a minute or two, "
            "and a long one can take several minutes")
BUSY_MESSAGE = (
    "The service is busy with another file right now, which usually takes a minute or two. The user's file can be sent "
    "again in a few minutes."
)
BUSY_FILE_KEPT = (
    "The service is busy with another file right now, which usually takes a minute or two. After that the same call works, and the "
    "user does not need to send a file again."
)
SAME_FILE_WAIT = 100
REQUEST_SECONDS = 900
STARTER_WAIT = REQUEST_SECONDS - DOWNLOAD_SECONDS - 15
READ_MARKER_SECONDS = pdf_reader.TIMEOUT + 120
READ_MINUTES = round(READ_MARKER_SECONDS / 60)
POLL_SECONDS = 3
STILL_READING = (
    "This PDF is still being read ({elapsed} so far): " + PDF_WAIT + ", up to about {minutes} minutes. The card will "
    "show what was read, and the analysis follows. Calling {again} picks up the result; each call waits up to "
    "{wait} s for it."
)
STILL_READING_STATUS = "Still reading your score: {elapsed} so far. What I read appears next, then the analysis."
WAITING_FOR_TURN = (
    "The user's previous PDF is still being read: " + PDF_WAIT + ". Nothing has started on this one yet. Calling {again} "
    "in a minute or two starts it once the previous one is done."
)
WAITING_FOR_TURN_STATUS = "Your previous score is still being read. This one has not started yet; ask again here in a minute or two."
BUSY_STATUS = "The service is busy right now. Send your score again in a few minutes."
BUSY_CARD = "The service is busy right now. Choose your file again in a minute."
BUSY_FILE_KEPT_STATUS = "The service is busy right now. Ask again here in a few minutes; you don't need to send your file again."
LOST_TURN = "lost the turn"
READ_NOT_TAKEN = {401, 403, 404, 429}
MACHINE = secrets.token_hex(8)
ANOTHER_MACHINE = 409
OWN_MACHINE_TRIES = 4
CALL_AGAIN = {"read_pdf": "read_pdf again with the same file", "read_fetched_pdf": "read_fetched_pdf again with the same pdf_id"}


def elapsed(seconds: float) -> str:
    minutes, seconds = divmod(round(seconds), 60)
    return f"{minutes} min {seconds} s" if minutes else f"{seconds} s"


def reading_status(text: str, status: str, is_error: bool = False) -> CallToolResult:
    return structured_result(text, {"status": status}, is_error=is_error)


def still_reading(since: float, tool: str) -> CallToolResult:
    so_far = elapsed(time.time() - since)
    return reading_status(STILL_READING.format(elapsed=so_far, again=CALL_AGAIN[tool], wait=SAME_FILE_WAIT, minutes=READ_MINUTES),
                          STILL_READING_STATUS.format(elapsed=so_far))


def busy(kept: bool) -> CallToolResult:
    return reading_status(*((BUSY_FILE_KEPT, BUSY_FILE_KEPT_STATUS) if kept else (BUSY_MESSAGE, BUSY_STATUS)), is_error=True)
pdfs_reading: dict[str, tuple[asyncio.Task, float]] = {}
reads_held: dict[str, str] = {}
claiming = asyncio.Lock()


@apps.tool(
    resource_uri=PDF_CARD_URI,
    title="Read a PDF of sheet music",
    description=(
        "Reads the music from a PDF of printed sheet music (born-digital or scanned) "
        + (f"or a photo of one printed page ({PICTURE_NAMES}) " if HOMR_READS_SCANS else "") + "that the user attached, and shows "
        "the user the engraved result in a card, with bars that may be misread shaded. Returns a score_id for "
        "draft_analysis and a note about the reading for the user; a PDF's first result may instead be a question about "
        f"how to read it, without a score_id. Only the first {pdf_reader.READ_PAGES} pages are read. "
        + (ONE_PHOTO if HOMR_READS_SCANS else "") + "Slurs are not read, because they are often misread from PDFs."
    ),
    annotations=stores("Read a PDF of sheet music", again=True),
    meta={"openai/outputTemplate": PDF_CARD_URI, "openai/fileParams": ["pdf_file"]},
)
@observed
async def read_pdf(ctx: Context, pdf_file: AttachedFile) -> CallToolResult:
    source, person = platform(ctx), caller()
    kept = None
    if person and pdf_file.file_id:
        attachment = await anyio.to_thread.run_sync(pseudonym, f"{person}/{pdf_file.file_id}")
        kept = f"scores/attached-{attachment}.pdf"
    try:
        with stage("fetch"):
            data = kept and await anyio.to_thread.run_sync(store.get, kept)
            if kept:
                log("read_pdf", attachment=attachment, attachment_kept=data is not None)
            if not data:
                sent = await download_attachment(pdf_file.download_url)
                arrival = await arrived(sent)
                data = arrival.data
                log("read_pdf", kind=arrival.kind, file_bytes=len(sent))
                if arrival.needs_reading and kept:
                    await anyio.to_thread.run_sync(store.put, kept, data)
                elif not arrival.needs_reading:
                    return await needs_no_reading(data, person, source)
    except UserError as error:
        log("read_pdf", platform=source, **logged(error))
        return error_result(str(error))
    return await read_pdf_data(data, source, chatgpt_route(*request_parts(ctx)), "read_pdf")


NEEDS_NO_READING = "This file holds the notes themselves, so it needs no reading: score_id {score_id} is ready for draft_analysis."
NEEDS_NO_READING_STATUS = "Your file already holds the notes, so nothing has to be read. The analysis comes next."


async def needs_no_reading(score: bytes, person: str | None, source: str) -> CallToolResult:
    await anyio.to_thread.run_sync(require_notes, score)
    code, refused = await counted_score(score, person, source)
    if refused:
        log("limit", tool="read_pdf", platform=source, per=refused)
        return error_result(new_score_refused(refused))
    log("read_pdf", platform=source)
    return reading_status(NEEDS_NO_READING.format(score_id=code), NEEDS_NO_READING_STATUS)


ONLY_ONE_PHOTO = ("Note for the user, if they sent more than one photo: \"I can read one photo per piece for now, so I used only this one. "
                  "For several pages, please send them together as one PDF.\"\n")
PICTURE_NEXT_STEP = (". A new picture may work: taken straight from above in bright, even light, with the paper flat, one whole page in "
                     "the frame and nothing lying on the notes. A PDF or a MusicXML file (.mxl or .musicxml) works too.")
UNGROUPED_NEXT_STEP = (". A picture that shows the left edge of every line, with some empty paper beside it, may work. A PDF made by a music "
                       "program or a MusicXML file (.mxl or .musicxml) works too.")
PICTURE_NEXT_STEPS = {pictures.UNREAD: PICTURE_NEXT_STEP, pictures.UNGROUPED: UNGROUPED_NEXT_STEP}
PICTURE_CAREFULLY = (" The careful reading is also possible, because the chat reads the picture itself: careful_reading takes the "
                     "reading id {reading} after the user's yes to it.")
PICTURE_CAREFULLY_ELSEWHERE = (" If the user can choose Medium in a menu next to the message box, the careful reading is also possible, because "
                               "the chat reads the picture itself: for that they choose it and ask {app} for the careful reading.")


async def read_pdf_data(data: bytes, source: str, route: str | None, tool: str, chosen: str = "") -> CallToolResult:
    result = await reading_of(data, source, route, tool, chosen)
    if source in CAREFUL_PLATFORMS and any(unread in result.content[-1].text for unread in PICTURE_NEXT_STEPS) \
            and not await anyio.to_thread.run_sync(pdf_reader.too_small_to_read, data):
        reading = await anyio.to_thread.run_sync(question_id, source, caller(), chosen, hashlib.sha256(data).hexdigest())
        offer = PICTURE_CAREFULLY if asks_first(source, route) else PICTURE_CAREFULLY_ELSEWHERE
        result.content[-1].text += offer.format(reading=reading, app=CHATGPT_APP_NAME)
    return result


async def reading_of(data: bytes, source: str, route: str | None, tool: str, chosen: str) -> CallToolResult:
    digest = hashlib.sha256(data).hexdigest()
    await anyio.to_thread.run_sync(store.add, printed_key(digest), data)
    card_key = card_of(digest, await anyio.to_thread.run_sync(for_homr, data))
    if question := await question_first(data, digest, card_key, source, route, tool, chosen):
        return question
    if card := await anyio.to_thread.run_sync(store.get, card_key):
        card = json.loads(card)
        log(tool, platform=source, pages=card["pages"], cached="card")
        card.setdefault("of_pages", len((await anyio.to_thread.run_sync(pdf_reader.open_pdf, data)).pages))
        await anyio.to_thread.run_sync(store.put, reading_key(card["score_id"]), json.dumps({"pages": card["of_pages"], "pdf_digest": digest}).encode())
        return await pdf_card_result(card, tool, source)
    if failed := await failed_for_good(card_key):
        unread = failed["unread"]
        log(tool, platform=source, outcome="user_error", error=failed["error"], reference=unread["reference"], cached="unread")
        return unread_result(unread, source)
    person, arrived_at = caller(), time.time()
    starter_wait = STARTER_WAIT if source != "claude" else SAME_FILE_WAIT
    while True:
        if not person or card_key in pdfs_reading or await turn_is_free(person, card_key):
            async with claiming:
                started_here = card_key not in pdfs_reading
                if started_here:
                    token, elsewhere = await claim_read(card_key)
                    if token is not None:
                        reads_held[card_key] = token
                    if token is not None and person and not await take_turn(person, card_key, token):
                        reads_held.pop(card_key, None)
                        await release_read(card_key, token)
                        token = LOST_TURN
                if started_here and token not in (None, LOST_TURN):
                    work = contextvars.copy_context()
                    work.run(current_call.set, None)
                    work.run(draft.timings.set, None)
                    task = asyncio.create_task(started_read(data, digest, source, card_key, token, tool == "read_pdf", person), context=work)
                    pdfs_reading[card_key] = task, time.time()
                    task.add_done_callback(lambda _: pdfs_reading.pop(card_key, None))
            if not (started_here and token == LOST_TURN):
                break
        if card := await anyio.to_thread.run_sync(store.get, card_key):
            card = json.loads(card)
            log(tool, platform=source, pages=card["pages"], cached="card")
            return await pdf_card_result(card, tool, source)
        if time.time() - arrived_at >= min(SAME_FILE_WAIT, starter_wait):
            log(tool, platform=source, reading=True, waiting_turn=True)
            return reading_status(WAITING_FOR_TURN.format(again=CALL_AGAIN[tool]), WAITING_FOR_TURN_STATUS)
        await anyio.sleep(POLL_SECONDS)
    remaining = max(starter_wait - (time.time() - arrived_at), 0)
    if started_here and token is None:
        return await wait_for_other_machine(card_key, elsewhere, source, tool, min(SAME_FILE_WAIT, remaining))
    task, since = pdfs_reading[card_key]
    with anyio.move_on_after(min(starter_wait if started_here else SAME_FILE_WAIT, remaining)):
        await asyncio.shield(task)
    if not task.done():
        log(tool, platform=source, reading=True)
        return still_reading(since, tool)
    result, details = task.result()
    if started_here and (timings := draft.timings.get()) is not None:
        timings.update({name: value for name, value in details.get("timings_ms", {}).items() if name != "total"})
    if details["outcome"] == "server_error":
        current_call.get().update(event=tool, platform=source, outcome="server_error",
                                  reference=details["reference"], stack_trace=details["stack_trace"])
        return result
    if "reference" in details:
        current_call.get()["reference"] = details["reference"]
    if details.get("limit"):
        log("limit", tool=tool, platform=source, pages=details.get("pages"))
    else:
        log(tool, platform=source, outcome=details["outcome"],
            **{key: details[key] for key in ("busy", "error") if key in details})
    return await pdf_card_result(result, tool, source) if isinstance(result, dict) else result


async def published_reading(score: bytes) -> str | None:
    try:
        return await anyio.to_thread.run_sync(publish, await in_turn(jobs.export_musicxml, score, {"annotations": []}), "musicxml")
    except Exception as error:
        log("read_pdf", export_error=type(error).__name__)
        return None


def for_homr(data: bytes) -> bool:
    if not HOMR_READS_SCANS:
        return False
    try:
        return pdf_reader.is_scan(pdf_reader.open_pdf(data))
    except Exception:
        return False


def reader_version(homr: bool) -> str:
    return read_homr.READER if homr else pdf_reader.READER


def card_of(digest: str, homr: bool = False) -> str:
    return f"scores/pdf-card-{reader_version(homr)}-{digest}.json"


def card_of_record(pdf: dict) -> str:
    return pdf.get("quick" if "quick" in pdf else "card") or card_of(pdf["digest"])


def marker_of(card_key: str) -> str:
    return card_key.replace("pdf-card-", "pdf-reading-")


def failure_of(card_key: str) -> str:
    return card_key.replace("pdf-card-", "pdf-failed-")


async def claim_read(card_key: str) -> tuple[str | None, float]:
    token, now = secrets.token_hex(8), time.time()
    mine = json.dumps({"token": token, "started": now}).encode()
    for _ in range(2):
        await anyio.to_thread.run_sync(store.add, marker_of(card_key), mine)
        found = json.loads(await anyio.to_thread.run_sync(store.get, marker_of(card_key)) or b"{}")
        if found.get("token") == token:
            return token, now
        if now - found.get("started", 0) <= READ_MARKER_SECONDS:
            return None, found["started"]
        await release_read(card_key, found.get("token"))
    return None, now


def person_reading(person: str) -> str:
    return f"scores/pdf-person-{person}.json"


async def turn_holder(person: str) -> tuple[dict, int]:
    found, version = await anyio.to_thread.run_sync(store.get_versioned, person_reading(person))
    return json.loads(found or b"{}"), version


async def holds_turn(holder: dict, card_key: str) -> bool:
    if holder.get("card") in (None, card_key):
        return False
    found = json.loads(await anyio.to_thread.run_sync(store.get, marker_of(holder["card"])) or b"{}")
    return found.get("token") == holder.get("token") and time.time() - found.get("started", 0) <= READ_MARKER_SECONDS


async def turn_is_free(person: str, card_key: str) -> bool:
    holder, _ = await turn_holder(person)
    return not await holds_turn(holder, card_key)


async def take_turn(person: str, card_key: str, token: str) -> bool:
    holder, version = await turn_holder(person)
    if await holds_turn(holder, card_key):
        return False
    turn = json.dumps({"card": card_key, "token": token}).encode()
    return await anyio.to_thread.run_sync(store.put_if, person_reading(person), turn, version)


async def give_up_turn(person: str, token: str) -> None:
    holder, version = await turn_holder(person)
    if holder.get("token") == token:
        await anyio.to_thread.run_sync(store.put_if, person_reading(person), b"{}", version)


def release_marker(card_key: str, token: str | None) -> None:
    found = json.loads(store.get(marker_of(card_key)) or b"{}")
    if found.get("token") == token:
        store.delete(marker_of(card_key))


async def release_read(card_key: str, token: str | None) -> None:
    await anyio.to_thread.run_sync(release_marker, card_key, token)


def release_reads_at_shutdown() -> None:
    released, failed = 0, 0
    for card_key, token in list(reads_held.items()):
        reads_held.pop(card_key, None)
        try:
            release_marker(card_key, token)
            released += 1
        except Exception:
            failed += 1
    if released or failed:
        write_line({"severity": "WARNING", "message": "released reads at shutdown", "reads": released, "failed": failed})


class HttpServer(uvicorn.Server):
    def handle_exit(self, sig, frame) -> None:
        asyncio.get_running_loop().call_soon_threadsafe(release_reads_at_shutdown)
        super().handle_exit(sig, frame)


async def wait_for_other_machine(card_key: str, since: float, source: str, tool: str, wait: float) -> CallToolResult:
    with anyio.move_on_after(wait):
        while True:
            if card := await anyio.to_thread.run_sync(store.get, card_key):
                log(tool, platform=source, other_machine=True)
                return await pdf_card_result(json.loads(card), tool, source)
            found = json.loads(await anyio.to_thread.run_sync(store.get, failure_of(card_key)) or b"{}")
            if found.get("at", 0) >= since:
                if found["error"] == "limit":
                    log("limit", tool=tool, platform=source, other_machine=True)
                else:
                    log(tool, platform=source, other_machine=True, outcome=found.get("outcome"),
                        **({"busy": True} if found["error"] == "busy" else {"error": found["error"]}))
                if found["error"] == "busy":
                    return busy(kept=caller() is not None)
                return unread_result(found["unread"], source) if "unread" in found else failure(found["text"], found.get("report"))
            await anyio.sleep(POLL_SECONDS)
    log(tool, platform=source, reading=True, other_machine=True)
    return still_reading(since, tool)


def unread_result(unread: dict, source: str) -> CallToolResult:
    photo = unread["reason"] in PICTURE_NEXT_STEPS
    said = unread["reason"] + PICTURE_NEXT_STEPS.get(unread["reason"], pdf_reader.NEXT_STEP)
    if source == "claude":
        return error_result(said)
    return failure(UNREAD_PDF + said + CARD_SHOWS_PROBLEM,
                   {"text": said if photo else f"{unread['reason']}." if unread["too_small"] else UNREAD_PDF_FOR_CARD,
                    "reference": unread["reference"]})


class ReadNotTaken(Exception):
    pass


async def started_read(data: bytes, digest: str, source: str, card_key: str,
                       token: str, arrived: bool, person: str | None) -> tuple[dict | CallToolResult, dict]:
    if OWN_ADDRESS:
        reads_held.pop(card_key, None)
        try:
            return await read_in_its_own_request(data, source, token, arrived, person)
        except ReadNotTaken as refused:
            write_line({"severity": "WARNING", "message": "read_pdf_work was not taken as a request of its own; reading here",
                        "reason": str(refused), **ours()})
        except Exception:
            details = {"event": "read_pdf_work", "platform": source, **ours(), "stack_trace": traceback.format_exc(),
                       "reference": secrets.token_hex(4)}
            try:
                outcome = await recorded(data, digest, card_key, our_error(details["reference"], "read_pdf", source),
                                         "server_error", details, {}, time.perf_counter(), None)
            finally:
                if person:
                    await give_up_turn(person, token)
            write_read_line(details)
            return outcome
    return await pdf_work(data, digest, source, card_key, token, arrived, person)


async def read_in_its_own_request(data: bytes, source: str, token: str, arrived: bool,
                                  person: str | None) -> tuple[dict | CallToolResult, dict]:
    asked = {"x-read-source": source, "x-read-token": token, "x-read-arrived": str(int(arrived)),
             **({"x-read-person": person} if person else {}), **({"x-proxy-key": PROXY_KEYS[0].decode()} if PROXY_KEYS else {}),
             **({"x-own-test": "1", "x-own-ui-domain": name} if (name := own_ui_domain_name.get()) else {})}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(REQUEST_SECONDS, connect=10)) as client:
            for _ in range(OWN_MACHINE_TRIES):
                answer = await client.post(f"{OWN_ADDRESS}/read-work", content=data, headers={**asked, "x-read-machine": MACHINE})
                if answer.status_code != ANOTHER_MACHINE:
                    break
            else:
                answer = await client.post(f"{OWN_ADDRESS}/read-work", content=data, headers=asked)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.UnsupportedProtocol, httpx.InvalidURL) as error:
        raise ReadNotTaken(type(error).__name__) from error
    if answer.status_code in READ_NOT_TAKEN:
        raise ReadNotTaken(f"status {answer.status_code}")
    answer.raise_for_status()
    sent = answer.json()
    return sent["card"] or CallToolResult.model_validate(sent["refusal"]), sent["details"]


async def pdf_work(data: bytes, digest: str, source: str, card_key: str,
                   token: str, arrived: bool, person: str | None) -> tuple[dict | CallToolResult, dict]:
    details = {"event": "read_pdf_work", "platform": source, **ours()}
    timings = {}
    current_call.set(details)
    draft.timings.set(timings)
    reads_held[card_key] = token
    started = time.perf_counter()
    try:
        async with verovio_request(pdf_reader.TIMEOUT):
            outcome = await pdf_outcome(data, digest, source, card_key, details, timings, started, arrived, person)
        write_read_line(details)
        return outcome
    finally:
        reads_held.pop(card_key, None)
        await release_read(card_key, token)


async def pdf_outcome(data: bytes, digest: str, source: str, card_key: str, details: dict,
                      timings: dict, started: float, arrived: bool, person: str | None) -> tuple[dict | CallToolResult, dict]:
    unread = None
    try:
        result = await read_pdf_card(data, digest, source, arrived, person)
        if isinstance(result, dict):
            await anyio.to_thread.run_sync(store.put, card_key, json.dumps(result).encode())
        outcome = "ok" if isinstance(result, dict) else "limit" if details.get("limit") else "busy" if details.get("busy") else "user_error"
    except pdf_reader.ReadError as error:
        details.update(error=type(error).__name__, passes=error.passes or None, reason=str(error),
                       reference=secrets.token_hex(4))
        unread = {"reason": str(error), "too_small": isinstance(error, pdf_reader.ScanTooSmall),
                  "reference": details["reference"], "final": error.lasting}
        result = unread_result(unread, source)
        outcome = "user_error"
    except verovio_workers.WorkersBusy:
        details["busy"] = True
        result = busy(kept=person is not None)
        outcome = "busy"
    except Exception as error:
        if isinstance(error, verovio_workers.VerovioFailed):
            details["verovio"] = error.reason
        details.update(stack_trace=traceback.format_exc(), reference=secrets.token_hex(4))
        result = our_error(details["reference"], "read_pdf", source)
        outcome = "server_error"
    return await recorded(data, digest, card_key, result, outcome, details, timings, started, unread)


async def recorded(data: bytes, digest: str, card_key: str, result: dict | CallToolResult, outcome: str, details: dict,
                   timings: dict, started: float, unread: dict | None) -> tuple[dict | CallToolResult, dict]:
    if "reference" in details:
        details["digest"] = digest
        try:
            await anyio.to_thread.run_sync(store.put, f"failed/{digest}.pdf", data)
        except Exception:
            details["failed_copy_lost"] = True
    if not isinstance(result, dict):
        failed = {"at": time.time(), "error": details.get("error", outcome), "outcome": outcome,
                  "text": result.content[0].text, "report": (result.meta or {}).get("report"),
                  **({"unread": unread} if unread else {})}
        await anyio.to_thread.run_sync(store.put, failure_of(card_key), json.dumps(failed).encode())
    timings["total"] = round((time.perf_counter() - started) * 1000)
    details["outcome"] = outcome
    details["timings_ms"] = timings
    return result, details


def write_read_line(details: dict) -> None:
    outcome = details["outcome"]
    write_line({**details, "severity": SEVERITY[outcome], "message": f"read_pdf_work {outcome}"})


async def read_pdf_card(data: bytes, digest: str, source: str, arrived: bool, person: str | None) -> dict | CallToolResult:
    homr = await anyio.to_thread.run_sync(for_homr, data)
    photo = await anyio.to_thread.run_sync(fact_of_pdf, pictures.is_photo, data)
    cache_key = f"scores/pdf-{reader_version(homr)}-{digest}.json"
    cached = await anyio.to_thread.run_sync(store.get, cache_key)
    passes = None
    if cached:
        reading = json.loads(cached)
    else:
        pages = len((await anyio.to_thread.run_sync(pdf_reader.open_pdf, data)).pages)
        if pdf_lock.locked():
            log("read_pdf_work", busy=True)
            return busy(kept=person is not None)
        async with pdf_lock:
            new = arrived and not await sent_before(person, data)
            sent = data
            refused = await take_score(person, source) if new else None
            read = []
            if not refused and await room_left("pdf_page"):
                try:
                    read, no_music = await anyio.to_thread.run_sync(pdf_reader.pages_to_read, data)
                except Exception:
                    if new:
                        await give_back_score(person, source)
                    raise
            if not refused and not (read and await take("pdf_page", source, len(read))):
                if new:
                    await give_back_score(person, source)
                refused = "pages"
            if refused:
                log("read_pdf_work", limit=refused, pages=len(read))
                return error_result(new_score_refused(refused) + (KEPT_UNTIL_THEN if person else ""))
            try:
                if len(read) < pages:
                    data = await anyio.to_thread.run_sync(pdf_reader.only_pages, data, read)
                log("read_pdf_work", **await anyio.to_thread.run_sync(pdf_reader.file_facts, data))
                async with heavy_work:
                    with stage("omr"):
                        result = await anyio.to_thread.run_sync(
                            pictures.read_photo if photo else (read_homr if homr else pdf_reader).read_pdf, data)
            except pdf_reader.ReadError:
                if new:
                    await give_back_unread(person, source)
                raise
            except Exception:
                if new:
                    await give_back_score(person, source)
                raise
        passes = result.passes
        reading = {"score_id": secrets.token_hex(8).upper(), "pages": result.pages, "scan": result.scan,
                   "skipped": [read[page - 1] for page in result.skipped], "of_pages": pages,
                   "low_resolution": result.low_resolution, "read_pages": read, "no_music": no_music,
                   "refused": pdf_reader.pages_refused(passes, result.skipped),
                   "late": [read[page - 1] for page in pdf_reader.pages_late(passes, result.skipped)]}
        await anyio.to_thread.run_sync(store.put, f"scores/{reading['score_id']}", result.musicxml)
        await anyio.to_thread.run_sync(store.put, cache_key, json.dumps(reading).encode())
        if new:
            await remember_sent(person, sent, reading["score_id"])
    score, _ = await fetch_given_score(None, reading["score_id"])
    with stage("render"):
        card = await in_turn(jobs.reading_card, score, reading, photo, READING_SHOWN + (PHOTO_WARNING if photo else ""))
    score, score_id = card.score, reading["score_id"] + ("NP" if card.renumbered else "N")
    await anyio.to_thread.run_sync(store.put, f"scores/{score_id}", score)
    notice = card.notice + pdf_reader.unread_pages(reading.get("read_pages", list(range(1, reading["pages"] + 1))), reading.get("no_music", []),
                                                   reading.get("of_pages", reading["pages"]), CAREFUL_PAGES)
    await anyio.to_thread.run_sync(store.put, shaded_key(score_id), json.dumps(card.shaded).encode())
    if homr and not photo and pdf_reader.unusable(len(card.shaded), card.bars, reading.get("refused", 0), reading["pages"]):
        await anyio.to_thread.run_sync(store.put, unusable_key(score_id), b"[]")
    more_pages = card.page_count > CARD_PAGES
    if more_pages:
        notice += f" This shows the first {CARD_PAGES} pages; download the PDF to check the rest."

    with stage("publish"):
        image_url, pdf_url = await anyio.to_thread.run_sync(lambda: (publish(card.image, "png"), publish(card.pdf, "pdf")))
        musicxml_url = await published_reading(score)
    log("read_pdf_work", pages=reading["pages"], scan=reading["scan"], skipped=reading["skipped"], no_music=reading.get("no_music"), cached=bool(cached),
        passes=passes, bars=card.bars, bars_shaded=len(card.shaded))
    await anyio.to_thread.run_sync(store.put, reading_key(score_id), json.dumps({"pages": reading.get("of_pages", reading["pages"]), "pdf_digest": digest}).encode())
    return {"score_id": score_id, "pages": reading["pages"], "of_pages": reading.get("of_pages", reading["pages"]), "scan": reading["scan"], "measures": card.measures, "bars": card.bars, "notice": notice, **({"read_by_homr": True} if read_by_homr(xml_text(score)) else {}), **({"photo": True} if photo else {}), "image_url": image_url,
            "pdf_url": pdf_url, **({"musicxml_url": musicxml_url} if musicxml_url else {}), "more_pages": more_pages, "shaded_bars": card.shaded_names, "shaded_on_card": card.on_card, "page_images": [base64.b64encode(png).decode() for png in card.pages]}


ALLOWANCE_FOR_TWO_PAGES = "about a fifth of a ChatGPT Plus plan's five-hour usage allowance"
WHERE_USAGE_SHOWS = "Settings, then Usage, shows how much you have left."
CAREFUL_COST = {"claude": "takes about {minutes} minutes with one helper per page on Sonnet at high effort, uses a lot "
                          "of your plan's usage allowance (as a guide, a 10-page piece can use most of a five-hour allowance "
                          "on a standard paid plan),",
                "other": "takes about {minutes} minutes, far longer than the quick one, and uses a lot of your plan: 2 pages can use " + ALLOWANCE_FOR_TWO_PAGES + "."}
CAREFUL_PAGES = careful_pages.MOST_PAGES
CAREFUL_GROUP = {"claude": 6, "other": 2}
CAREFUL_MINUTES = {"claude": ((6, "15 to 25"), (12, "30 to 50"), (18, "45 to 75"), (CAREFUL_PAGES, "60 to 100")),
                   "other": ((CAREFUL_PAGES, "5 to 10"),)}
IF_THE_CHAT_GOES_QUIET = ("A faint or crowded page can take longer. If nothing has come after that time, the chat may have stopped: "
                          "write 'continue' and I carry on from where the reading was.")
CAREFUL_STARTING = {
    source: ("Before the first step, once the user has said yes, tell them: \"The careful reading is starting. "
             "For this piece it should take about {minutes} minutes, and little shows while it works; I'll come back "
             "with the result." + quiet + "\"\n")
    for source, quiet in (("claude", " " + IF_THE_CHAT_GOES_QUIET), ("other", ""))}
CAREFUL_STARTING_IN_GROUPS = {
    "claude": (
        "Before the first step, once the user has said yes, tell them: \"The careful reading is starting. For this piece it "
        "should take about {minutes} minutes. I read {group} pages at a time and tell you after each group which pages are done. "
        + IF_THE_CHAT_GOES_QUIET + "\"\n"),
    "other": (
        "Before the first step, once the user has said yes, tell them: \"The careful reading of {now} is starting. "
        "It should take about {minutes} minutes, and little shows while it works. I'll come back with the analysis of these "
        "pages and ask before I read more.\"\n")}
RUNS_A_TOOL = "It downloads and runs a small measuring tool from Sheet Music Analysis in this chat."
CAREFUL_WARNING = {"claude": "A careful reading of {pages} {cost} and uses a small measuring tool from Sheet Music Analysis.",
                   "other": "A careful reading of {pages} {cost} " + WHERE_USAGE_SHOWS + " " + RUNS_A_TOOL}
CAREFUL_WARNING_PART_BY_PART = (
    "A careful reading goes {group} pages at a time, because it uses a lot of your plan: each {group} pages take about {minutes} "
    "minutes, far longer than the quick one, and can use " + ALLOWANCE_FOR_TWO_PAGES + ". " + WHERE_USAGE_SHOWS + " Your score has "
    "{pages}; I show you the analysis of the first {group} and ask before I read more. " + RUNS_A_TOOL)
CAREFUL_QUESTION = (
    "This PDF is not read yet: it has {count}, {kind}. No score_id exists for it yet.\n"
    "Question for the user, before any reading: \"Your score can be read in two ways. The careful reading is "
    "recommended: it is more accurate, because the chat reads each page itself. {warning} The quick reading takes about "
    "a minute a page or less, but it makes more mistakes, and not all of them are shaded.{first_only}{begun} Shall I read it "
    "carefully, or quickly?\"\n"
    "A yes to the careful reading is the user's request for careful_reading with the reading id {reading}. Any other "
    "answer is a request for the quick reading: {again} reads the PDF.{without_a_sandbox}"
)
BEGUN_BEFORE = " A careful reading of this file was started before; what it has of {pages} is kept, and it would go on from there."
WITHOUT_A_SANDBOX = {"claude": "", "other": " In a chat without a code sandbox the quick reading follows at once."}
QUESTION_STATUS = "Your score is not read yet: the chat asks whether to read it carefully or quickly."
QUICK_FIRST_PAGES = " The quick reading takes only the first {count} pages."
READ_CAREFULLY = ("This PDF has been read carefully already: score_id {score_id} is that reading, ready for "
                  "draft_analysis.")
READ_CAREFULLY_BEFORE = (" It is that reading as it was finished, without corrections made since. If the user wants the file read anew: chosen once more "
                         "on choose_score's card, it is, and the question careful or quick is asked again.")
READ_CAREFULLY_STATUS = "Your score has already been read carefully{only_part}."
CHOOSE_MEDIUM = "If you can choose Medium in a menu next to the message box, choose it and ask {app} here for the careful reading"
CAREFUL_HOW_TO_START = (
    "Note for the user: \"This {drawn} rests on a quick reading of your score, which can have mistakes that are not shaded. "
    + CHOOSE_MEDIUM + ": it is more accurate, but takes longer and uses a lot of your plan.\""
)
ONE_EXTRA = ("\nThe reply ends with one extra: {extra}. Whatever else is due of the card's downloads, the part-writing check, the piano "
             "version (each once per conversation) and a closer look comes in a later reply.\n")
PART_WRITING_OFFER = ("the offer, if this chat has not made it yet, of the check of the part writing that the notes hold "
                      "(their PART-WRITING CHECK section), in one sentence")
CLOSER_LOOK = "that the user can ask for a closer look at any bars"
PIANO_VERSION = "the offer, if this chat has not made it yet, of a piano version on two staves, which is easier to read (piano=true)"
MOST_STAVES_WITHOUT_AN_OFFER = 4
PDF_NOT_READ_YET = ("This id names a PDF that is not read yet, not a score: careful_reading takes it after the user's "
                    "yes to the careful reading; otherwise {again} reads it and returns a score_id.")
PDF_ID_HAS_A_READING = "This id names a PDF, not a score: its {kind} reading is score_id {score_id}, the one the tools take."
PDF_ID_WITHOUT_A_SCORE = ("This id names a PDF, not a score, and its quick reading has returned no score_id yet: {again} "
                          "says where it stands.")
PDF_ID_UNREADABLE = ("This id names a PDF, not a score, and there is no quick reading of it: it could not read this PDF. "
                     "careful_reading takes this id after the user's yes to the careful reading.")
NO_QUICK_AT_ALL = "there is no quick reading: it could not read this PDF"
PDF_FACTS = ("quick", "yes", "careful")
ASKED_FOR_SECONDS = 3600
ONE_PAGE_PER_HELPER = (
    "{helpers} Each helper's brief: \"Call look_at_page with score_id {score_id}, page N and step instructions, and do "
    "exactly what its answer says. Your page is page N of the PDF's {pages}. Your whole answer is your page's note list.\" Where no "
    "helpers can be started, the pages are read in the chat itself, one at a time, the same way, and the user is told "
    "that no helpers were available, so it will take several times longer than the time named. Only what is printed counts: the reading uses neither a web search for the piece "
    "nor a remembered version of it. The chat stays in this turn until every helper has answered: helpers still at work when a "
    "turn ends can be stopped, and their pages are lost.\n"
)
CAREFUL_STEPS_WITH_TOOLS = (
    "Steps for the careful reading of the user's PDF ({pages}), in order, with this app's look_at_page tool; no code "
    "sandbox, download or script is needed.{limit}\n"
    "1. One reader for each page: a separate helper (a subagent) for each page, all at the same time where possible. "
    + ONE_PAGE_PER_HELPER +
    "2. Hand in: when every helper has answered, use_careful_reading takes this careful reading's own score_id "
    "({score_id}) and, as pages, each helper's answer in full, unchanged (a NOT READ answer too), without any page "
    "whose helper answered NO MUSIC. A helper that stops without a note list is answered for: its page is handed in as "
    "NOT READ page=N: the helper stopped; the server then builds that page from the last list its helper checked without "
    "an error, if there is one and at least one other page was handed in or no quick reading exists. It returns a new score_id for the careful reading."
)
CAREFUL_STEPS_IN_GROUPS = (
    "Steps for the careful reading of the user's PDF ({pages}), in order, with this app's look_at_page tool; no code "
    "sandbox, download or script is needed.{limit}\n"
    "1. One reader for each page, {group} pages at a time: first {now}, with a separate helper (a subagent) for "
    "each page, all at the same time where possible. The next group starts after this one is handed in. "
    + ONE_PAGE_PER_HELPER +
    "2. Hand in each group: when the group's helpers have answered, use_careful_reading takes this careful reading's own score_id "
    "({score_id}) and, as pages, each of these helpers' answers in full, unchanged (a NOT READ answer too); for a helper "
    "that answered NO MUSIC, NO MUSIC page=N. A helper that stops without a note list is answered for: its page is handed "
    "in as NOT READ page=N: the helper stopped; the server then builds that page from the last list its helper checked "
    "without an error, if there is one. The server keeps the pages of every group, builds one score from all of them "
    "and names the pages of the next group.\n"
    "3. Steps 1 and 2 are repeated for each group the server names, in the same turn. A score_id returned before the last group "
    "holds only part of the piece, so the analysis waits for the one returned when no page is left, unless the user asks to stop earlier."
)
SANDBOX_STEPS = (
    "Steps for the careful reading of the user's PDF ({pages}), in order, in the chat's code sandbox.\n"
    "1. The file: {file}\n"
    "2. The kit: in a working folder, download the three kit files into a folder named kit:\n"
    "   mkdir -p kit && for f in {files}; do {download}; done\n"
    "   The tool needs Python 3 with numpy, scipy, cv2 and pypdfium2; for any that is missing run "
    "pip install numpy scipy opencv-python-headless pypdfium2.\n"
    "3. The pages: python3 kit/notetool.py pages THE_PDF pages   writes pages/page1.png, pages/page2.png and so "
    "on.{limit}\n"
)
ONE_PAGE_FILE_PER_HELPER = (
    "{helpers} Each helper's brief: \"Read kit/reader.md and do exactly what it says. Your page is "
    "pages/pageN.png, page N of {pages}, so your first line says page=N. Write your result to pageN.n1.\" Where no helpers can be started, "
    "the pages are read in the chat itself, one at a time, following kit/reader.md for each, and the user is told "
    "that no helpers were available, so it will take several times longer than the time named. Only what is printed counts: the reading uses neither a web search for the "
    "piece nor a remembered version of it.\n"
)
UNTIL_THE_HAND_IN = (
    "\nThe chat stays in this turn until every helper has answered. Until use_careful_reading has returned a score_id, it tells the user only how far the reading is and nothing about "
    "the harmony, which would pass for the result. The quick reading takes the place of the careful one only when the "
    "user asks for it or a step cannot be done, and the user is told so. Of several PDFs, one is read; the next waits for the "
    "user's yes."
)
CAREFUL_STEPS = (
    SANDBOX_STEPS +
    "4. One reader for each page: a separate helper (a subagent) for each page, all at the same time where possible. "
    + ONE_PAGE_FILE_PER_HELPER +
    "5. Hand in: when every page file exists, use_careful_reading takes this careful reading's own score_id "
    "({score_id}) and, as pages, the full text of page1.n1, page2.n1 and so on, unchanged (a NOT READ file too), "
    "without any page whose helper wrote NO MUSIC. A page whose helper stopped without writing its file is handed in "
    "as NOT READ page=N: the helper stopped. It returns a new score_id for the careful reading."
    + UNTIL_THE_HAND_IN
)
CAREFUL_STEPS_PART_BY_PART = (
    SANDBOX_STEPS +
    "4. Only {now} for now, no other page: a separate helper (a subagent) for each page, at the same time where possible. "
    + ONE_PAGE_FILE_PER_HELPER +
    "5. Hand in: use_careful_reading takes this careful reading's own score_id ({score_id}) and, as pages, the full text of "
    "each of these page files, unchanged (a NOT READ file too); for a page whose helper wrote NO MUSIC, NO MUSIC page=N; for "
    "a helper that stopped without writing its file, NOT READ page=N: the helper stopped. The server keeps the pages and "
    "its answer says what comes next: the analysis of these pages, then a question to the user. Further pages are read only "
    "after the user's yes to that question, each time."
    + UNTIL_THE_HAND_IN
)
ATTACHED_PDF = ("the user's PDF in the sandbox. A PDF attached to this chat is already there; if it is not, the user can attach the "
                "same PDF to the chat.")
PDF_OF_THE_PICTURE = ("the user's picture as the PDF this server made of it, the file every step below uses: "
                      "curl -fsSL {address} -o picture.pdf")
ONLY_THE_FIRST_PAGES = " (a careful reading takes the first {count} with music)"
FIRST_PAGES_IN_GROUPS = " A careful reading takes the first {count} pages that have music."
HELPER_SETTINGS = {"claude": "Each helper runs on the Sonnet model at high effort.",
                   "other": "Each helper runs at the highest thinking setting available."}
KIT = HERE.parent / "kit"
KIT_FILES = ("notetool.py", "note_rules.py", "tool.md", "reader.md")
KIT_ELSEWHERE = os.environ.get("KIT_ELSEWHERE", "").rstrip("/")
CAREFUL_PLATFORMS = set(os.environ.get("CAREFUL_READING", "").split(","))
CAREFUL_TOOLS = {"careful_reading", "use_careful_reading", "look_at_page"}
ASK_BEFORE_THE_STEPS = {
    "claude": ("These steps are for after the user's yes to this question (unless they have already said yes to a careful "
               "reading in this chat), since they start helper agents: \"{warning} Shall I go ahead?\" If they say no, "
               "{otherwise}.\n"),
    "other": ("These steps are for after the user's yes to this question (unless they have already said yes to a careful "
              "reading in this chat), since they download and run a script and start helper agents: \"{warning} Shall I go "
              "ahead?\" If they say no, {otherwise}.\n"),
}
QUICK_STAYS, QUICK_FOLLOWS = ("the quick reading stays: score_id {score_id} is ready for draft_analysis",
                              "the quick reading follows: {again} reads the PDF")
NO_QUICK_READING = "there is no quick reading to use yet: {again} gives it"
CAREFUL_STAYS = "the earlier careful reading stays: score_id {score_id} is ready for draft_analysis"
QUICK_AS_IT_IS = "the quick reading stays as it is"
QUICK_ANALYSIS_GOES_AHEAD = ", and its analysis goes ahead now if it is not drawn yet"
NOT_A_PDF_READING = ("A careful reading is possible only for a PDF that has been sent to be read here, with that PDF's "
                     "reading id or the score_id of its quick reading.")
ALREADY_READ = ("This PDF's careful reading is under way: {kept} {are} read and kept, and these steps go on from there. "
                "What is kept is not read again.\n")
BEGUN = {
    "claude": ("This PDF's careful reading was started before. The notes its helpers had checked for {pages} are kept but may be incomplete: "
               "look_at_page gives them to that page's new helper, who goes on from them.\n"),
    "other": ("This PDF's careful reading was started before. Where the sandbox still holds a page file (pageN.n1) with a note list that a "
              "helper wrote for this PDF, it is kept{but}: a finished list is handed in as it is, and a new helper goes on from an unfinished one. "
              "A page whose file says NOT READ is read again by a new helper.\n")}
NOT_AS_IT_IS = ", except for {pages}, read again for the reason above"
FINISHED_ALREADY = ("The careful reading with this id is finished: score_id {score_id} is ready for draft_analysis. The steps below are for "
                    "another careful reading of the same PDF, only if the user asks for one.\n")
GO_ON_FROM = (
    "\n\n## Your page was begun before\n\nAnother helper stopped before it answered for page {page}. Below is the last note list it had checked. "
    "It fits the rules but can be incomplete or misread. Go on from it instead of starting again: compare every bar with the page, "
    "correct what differs, write what is missing, and answer with the whole list.\n\n{notes}")
CORRECTED_SO_FAR = (
    "These corrections were made to the pages read so far:\n{corrections}\n"
    "Question for the user, once and in plain words, only if this chat does not show what they said about them: which of these "
    "corrections are right? The answer to the next pages names them again, for correct_bars.\n")
A_CAREFUL_READING_ID = ("This id names a careful reading in progress, not a score: use_careful_reading takes it with the "
                        "pages the helpers read and returns the careful reading's score_id for analysis.")
CHATGPT_APP_NAME = os.environ.get("CHATGPT_APP_NAME") or "Sheet Music Analysis"
NEEDS_THE_AGENT = (
    "This ChatGPT turn cannot run the careful reading: it needs ChatGPT's agent, whose code sandbox reaches the "
    "internet and can start helper agents, and this turn's sandbox can do neither. No steps are given.\n"
    "Note for the user: \"The careful reading does not work with the present setting. " + CHOOSE_MEDIUM + ". If you cannot choose it, the "
    "quick reading is what I can give you here.\"\n"
    "Meanwhile {meanwhile}."
)
TOLD_AFTER_THE_ANALYSIS = "told-after-the-analysis"


def printed_key(digest: str) -> str:
    return f"scores/pdf-{digest}.pdf"


def measured_key(digest: str, page: int) -> str:
    return f"scores/pdf-{digest}-page{page}-{picture_check.kit_version()}.json"


async def picture_doubts(pdf: dict, pages: list[str], built: from_notes.HandIn, named: dict[int, str]) -> list[from_notes.Doubt]:
    numbers = [number for number in map(note_rules.page_number, pages) if number in built.bars]
    digest = pdf.get("digest") or pdf.get("pdf_digest")
    measured, not_measured, started = {}, {}, time.monotonic()
    for number in numbers if digest else []:
        if (known := await anyio.to_thread.run_sync(store.get, measured_key(digest, number))) is not None:
            measured[number] = json.loads(known)
    unmeasured = [number for number in numbers if number not in measured]
    data = unmeasured and digest and await anyio.to_thread.run_sync(store.get, printed_key(digest))
    if unmeasured and data:
        await anyio.to_thread.run_sync(verovio_workers.give_back)
        for number, systems in (await measuring.first(picture_check.measure_pages, data, unmeasured, DRAWING_WAIT)).items():
            if isinstance(systems, str):
                not_measured.setdefault(systems, []).append(number)
            else:
                measured[number] = systems
                await anyio.to_thread.run_sync(store.put, measured_key(digest, number), json.dumps(systems).encode())
    elif unmeasured:
        not_measured["no PDF copy"] = unmeasured

    def compared() -> tuple[list[from_notes.Doubt], int]:
        found, judged = [], 0
        for page in pages:
            if (number := note_rules.page_number(page)) in measured:
                try:
                    doubts, unjudged = picture_check.doubts(page, measured[number], number, built.written[number])
                except Exception as error:
                    not_measured.setdefault(type(error).__name__, []).append(number)
                    continue
                output_checks.not_judged(number, unjudged)
                found, judged = found + doubts, judged + (unjudged is None)
        return found, judged

    found, judged = await anyio.to_thread.run_sync(compared)
    for why, missed in not_measured.items():
        output_checks.not_run(picture_check.MEASURED, sorted(missed), why)
    log("use_careful_reading", pictures_judged=judged, pictures_unjudged=len(numbers) - judged,
        measuring_seconds=round(time.monotonic() - started, 1))
    return found


def reading_key(score_id: str) -> str:
    return f"scores/{clean_id(score_id)}.reading"


async def how_to_start(score_id: str, source: str, route: str | None, drawn: str) -> str:
    if source not in CAREFUL_PLATFORMS or route != "ordinary":
        return ""
    reading = await pdf_record(score_id)
    if "pdf_digest" not in reading:
        return ""
    told_for = current_chat.get() or f"pdf-{reading['pdf_digest']}"
    told = f"scores/{told_for}-{TOLD_AFTER_THE_ANALYSIS}-{caller() or ''}"
    if await anyio.to_thread.run_sync(store.get, told) is not None:
        return ""
    await anyio.to_thread.run_sync(store.put, told, b"")
    return CAREFUL_HOW_TO_START.format(drawn=drawn, app=CHATGPT_APP_NAME)


def asks_first(source: str, route: str | None) -> bool:
    return source in CAREFUL_PLATFORMS and route != "ordinary"


def question_id(source: str, person: str | None, chosen: str, digest: str) -> str:
    return pseudonym("/".join(("pdf", source, person or "", chosen, digest))).upper()


async def first_reading(source: str, chosen: str, digest: str) -> str:
    return await anyio.to_thread.run_sync(question_id, source, caller(), await first_sent(chosen), digest)


async def read_carefully_before(source: str, chosen: str, digest: str) -> str | None:
    first = await first_reading(source, chosen, digest)
    known = await anyio.to_thread.run_sync(store.get, fact_key(first, "careful"))
    if known is None or await partial_reading(known.decode()):
        return None
    told = fact_key(first, f"{known.decode()}-told")
    if (await anyio.to_thread.run_sync(store.get, told) or chosen.encode()) != chosen.encode():
        return None
    await anyio.to_thread.run_sync(store.put, told, chosen.encode())
    return known.decode()


def fact_key(code: str, fact: str) -> str:
    return f"{reading_key(code)}-{fact}"


async def pdf_record(code: str) -> dict:
    record = json.loads(await anyio.to_thread.run_sync(store.get, reading_key(code)) or b"{}")
    if "digest" in record:
        for fact in PDF_FACTS:
            if (known := await anyio.to_thread.run_sync(store.get, fact_key(code, fact))) is not None:
                record[fact] = known.decode()
    return record


async def keep_fact(code: str, fact: str, known: str = "") -> None:
    await anyio.to_thread.run_sync(store.put, fact_key(code, fact), known.encode())


async def keep_careful(pdf_id: str, pdf: dict, score_id: str) -> None:
    for reading in {pdf_id, pdf.get("first", pdf_id)}:
        await keep_fact(reading, "careful", score_id)


async def failed_for_good(card_key: str) -> dict | None:
    failed = json.loads(await anyio.to_thread.run_sync(store.get, failure_of(card_key)) or b"{}")
    return failed if (unread := failed.get("unread")) and unread["final"] else None


async def quick_score_id(pdf: dict) -> str | None:
    card = "quick" in pdf and await anyio.to_thread.run_sync(store.get, card_of_record(pdf))
    return json.loads(card)["score_id"] if card else None


async def pdf_id_answer(pdf: dict) -> str:
    if "careful" in pdf:
        return PDF_ID_HAS_A_READING.format(kind="careful", score_id=pdf["careful"])
    if score_id := await quick_score_id(pdf):
        return PDF_ID_HAS_A_READING.format(kind="quick", score_id=score_id)
    if await failed_for_good(card_of_record(pdf)):
        return PDF_ID_UNREADABLE
    return (PDF_ID_WITHOUT_A_SCORE if "quick" in pdf else PDF_NOT_READ_YET).format(again=pdf["again"])


async def question_first(data: bytes, digest: str, card_key: str, source: str, route: str | None, tool: str, chosen: str) -> CallToolResult | None:
    if source not in CAREFUL_PLATFORMS:
        return None
    asks = asks_first(source, route)
    reading = await anyio.to_thread.run_sync(question_id, source, caller(), chosen, digest)
    record, before = await pdf_record(reading), None
    if asks and (careful := record.get("careful") or (before := await read_carefully_before(source, chosen, digest))):
        log(tool, platform=source, cached="careful")
        partial = await partial_reading(careful)
        return reading_status(partial.get("warning", "") + READ_CAREFULLY.format(score_id=careful) + (READ_CAREFULLY_BEFORE if before else ""),
                              READ_CAREFULLY_STATUS.format(only_part=partial.get("caption", "")))
    if await anyio.to_thread.run_sync(store.get, fact_key(reading, "quick")) is not None:
        await keep_fact(reading, "quick", card_key)
        return None
    call = current_call.get() or {}
    just_asked = time.time() - max(record.get("asked", 0), float(record.get("yes") or 0)) < ASKED_FOR_SECONDS
    if not asks or just_asked or "yes" in record and not await pages_begun(reading, record):
        if asks:
            call["careful"] = "no"
        await keep_fact(reading, "quick", card_key)
        return None
    try:
        pdf = await anyio.to_thread.run_sync(pdf_reader.open_pdf, data)
        pages, scan = len(pdf.pages), await anyio.to_thread.run_sync(pdf_reader.is_scan, pdf)
        photo = pictures.is_photo(pdf)
    except Exception as error:
        call["first_look"] = type(error).__name__
        return None
    if scan and (too_small := await anyio.to_thread.run_sync(pdf_reader.too_small_to_read, data)):
        unread = {"reason": too_small, "too_small": True, "reference": secrets.token_hex(4)}
        log(tool, platform=source, outcome="user_error", error="ScanTooSmall", reason=unread["reason"], reference=unread["reference"], pages=pages)
        return unread_result(unread, source)
    question = {"pages": pages, "again": CALL_AGAIN[tool], "digest": digest, "asked": time.time(), "card": card_key,
                "file": await first_sent(chosen), "first": await first_reading(source, chosen, digest)}
    await anyio.to_thread.run_sync(store.put, reading_key(reading), json.dumps(question).encode())
    call.update(careful="asked", pages=pages, scan=scan)
    first_only = QUICK_FIRST_PAGES.format(count=pdf_reader.READ_PAGES) if pages > pdf_reader.READ_PAGES else ""
    begun = await pages_begun(reading, question)
    text = CAREFUL_QUESTION.format(begun=BEGUN_BEFORE.format(pages=careful_pages.page_runs(begun)) if begun else "", count=page_count(pages), kind="made from the user's picture" if photo else "a scan" if scan else "typeset", reading=reading,
                                   warning=careful_warning(pages, source), first_only=first_only, again=CALL_AGAIN[tool],
                                   without_a_sandbox=for_product(WITHOUT_A_SANDBOX, source))
    return structured_result(text + ("\n" + ONLY_ONE_PHOTO if photo else ""), {"status": QUESTION_STATUS})


def pages_named(numbers: list[int]) -> str:
    if len(numbers) == 1:
        return f"page {numbers[0]}"
    if len(numbers) > 2 and numbers == list(range(numbers[0], numbers[-1] + 1)):
        return f"pages {numbers[0]} to {numbers[-1]}"
    return f"pages {', '.join(map(str, numbers[:-1]))} and {numbers[-1]}"


def page_count(pages: int) -> str:
    return "1 page" if pages == 1 else f"{pages} pages"


def in_groups(pages: int, source: str) -> bool:
    return pages > for_product(CAREFUL_GROUP, source)


def careful_warning(pages: int, source: str) -> str:
    if source != "claude" and in_groups(pages, source):
        return CAREFUL_WARNING_PART_BY_PART.format(group=CAREFUL_GROUP["other"], minutes=careful_minutes(pages, source),
                                                   pages=page_count(pages) + (ONLY_THE_FIRST_PAGES.format(count=CAREFUL_PAGES) if pages > CAREFUL_PAGES else ""))
    read = (f"the first {CAREFUL_PAGES} pages with music of this piece's {page_count(pages)}" if pages > CAREFUL_PAGES
            else f"this piece's {page_count(pages)}")
    return for_product(CAREFUL_WARNING, source).format(pages=read, cost=for_product(CAREFUL_COST, source).format(
        minutes=careful_minutes(pages, source)))


def careful_minutes(pages: int, source: str) -> str:
    return next(minutes for most, minutes in for_product(CAREFUL_MINUTES, source) if min(pages, CAREFUL_PAGES) <= most)


async def pdf_card_result(card: dict, tool: str, source: str) -> CallToolResult:
    await remember_last_score(card["score_id"])
    more_pages = card.get("more_pages")
    shown = (f"the first {CARD_PAGES} pages of the engraved score read from their {card.get('of_pages', card['pages'])}-page PDF; the PDF has every bar"
             if more_pages else f"every bar of the engraved score read from their {card.get('of_pages', card['pages'])}-page PDF, in one image")
    text = (
        f"score_id: {card['score_id']}\n"
        f"The card shows the user {shown}. "
        f"The score has measures {card['measures']}.\n"
        "The reading is analysed and drawn as an attached MusicXML file is; it needs no check by the user first. "
        "Bars shaded in the reading stay shaded on the drawn page.\n"
        f"Note for the user about the reading (the card does not show it): \"{card['notice']}\"\n"
        + (WORDS_LEFT_OUT if card.get("read_by_homr") else "") + (ONLY_ONE_PHOTO if card.get("photo") else "")
    )
    go_on = f"score_id {card['score_id']} is ready for draft_analysis."
    return structured_result(
        f"{text}PDF of the engraved score: {card['pdf_url']}\n{go_on}",
        {"image_url": card["image_url"], "pdf_url": card["pdf_url"], **({"musicxml_url": card["musicxml_url"]} if "musicxml_url" in card else {}),
         "caption": f"What I read from your score, first {CARD_PAGES} pages" if more_pages else "What I read from your score, every bar",
         "title": "What I read from your score", "shaded_bars": card.get("shaded_on_card", card.get("shaded_bars", []))},
        images=tuple(ImageContent(type="image", data=png, mime_type="image/png") for png in card["page_images"]),
        meta={"offer_analysis": True} if source == "chatgpt" else None)




@apps.tool(
    resource_uri=PDF_CARD_URI,
    title="Read a chosen PDF of sheet music",
    description=(
        f"Reads the music from {PDF_OR_PHOTO} that choose_score or fetch_score gave a pdf_id for, and shows the user the engraved "
        "result in a card, with bars that may be misread shaded. Returns a score_id for draft_analysis and a note about "
        "the reading for the user; a PDF's first result may instead be a question about how to read it, without a "
        f"score_id. Only the first {pdf_reader.READ_PAGES} pages are read. Slurs are not read, because they are often "
        "misread from PDFs."
    ),
    annotations=stores("Read a chosen PDF of sheet music", again=True),
)
@observed
async def read_fetched_pdf(ctx: Context, pdf_id: str) -> CallToolResult:
    source = platform(ctx)
    code = clean_id(pdf_id)
    data = await anyio.to_thread.run_sync(store.get, f"scores/{code}.pdf")
    if data is None:
        if await anyio.to_thread.run_sync(store.get, f"scores/{code}") is not None:
            no_pdf = f"This file holds the notes themselves, so it needs no reading: score_id {code} is ready for draft_analysis."
        elif await anyio.to_thread.run_sync(store.get, f"scores/{code}.waiting") is not None:
            return waiting_for_choice("read_fetched_pdf", source)
        else:
            no_pdf = "No PDF has that pdf_id; PDFs are kept for 90 days. choose_score lets the user choose the PDF again."
        log("read_fetched_pdf", platform=source, error="ScoreError", reason=no_pdf)
        return error_result(no_pdf)
    result = await read_pdf_data(data, source, chatgpt_route(*request_parts(ctx)), "read_fetched_pdf", code)
    call = current_call.get() or {}
    if call.get("outcome") == "server_error":
        await give_back_paid(code, source, give_back_score)
    elif call.get("error") in UNREAD_ERRORS:
        await give_back_paid(code, source, give_back_unread)
    return result


UNREAD_ERRORS = {error.__name__ for error in (pdf_reader.ReadError, pdf_reader.ScanTooSmall)}


def paid_key(code: str) -> str:
    return f"limits/paid/{code}.json"


async def keep_paid(code: str, person: str | None) -> None:
    await anyio.to_thread.run_sync(store.put, paid_key(code), json.dumps({"day": today(), "person": person}).encode())


async def give_back_paid(code: str, source: str, give_back) -> None:
    code = await first_sent(code)
    raw, version = await anyio.to_thread.run_sync(store.get_versioned, paid_key(code))
    paid = json.loads(raw or b"{}")
    if paid.get("day") == today() and await anyio.to_thread.run_sync(store.put_if, paid_key(code), b"{}", version):
        await give_back(paid["person"], source)


CLAUDE_TOOLS = {"choose_score", "fetch_score", "read_fetched_pdf", "draft_analysis", "correct_bars", "render_analysis", "play",
                "draft_from_notes", "send_suggestion", "recognise_browser", "careful_reading", "use_careful_reading", "look_at_page"}
CLAUDE_ONLY_TOOLS = {"choose_score", "fetch_score", "read_fetched_pdf", "play", "draft_from_notes", "look_at_page",
                     "recognise_browser"}
NO_NOTE_LIST = (
    "No note list: draft_from_notes needs the compact note list (starting 'N1 div=') that the Sheet Music Analysis "
    "plugin's skill makes from the user's score file. Without the plugin, choose_score shows a card in which the "
    "user chooses their score file."
)
NOTES_FROM_LIST = (
    "This reply has no automatic draft analysis, by design; nothing failed. The analysis is made from the note list "
    "sent. Where the user asked for their own numerals to be checked and there is no STUDENT CHECK section, they are "
    "compared with the note list."
)
CLAUDE_HIDDEN_ARGUMENTS = {"draft_analysis": {"score_file"}}
CLAUDE_RESULT_CHARS = 100_000
IMAGES_LEFT_OUT = (
    "{count} image(s) were left out of this reply to keep it within Claude's size limit. The card shows the page to "
    "the user; where no card is shown, the links in this reply lead to the same pages."
)
QUESTION_FOR_USER = "Question for the user about their Roman numerals: "


def inline_definitions(schema: dict) -> dict:
    definitions = schema.get("$defs", {})

    def expand(node):
        if isinstance(node, list):
            return [expand(item) for item in node]
        if not isinstance(node, dict):
            return node
        rest = {key: expand(value) for key, value in node.items() if key not in ("$ref", "$defs", "discriminator")}
        if "$ref" in node:
            return {**expand(definitions[node["$ref"].rsplit("/", 1)[1]]), **rest}
        return rest

    return expand(schema)


def is_claude(ctx) -> bool:
    return client_of(getattr(ctx.request, "headers", None)) == "claude"


def without_arguments(schema: dict, hidden: set[str]) -> dict:
    return {**schema, "properties": {name: value for name, value in schema["properties"].items() if name not in hidden},
            "required": [name for name in schema.get("required", []) if name not in hidden]}


def with_claude_domain(meta: dict | None) -> dict | None:
    if not meta or "domain" not in meta.get("ui", {}):
        return meta
    return {**meta, "ui": {**meta["ui"], "domain": f"{name}.claudemcpcontent.com" if (name := own_ui_domain_name.get()) else CLAUDE_UI_DOMAIN}}


def with_its_text(result):
    if not isinstance(result, CallToolResult) or result.structured_content is None:
        return result
    text = "\n".join(part.text for part in result.content if isinstance(part, TextContent))
    return result.model_copy(update={"structured_content": {**result.structured_content, "message": text}})


def within_claude_limit(result):
    if not isinstance(result, CallToolResult):
        return result
    images = [item for item in result.content if isinstance(item, ImageContent)]
    left_out = 0
    while images and len(result.model_dump_json(by_alias=True, exclude_none=True)) > CLAUDE_RESULT_CHARS:
        result.content.remove(images.pop())
        left_out += 1
    if left_out:
        result.content.insert(len(images), TextContent(type="text", text=IMAGES_LEFT_OUT.format(count=left_out)))
    return result


class Server(MCPServer):
    async def _handle_list_tools(self, ctx, params):
        result = await super()._handle_list_tools(ctx, params)
        claude = is_claude(ctx)
        if claude:
            result.tools = [tool for tool in result.tools if tool.name in CLAUDE_TOOLS
                            and (tool.name not in CAREFUL_TOOLS or "claude" in CAREFUL_PLATFORMS)]
        else:
            result.tools = [tool for tool in result.tools if tool.name not in CLAUDE_ONLY_TOOLS]
        for tool in result.tools:
            tool.input_schema = inline_definitions(tool.input_schema)
            if claude and tool.name in CLAUDE_HIDDEN_ARGUMENTS:
                tool.input_schema = without_arguments(tool.input_schema, CLAUDE_HIDDEN_ARGUMENTS[tool.name])
            if claude and tool.name in CLAUDE_DESCRIPTIONS:
                tool.description = CLAUDE_DESCRIPTIONS[tool.name]
        return result

    async def _handle_call_tool(self, ctx, params):
        result = await super()._handle_call_tool(ctx, params)
        return within_claude_limit(with_its_text(result)) if is_claude(ctx) else result

    async def _handle_list_resources(self, ctx, params):
        result = await super()._handle_list_resources(ctx, params)
        if is_claude(ctx):
            for resource in result.resources:
                resource.meta = with_claude_domain(resource.meta)
        return result

    async def _handle_read_resource(self, ctx, params):
        result = await super()._handle_read_resource(ctx, params)
        if is_claude(ctx) and hasattr(result, "contents"):
            for content in result.contents:
                content.meta = with_claude_domain(content.meta)
        return result


SITE = "https://sheetmusicanalysis.com"


@apps.tool(
    resource_uri=PLAYER_URI,
    title="Play the score",
    description=(
        "Shows the user a small piano player in the chat, with play, pause and a seek bar, for when the user wants to "
        "hear the passage or score. Takes the score_id that choose_score, fetch_score, read_fetched_pdf or "
        "correct_bars gave and the bars to play as measure_range, e.g. \"1-8\" or \"16a-20\" (\"all\" plays the whole "
        "score, or the part that the score_id stands for when a very long score comes in parts; \"whole\" then plays all of it). It plays the score's tempo, dynamics, pedal marks and ornaments. tempo, in quarter notes per minute, "
        "is for a tempo word whose speed is unclear; the result then asks for it. play_id and notes are for older "
        "versions of the Sheet Music Analysis plugin (1.8.0 and earlier); current versions pass score_id."
    ),
    annotations=read_only("Play the score"),
)
@observed
async def play(ctx: Context, score_id: str | None = None, measure_range: str = "all", tempo: float | None = None,
               play_id: str | None = None, notes: str | None = None) -> CallToolResult:
    source = platform(ctx)
    try:
        if score_id:
            score, _ = await resolve_score(None, score_id, source)
            named = bars_asked(measure_range, score_id)
            index = await in_turn(jobs.marked_index, score)
            measures = index.numbers(named)
        else:
            measures = None
            if play_id and (stored := await anyio.to_thread.run_sync(store.get, f"scores/{clean_id(play_id)}.notes")):
                notes = stored.decode()
            elif play_id and not notes:
                return error_result(f"No passage has the play_id {play_id!r}; they are kept for 90 days. "
                                    "draft_from_notes gives a new one, or the note list can be passed as notes.")
            if not notes or not notes.lstrip().startswith("N1"):
                return error_result(NO_PLAY_NOTES)
            index = await in_turn(jobs.decode, notes)
        unclear = unclear_tempos(index, measures)
        if unclear and not tempo:
            bar, word = unclear[0]
            log("play", platform=source, measure_range=measure_range, legacy=not score_id, asked_tempo=True)
            return CallToolResult(content=[TextContent(type="text", text=(
                f"Question for the user: bar {bar} is marked '{word}' with a half-note beat, so how fast to play it is "
                "unclear; how fast do they want it? Their answer goes in tempo, in quarter notes per minute, with the "
                "same arguments."
            ))])
        performance = await in_turn(jobs.performance_text, index, measures, tempo)
    except UserError as error:
        log("play", platform=source, legacy=not score_id, **logged(error), outcome="user_error")
        return error_result(str(error))
    log("play", platform=source, measure_range=measure_range, legacy=not score_id)
    return structured_result("The user now has a player for this passage in the chat.",
                             {"performance": performance, "measures": played_bars(index, measures)})


def played_bars(index, measures: tuple[int, int] | None) -> list[int | str]:
    first, last = measures or (index.measures[0].number, index.measures[-1].number)
    return [index.measure(first).printed, index.measure(last).printed]


apps.add_html_resource(
    PLAYER_URI,
    (HERE / "player.html").read_text().replace("__SAMPLES__", f"{SITE}/piano/"),
    name="Score player",
    csp=ResourceCsp(connect_domains=[SITE]),
    domain=CLAUDE_UI_DOMAIN,
    prefers_border=True,
)


NO_PLAY_NOTES = (
    "Nothing to play: pass the score_id that choose_score, fetch_score, read_fetched_pdf or correct_bars gave. Older plugin "
    "versions pass the play_id that draft_from_notes returned, or the compact note list (starting 'N1 div=') as notes."
)


NOT_CHOSEN_YET = ("The user has not chosen their file in the card yet; the card's Choose your score button does "
                  "that.")


class NotChosenYet(ScoreError):
    pass


ENDINGS = (".mxl,.musicxml,.xml,.mid,.midi,audio/midi,.pdf,application/pdf"
           + ("".join(f",{','.join(picture.endings)},image/{kind}" for kind, picture in PICTURES.items()) if HOMR_READS_SCANS else ""))
ATTACHED_FILE_SENTENCE = (
    "I can't pass a file attached to the chat to the analysis tool, so please choose the same file again in the card below."
)


@apps.tool(
    resource_uri=UPLOAD_CARD_URI,
    title="Choose a score file",
    description=(
        f"Shows a small card in which the user chooses their score file, {FILES_TAKEN}, which goes straight to this server. "
        + (ONE_PHOTO if HOMR_READS_SCANS else "") + "Returns the id the file will be kept under. For when "
        "the user wants their score analysed or played and the conversation has no score_id or link for it yet; while a card "
        "shown earlier is still waiting for the file, that card still works. Files attached to the chat cannot reach "
        "this server, so this card is how an attached score gets here. A link to the score goes to fetch_score."
    ),
    annotations=stores("Choose a score file"),
)
@observed
async def choose_score(ctx: Context) -> CallToolResult:
    log("choose_score", platform=platform(ctx))
    code = secrets.token_hex(8).upper()
    await anyio.to_thread.run_sync(store.put, f"scores/{code}.waiting", OWN_TEST_CARD if ours() else b"")
    return structured_result(
        f"The user now sees a card in which to choose their score file, which will be kept under the id {code}. "
        "The file arrives when the user chooses it in the card, so the next step comes with their message that "
        f"they have chosen it. For a MusicXML or MIDI file (a name ending in .mxl, .musicxml, .xml, .mid or .midi), {code} is the score_id for "
        f"draft_analysis; for any other file it is the pdf_id for read_fetched_pdf ({PDF_NEXT}).\n"
        f"Note for the user, if they attached their score to the chat: \"{ATTACHED_FILE_SENTENCE}\"",
        {"upload_id": code})


apps.add_html_resource(
    UPLOAD_CARD_URI,
    (HERE / "upload-card.html").read_text().replace("__UPLOAD_URL__", f"{PUBLIC_BASE_URL}/upload").replace("__MOST_BYTES__", str(MAX_SCORE_BYTES))
    .replace("__FILES_TAKEN__", FILES_TAKEN[0].upper() + FILES_TAKEN[1:]).replace("__ENDINGS__", ENDINGS),
    name="Score file chooser",
    csp=ResourceCsp(connect_domains=[PUBLIC_BASE_URL]),
    domain=CLAUDE_UI_DOMAIN,
    prefers_border=True,
)


INSTRUCTIONS = (
    "Harmonic analysis of sheet music, drawn on the score. Usual sequence, in one turn: a score_id (" + ("PDFs and photos" if HOMR_READS_SCANS else "PDFs") + ": read_pdf "
    "or read_fetched_pdf first), draft_analysis, render_analysis. A PDF reading is analysed at once, unchecked by "
    "the user. No bars named: \"all\", drawn in one call; a very long piece comes in parts, one after the other.\n"
    "Result labels: \"Note for the user\": passed on with the analysis. \"Warning for the user\": opens that reply. "
    "\"Question for the user\": asked before going on. \"Offer for the user\": made once, at the reply's end; acted "
    "on after a yes.\n"
    "score_id and pdf_id are for tool calls only; replies do not show them to the user.\n"
    "Getting the score: in ChatGPT the user attaches it (MusicXML or MIDI as draft_analysis's score_file, " + PDF_OR_PHOTO + " to "
    "read_pdf). In Claude, choose_score shows a card for choosing the file and fetch_score takes a link; files "
    "attached to a Claude chat do not reach this server. In Claude, play shows a small piano player for a passage.\n"
    "Reading a PDF and analysing each take a minute or more and the user sees nothing meanwhile, so a short "
    "sentence before each says what is happening. A reading still in progress is picked up by calling the same "
    "tool again with the same file or pdf_id.\n"
    "Once per conversation: the card's downloads, by the card's names. The result of a drawing says how the reply ends.\n"
    "annotations.style is abrsm when the user mentions ABRSM, figured_bass when they ask for figured bass.\n"
    "Corrections: correct_bars shows the redrawn bars for the user to confirm against their copy; the new score_id "
    "is analysed after their yes, the old one stays in use after a no, and a correction the chat proposed is "
    "presented as its suggestion."
)


mcp = Server(
    "sheet-music-analysis",
    title="Sheet Music Analysis",
    website_url=SITE,
    icons=[
        Icon(src=f"{SITE}/icons/clef-for-light-512.png", mime_type="image/png", sizes=["512x512"], theme="light"),
        Icon(src=f"{SITE}/icons/clef-for-dark-512.png", mime_type="image/png", sizes=["512x512"], theme="dark"),
    ],
    instructions=INSTRUCTIONS,
    extensions=[apps],
)
del mcp._lowlevel_server._request_handlers["subscriptions/listen"]


DRAFT_ANALYSIS_USE = (
    "For a harmonic analysis of a score given as a MusicXML file (.mxl or .musicxml) or a MIDI file (.mid): Roman numerals, cadences, phrases, non-chord "
    "tones. Returns the score's notes beat by beat as a table, the method and annotation format for the analysis, "
    "and a score_id for render_analysis. student_analysis: the user's own Roman numerals for checking, as they typed "
    "them (\"m1 I, m2 V6, m3 beat 3 ii65 ...\"), with a beat only where the user gave one; the server places the "
    "others or returns a question for the user, whose answer goes in a second call. The word \"score\" means the "
    "numerals are written into their score file; the result then lists, for each of their labels, the notes at "
    "that beat and whether the numeral fits them. "
)
CLAUDE_SCORE_INPUT_HELP = (
    "score_id: the id that choose_score, fetch_score, read_fetched_pdf or correct_bars gave. The tool takes an id, "
    "not a file's contents; without a score_id, choose_score shows a card in which the user chooses their file."
)


@mcp.tool(
    title="Draft a harmonic analysis from a note list",
    description=(
        "For older versions of the Sheet Music Analysis plugin (1.8.0 and earlier), whose skill passes a compact "
        "note list starting 'N1 div=' that it made in Claude's code sandbox; current versions use choose_score. "
        "Drafts a harmonic analysis from that note list, passed unchanged as `notes`, and returns the draft with a "
        "play_id for play."
    ),
    annotations=stores("Draft a harmonic analysis from a note list"),
)
@observed
async def draft_from_notes(ctx: Context, notes: str, student_analysis: str | None = None) -> CallToolResult:
    source = platform(ctx)
    if not notes.lstrip().startswith("N1"):
        return error_result(NO_NOTE_LIST)
    started = time.time()
    try:
        texts = await in_turn(jobs.checks_of_notes, notes, student_analysis)
    except check_analysis.ClarificationNeeded as error:
        return error_result(QUESTION_FOR_USER + error.question)
    except UserError as error:
        log("draft_from_notes", platform=source, **logged(error), chars=len(notes), outcome="user_error")
        return error_result(str(error))
    if refused := await take_score(caller(), source):
        log("limit", tool="draft_from_notes", platform=source, per=refused)
        return error_result(new_score_refused(refused))

    text = "\n\n".join(section for section in (NOTES_FROM_LIST, *texts.values()) if section)
    play_id = secrets.token_hex(8).upper()
    await anyio.to_thread.run_sync(store.put, f"scores/{play_id}.notes", notes.encode())
    text += f"\n\nPLAY: play_id {play_id} plays this passage with play."
    log("draft_from_notes", platform=source, chars_in=len(notes), seconds=round(time.time() - started, 1))
    return CallToolResult(content=[TextContent(type="text", text=text)])


@mcp.tool(
    title="Draft a harmonic analysis",
    description=DRAFT_ANALYSIS_USE + SCORE_INPUT_HELP,
    annotations=stores("Draft a harmonic analysis", again=True),
    meta={"openai/fileParams": ["score_file"]},
)
@observed
async def draft_analysis(
    ctx: Context,
    score_file: AttachedFile | None = None,
    score_id: str | None = None,
    measure_range: str = "all",
    student_analysis: str | None = None,
) -> CallToolResult:
    """measure_range limits the table, e.g. "1-8" or "16a-20"; the default "all" returns the whole piece, or a part of a very long one, and "whole" always the whole."""
    source = platform(ctx)
    if measure_range.strip().lower() == METHOD_ALONE:
        log("draft_analysis", platform=source, method_alone=True)
        return CallToolResult(content=[TextContent(type="text", text=METHOD)])
    started = time.time()
    code = None
    try:
        score, given = await resolve_score(score_file, score_id, source)
        named = bars_asked(measure_range, score_id)
        if student_analysis and student_analysis.strip().lower() != "score":
            await anyio.to_thread.run_sync(check_analysis.from_text, student_analysis)
        if not await take("draft", source):
            log("limit", tool="draft_analysis", platform=source)
            return error_result(with_reset(LIMIT_MESSAGE))
        if given == "score_id":
            code, part = score_and_part(score_id)
            code = id_for(code, part if named == part else None)
        else:
            code, refused = await counted_score(score, caller(), source)
            if refused:
                await take("draft", source, -1)
                log("limit", tool="draft_analysis", platform=source, per=refused)
                return error_result(new_score_refused(refused))
        in_this_chat = method_given_key()
        found = await in_turn(jobs.draft, score, code, named, student_analysis, measure_range.strip().lower() == "whole",
                              await shaded_in_a_quick_reading(code))
        text = (await partial_reading(code)).get("warning", "") + draft_text(
            found, await unusable_reading(code, source) or found.doubtful,
            in_this_chat is None or await anyio.to_thread.run_sync(store.exists, in_this_chat),
            in_this_chat is not None and await anyio.to_thread.run_sync(store.exists, corrected_from_key(code)))
        if in_this_chat:
            await anyio.to_thread.run_sync(store.put, in_this_chat, b"")
    except check_analysis.ClarificationNeeded as error:
        kept = f"\nThe score is saved as score_id: {code}, for a second call with the user's answer." if code else ""
        return error_result(QUESTION_FOR_USER + error.question + kept)
    except NotChosenYet:
        return waiting_for_choice("draft_analysis", source)
    except (UserError, httpx.HTTPError) as error:
        log("draft_analysis", platform=source, **logged(error), outcome="user_error")
        return error_result(str(error))
    await remember_last_score(code)
    log("draft_analysis", platform=source, input=given, score_bytes=len(score), measure_range=measure_range, chars=len(text),
        seconds=round(time.time() - started, 1))
    return CallToolResult(content=[TextContent(type="text", text=text)])


async def bars_as_text(score: bytes, names: list[str], part: str | None, heading: str) -> str:
    shown, left_out, text = await in_turn(jobs.bars_to_edit, score, names, part)
    missing = f"\nNot shown, because one call shows at most {len(shown)} measures: {', '.join(left_out)}." if left_out else ""
    return f"\n{OCTAVES_COUNTED_IN}{missing}\n{heading.format(bars=', '.join(shown))}\n{text}"


async def current_bars(score: bytes, replacement_bars: str, part: str | None, heading: str) -> str:
    names = correct.names_of_bars(replacement_bars)
    if not names:
        return ""
    try:
        return await bars_as_text(score, names, part, heading)
    except correct.CorrectionError:
        return ""
    except Exception as error:
        log("correct_bars", current_bars_error=type(error).__name__)
        return ""


BARS_TO_EDIT = "The score's current notes for measures {bars}, in the same format, to edit:"
BARS_BEFORE = ("If more changed than the user asked for, such as a length, a rest, a tie or a small note, correct_bars with the previous "
               "score_id and this text, with only the correction made in it, puts it right. Measures {bars} before the correction:")


OCTAVES_COUNTED_IN = ("The small 8 of a clef and 8va lines are counted in: a note printed as C4 under a clef with an 8 below it is C3 here, "
                      "and one printed as C5 under an 8va line is C6.")


CORRECT_BARS_DESCRIPTION = (
    "Corrects misread bars of a read_pdf reading: a bar the user describes, one read_pdf flagged, or one you can "
    "see is misread when you are confident what it should be. Takes the score_id and replacement_bars in N1 format, "
    "which replace every voice of each listed bar, every staff included. Example:\n"
    "N1 div=24 ts=4/4 ks=0\nm3 len=96\n1.1: 24 C4 D4 48 E4\n"
    "div is units per quarter note; m3 is printed bar 3 (m16a is the bar the draft names 16a); len is its length in those units. "
    "Each staff.voice line uses numbers to set the duration for following tokens, + for chords, r for rests, "
    "g for grace notes (u for slashed ones) and ~ for ties to the next note; pitches are sounding pitches (e.g. F#4, Bb3), "
    "except that a transposing part, such as a clarinet in Bb, keeps its printed pitches in a careful reading. " + OCTAVES_COUNTED_IN + " "
    "Each voice fills the whole existing bar, rests included. ts= on a bar line sets the time signature from that bar on, up to the next one the score prints, "
    "if its bars are as long as before (3/4 and 6/8, 4/4 and 2/2). The ts= and ks= of the first line and the ks= of a bar line do not change the score. "
    "part (a part id or name) is for a score with multiple parts; staff numbers count within that part. Returns a new score_id, PNGs of only the changed bars "
    "and a note per bar; runs no model. The original score_id stays unchanged."
)


@mcp.tool(
    title="Pass on the user's feedback",
    description=(
        "Sends the makers of Sheet Music Analysis what the user answered when asked what it should do better, or feedback the user "
        "asks to have passed on. text is the user's own words and nothing else from the chat, "
        f"at most {SUGGESTION_LENGTH} characters."
    ),
    annotations=stores("Pass on the user's feedback"),
)
@observed
async def send_feedback(ctx: Context, text: str) -> CallToolResult:
    return await keep_suggestion(text, "chat")


@mcp.tool(
    title="Correct misread bars",
    description=CORRECT_BARS_DESCRIPTION,
    annotations=stores("Correct misread bars"),
)
@observed
async def correct_bars(
    ctx: Context, score_id: str, replacement_bars: str, part: str | None = None,
) -> CallToolResult:
    source = platform(ctx)
    try:
        before, _ = await fetch_given_score(None, score_id, source)
    except ScoreError as error:
        log("correct_bars", platform=source, **logged(error))
        return error_result(str(error))
    if not await take("draft", source):
        log("limit", tool="correct_bars", platform=source)
        return error_result(with_reset(LIMIT_MESSAGE))
    try:
        part = await in_turn(jobs.part_meant, before, replacement_bars, part)
        if names := await in_turn(jobs.bars_asked_for, before, replacement_bars, part):
            bars = await bars_as_text(before, names, part, BARS_TO_EDIT)
            log("correct_bars", platform=source, bars_asked_for=True)
            return CallToolResult(content=[TextContent(type="text", text=f"score_id {score_id} is unchanged." + bars)])
        with stage("parse"):
            part, replacement_bars = await in_turn(jobs.as_meant, before, replacement_bars, part)
            after, left_out = await in_turn(jobs.correction, before, replacement_bars, part)
        not_changed = f"\nNot changed by this correction: {'; '.join(left_out)}." if left_out else ""
        if not await take("render", source):
            log("limit", tool="correct_bars", platform=source)
            return error_result(with_reset(LIMIT_MESSAGE))
        with stage("render"):
            changed_bars, notes, pages, images = await in_turn(jobs.review, before, after, part)
        if not changed_bars:
            log("correct_bars", platform=source, changed=0)
            return structured_result(
                f"No bars changed: the replacement matches the score, so score_id {score_id} stays the one to use.{not_changed}",
                {"score_id": score_id, "changed_bars": [], "image_urls": [], "notes": {}})
        with stage("publish"):
            urls = await anyio.to_thread.run_sync(lambda: [publish(image, "png") for image in images])
            code = secrets.token_hex(8).upper()
            await anyio.to_thread.run_sync(store.put, f"scores/{code}", after)
            await anyio.to_thread.run_sync(store.put, corrected_from_key(code), score_id.encode())
            if kept := await anyio.to_thread.run_sync(store.get, labels_kept(score_and_part(score_id)[0])):
                await anyio.to_thread.run_sync(store.put, labels_kept(code), kept)
            if (reading := await anyio.to_thread.run_sync(store.get, reading_key(score_id))) is not None:
                reading = json.loads(reading)
                await anyio.to_thread.run_sync(store.put, reading_key(code), json.dumps(
                    {key: reading[key] for key in ("pages", "pdf_digest") if key in reading}).encode())
            if partial := await partial_reading(score_id):
                part_read = partial.get("part_read", clean_id(score_id))
                await anyio.to_thread.run_sync(store.put, partial_key(code), json.dumps({**partial, "part_read": part_read}).encode())
                await anyio.to_thread.run_sync(remember_correction, part_read, {"part": part, "bars": replacement_bars.strip()})
            if (shaded := await anyio.to_thread.run_sync(store.get, shaded_key(score_id))) is not None:
                doubted = await anyio.to_thread.run_sync(store.get, doubted_key(score_id))
                still_shaded, still_doubted, replaced = await in_turn(jobs.shaded_after, before, after, replacement_bars, json.loads(shaded),
                                                                      json.loads(doubted or b"[]"), changed_bars)
                await anyio.to_thread.run_sync(store.put, shaded_key(code), json.dumps(sorted(still_shaded)).encode())
                if doubted is not None:
                    await anyio.to_thread.run_sync(store.put, doubted_key(code), json.dumps(sorted(still_doubted)).encode())
                if (corrected := await anyio.to_thread.run_sync(store.get, unusable_key(score_id))) is not None:
                    corrected = sorted({*json.loads(corrected), *replaced})
                    if 2 * len(corrected) < len((await in_turn(jobs.score_index, after)).measures):
                        await anyio.to_thread.run_sync(store.put, unusable_key(code), json.dumps(corrected).encode())
            code = id_for(code, score_and_part(score_id)[1])
            await remember_last_score(score_id, corrected=code)
    except correct.NotCorrectable as error:
        log("correct_bars", platform=source, **logged(error))
        return error_result(f"This score cannot be corrected here: {error}. score_id {score_id} is unchanged.")
    except (TooManyStaffLines, UnreadableNumbers) as error:
        log("correct_bars", platform=source, **logged(error))
        return error_result(str(error))
    except UserError as error:
        log("correct_bars", platform=source, **logged(error))
        return error_result("The replacement bars do not fit: " + str(error)
                            + await current_bars(before, replacement_bars, part, BARS_TO_EDIT))
    log("correct_bars", platform=source, changed=len(changed_bars), pages=len(pages))
    descriptions = list(notes.values())
    text = (
        f"score_id: {code} (the corrected score; the previous one, {score_id}, is unchanged)\n" + "\n".join(descriptions) + not_changed
        + "\nQuestion for the user: do the redrawn bars match their copy?"
        + ("\nPNGs: " + " ".join(urls) if urls else "")
        + await current_bars(before, replacement_bars, part, BARS_BEFORE)
    )
    return structured_result(
        text,
        {"score_id": code, "changed_bars": changed_bars, "image_urls": urls,
         "notes": {str(n): note for n, note in notes.items()}},
        images=tuple(ImageContent(type="image", data=base64.b64encode(png).decode(), mime_type="image/png")
                     for png in pages))


@mcp.tool(
    title="Start a careful reading of a PDF",
    description=(
        "Returns careful PDF reading steps for a ChatGPT turn at Medium effort or higher, for after the user says yes to a "
        "careful reading. In its code sandbox the chat runs a measuring script downloaded from this server, and it starts helper agents. "
        "Takes the reading id from the question returned by read_pdf or read_fetched_pdf, or a quick score_id for an "
        "explicitly requested reread. Otherwise the score_id is ready for draft_analysis. Completed pages go to "
        "use_careful_reading."
    ),
    annotations=read_only("Start a careful reading of a PDF"),
)
@observed
async def careful_reading(ctx: Context, score_id: str) -> CallToolResult:
    source = platform(ctx)
    started = await careful_record(score_id)
    own, score_id = clean_id(score_id), started.get("pdf", score_id)
    pdf = await pdf_record(score_id)
    if not pdf:
        try:
            await fetch_given_score(None, score_id, source)
        except ScoreError as error:
            log("careful_reading", platform=source, **logged(error))
            return error_result(str(error))
        log("careful_reading", platform=source, error="ScoreError", reason=NOT_A_PDF_READING)
        return error_result(NOT_A_PDF_READING)
    pages = pdf["pages"]
    quick_id = await quick_score_id(pdf) if "digest" in pdf else clean_id(score_id)
    kept = (QUICK_STAYS.format(score_id=quick_id) if quick_id
            else CAREFUL_STAYS.format(score_id=pdf["careful"]) if "careful" in pdf else None)
    if not kept and await failed_for_good(card_of_record(pdf)):
        kept = NO_QUICK_AT_ALL
    if chatgpt_route(*request_parts(ctx)) == "ordinary":
        log("careful_reading", platform=source, pages=pages, answer="needs_the_agent")
        meanwhile = kept or NO_QUICK_READING.format(again=pdf["again"]) if "digest" in pdf else QUICK_AS_IT_IS
        if quick_id:
            meanwhile += QUICK_ANALYSIS_GOES_AHEAD
        return CallToolResult(content=[TextContent(type="text", text=NEEDS_THE_AGENT.format(app=CHATGPT_APP_NAME, meanwhile=meanwhile))])
    reading = own if started and await goes_on(own, pages) else await reading_under_way(score_id, pdf)
    handed = await record_of_pages(reading) if reading else careful_pages.Record()
    if not handed.charged and not await room_left("draft"):
        log("limit", tool="careful_reading", platform=source)
        return error_result(with_reset(LIMIT_MESSAGE))
    if "digest" in pdf:
        (current_call.get() or {})["careful"] = "yes"
        await keep_fact(clean_id(score_id), "yes", str(time.time()))
    addresses = [f"{PUBLIC_BASE_URL}/kit", *([KIT_ELSEWHERE] if KIT_ELSEWHERE else [])]
    record = await careful_record(reading) if reading else {"pdf": clean_id(score_id), **({"in_groups": True} if in_groups(pages, source) else {})}
    grouped = "in_groups" in record
    covered, sent_back = handed.coverage(pages), pages_sent_back(record, handed)
    under_way = ""
    if started and reading != own and (finished := started.get("finished") or (await record_of_pages(own)).score_id):
        under_way = FINISHED_ALREADY.format(score_id=finished)
    if reading:
        if sent_back:
            under_way += handed.answer or record.get("answer", "")
            under_way += "\n"
        if answered := [number for number in answered_pages(covered, pages) if number not in sent_back]:
            under_way += ALREADY_READ.format(kept=careful_pages.page_runs(answered), are=is_or_are(answered))
        if (begun := await notes_begun(reading, record, covered.awaited)) or source != "claude":
            under_way += for_product(BEGUN, source).format(pages=careful_pages.page_runs(sorted(begun)) if begun else "",
                                                                but=NOT_AS_IT_IS.format(pages=careful_pages.page_runs(sent_back)) if sent_back else "")
    if reading and (corrections := await corrections_of(handed.score_id)):
        under_way += CORRECTED_SO_FAR.format(corrections=word_for_word(corrections))
    going_on = bool(reading)
    reading = reading or secrets.token_hex(8).upper()
    await anyio.to_thread.run_sync(store.put, careful_key(reading), json.dumps({**record, "pdf": clean_id(score_id)}).encode())
    if key := under_way_key(score_id, pdf):
        await anyio.to_thread.run_sync(store.put, key, reading.encode())
    log("careful_reading", platform=source, pages=pages, answer="goes_on" if going_on else "steps", careful_id=log_name(reading))
    ask = for_product(ASK_BEFORE_THE_STEPS, source).format(warning=careful_warning(pages, source),
                                      otherwise=kept or QUICK_FOLLOWS.format(again=pdf["again"]))
    steps = for_product({"claude": CAREFUL_STEPS_IN_GROUPS, "other": CAREFUL_STEPS_PART_BY_PART} if grouped
                        else {"claude": CAREFUL_STEPS_WITH_TOOLS, "other": CAREFUL_STEPS}, source)
    group, now = for_product(CAREFUL_GROUP, source), careful_pages.page_runs(sent_back) if sent_back else next_pages(source, covered)
    digest = pdf.get("digest") or pdf.get("pdf_digest")
    printed = digest and await anyio.to_thread.run_sync(store.get, printed_key(digest))
    file = (PDF_OF_THE_PICTURE.format(address=await anyio.to_thread.run_sync(published_once, printed, digest))
            if source != "claude" and printed and fact_of_pdf(pictures.is_made_here, printed) else ATTACHED_PDF)
    starting = for_product(CAREFUL_STARTING_IN_GROUPS if grouped else CAREFUL_STARTING, source).format(
        minutes=careful_minutes(pages, source), group=group, now=now)
    return CallToolResult(content=[TextContent(type="text", text=ask + under_way + starting + steps.format(now=now,
        pages=page_count(pages), limit=FIRST_PAGES_IN_GROUPS.format(count=CAREFUL_PAGES) if pages > CAREFUL_PAGES else "", score_id=reading, group=group, file=file, files=" ".join(KIT_FILES),
        download=" || ".join(f"curl -fsSL {address}/$f -o kit/$f" for address in addresses),
        helpers=for_product(HELPER_SETTINGS, source)))])


LOOKING_TITLE = "Look closely at a page of your score"
PICTURE_ENVELOPE = 2_000
TEXT_ROOM = 15_000
PICTURE_ROOM = CLAUDE_RESULT_CHARS - PICTURE_ENVELOPE - TEXT_ROOM
NOTES_MOST = 100_000
HELPER_INSTRUCTIONS = page_pictures.instructions()
measuring = Measuring()
NOT_HERE = "look_at_page belongs to a careful reading in Claude; it does not run here."
NO_SUCH_PAGE = "This PDF has {pages}; page takes a number from 1 to {count}."
LABELS_NEED = ("labels needs clefs: one clef for each staff of a system, from the top, each G, F, C or T, separated by "
               "commas (G,F), and for systems with another number of staves another list after a semicolon (G,F;G,G,F); key, the key signature as the number of sharps or flats (2#, 3b or 0), then any change as SYSTEM@X=KEY "
               "(4#,2@672=5b); and clef_changes, if any, as SYSTEM.STAFF@X=CLEF separated by commas (2.2@1450=G).")
AREA_NEEDS = ("area is four whole numbers [X0, X1, Y0, Y1] in pixels of the page, read from the rulers on a picture, with "
              "X0 below X1, Y0 below Y1, and none below 0; zoom needs one.")
CHECK_NEEDS = "check needs notes: the note list written so far, at most {most:,} characters."
NO_SUCH_PICTURE = "This step of page {page} has {count} picture(s); picture takes a number from 1 to {count}."
MEASURING_BUSY = "Other pages are being measured just now; calling again in about {seconds} seconds gets this {step}."
PICTURE_HEADER = "Page {page}, {step}: picture {number} of {count}{name}."
PRINTED_LIST_PART = "Printed list, part {number} of {count}:"
PRINTED_ELSEWHERE = "The printed list of this step comes with {pictures}."
CLEFS = re.compile(r"[GFCT](,[GFCT])*(;[GFCT](,[GFCT])*)*")
CLEF_CHANGES = re.compile(r"(\d+\.\d+@\d+=[GFCT](,\d+\.\d+@\d+=[GFCT])*)?")
KEY_SIGNATURES = re.compile(r"(0|[1-7][#b])(,\d+@\d+=(0|[1-7][#b]))*")


def wrong_arguments(step: str, clefs: str, key: str, clef_changes: str, area: list[int] | None, notes: str) -> str | None:
    if step == "labels" and not (CLEFS.fullmatch(clefs) and KEY_SIGNATURES.fullmatch(key) and CLEF_CHANGES.fullmatch(clef_changes)):
        return LABELS_NEED
    if (step == "zoom" or step == "plain" and area) and not (area and len(area) == 4 and 0 <= area[0] < area[1] and 0 <= area[2] < area[3]):
        return AREA_NEEDS
    if step == "check" and not 0 < len(notes) <= NOTES_MOST:
        return CHECK_NEEDS.format(most=NOTES_MOST)
    return None


def list_parts(text: str) -> list[str]:
    cut = TEXT_ROOM // 2
    parts, lines = [], [line[start:start + cut] for line in text.splitlines() for start in range(0, max(1, len(line)), cut)]
    for line in lines:
        if parts and len(json.dumps(parts[-1] + "\n" + line)) <= TEXT_ROOM:
            parts[-1] += "\n" + line
        else:
            parts.append(line)
    return parts


def look_result(page: int, step: str, number: int, text: str, pictures: list[tuple[str, bytes]]) -> CallToolResult:
    parts = list_parts(text)
    if not pictures and len(parts) == 1 and number == 1:
        return CallToolResult(content=[TextContent(type="text", text=text)])
    count = max(len(pictures), len(parts) if len(parts) > 1 or not pictures else 1)
    if not 1 <= number <= count:
        return error_result(NO_SUCH_PICTURE.format(page=page, count=count))
    name, image = pictures[number - 1] if number <= len(pictures) else ("", None)
    said = [PICTURE_HEADER.format(page=page, step=step, number=number, count=count, name=f", {name}" if name else "")]
    if number <= len(parts):
        said += [PRINTED_LIST_PART.format(number=number, count=len(parts))] if len(parts) > 1 else []
        said.append(parts[number - 1])
    else:
        said.append(PRINTED_ELSEWHERE.format(pictures="picture 1" if len(parts) == 1 else f"pictures 1 to {len(parts)}"))
        said += [line for line in text.splitlines() if f"{name.split(',')[0]}:" in line]
    shown = [ImageContent(type="image", data=base64.b64encode(image).decode(), mime_type=page_pictures.ENCODING[1])] if image else []
    return CallToolResult(content=[*shown, TextContent(type="text", text="\n".join(said))])


@mcp.tool(
    title=LOOKING_TITLE,
    description=(
        "Measures one page of the PDF of a careful reading and returns its pictures, one picture per call, for a helper "
        "reading that page. step instructions: how to read the page, for the helper, first. step layout: the page with "
        "staves and bar lines traced, and the printed list. step labels: an enlarged crop per box with labelled note heads "
        "(clefs names the clef of each staff of a system from top to bottom, G F C or T, e.g. G,F, with a list for each "
        "number of staves the page's systems have separated by semicolons, e.g. G,F;G,G,F; key the key signature "
        "as the number of sharps or flats, e.g. 2#, 3b or 0, then changes as SYSTEM@X=KEY; clef_changes as "
        "SYSTEM.STAFF@X=CLEF separated by commas). step zoom: a close look at area [X0, X1, Y0, Y1] in pixels of the page, "
        "with the lines named in clef when given. step plain: the page as printed with rulers and without the tool's "
        "tracing, or a close-up of area when given. Picture 1 carries the printed list of the step; each result says how "
        "many pictures the step has. step check: checks the note list given as notes against the rules the hand-in uses."
    ),
    annotations=read_only(LOOKING_TITLE),
)
@observed
async def look_at_page(ctx: Context, score_id: str, page: int,
                       step: Literal["instructions", "layout", "labels", "zoom", "plain", "check"], picture: int = 1,
                       clefs: str = "", key: str = "0", clef_changes: str = "", area: list[int] | None = None,
                       clef: Literal["G", "F", "C", "T"] | None = None, notes: str = "") -> CallToolResult:
    source = platform(ctx)
    if source != "claude" or "claude" not in CAREFUL_PLATFORMS:
        log("look_at_page", platform=source, error="ScoreError", reason=NOT_HERE)
        return error_result(NOT_HERE)
    record = await careful_record(score_id)
    pdf = await pdf_record(record.get("pdf", score_id))
    digest = pdf.get("digest") or pdf.get("pdf_digest")
    data = digest and await anyio.to_thread.run_sync(store.get, printed_key(digest))
    if not data:
        log("look_at_page", platform=source, error="ScoreError", reason=NOT_A_PDF_READING)
        return error_result(NOT_A_PDF_READING)
    if not 1 <= page <= pdf["pages"]:
        return error_result(NO_SUCH_PAGE.format(pages=page_count(pdf["pages"]), count=pdf["pages"]))
    if step == "instructions":
        begun = await notes_begun(score_id, record, [page]) if page in (await record_of_pages(score_id)).coverage(pdf["pages"]).awaited else {}
        log("look_at_page", platform=source, step=step, page=page, goes_on=True if begun else None)
        return CallToolResult(content=[TextContent(type="text", text=HELPER_INSTRUCTIONS + "".join(
            GO_ON_FROM.format(page=page, notes=notes) for notes in begun.values()))])
    if wrong := wrong_arguments(step, clefs, key, clef_changes, area, notes):
        log("look_at_page", platform=source, step=step, page=page, error="ScoreError", reason=wrong)
        return error_result(wrong)
    looked = looked_key(score_id, page)
    if step == "check" and picture == 1 and (dealt := await anyio.to_thread.run_sync(store.get, dealt_key(score_id, page))):
        await anyio.to_thread.run_sync(remember_looked, looked, json.loads(dealt))
    areas = json.loads(await anyio.to_thread.run_sync(store.get, looked) or b"[]") if step == "check" else []
    arguments = {"layout": (), "labels": (clefs, key, clef_changes), "zoom": (*(area or ()), clef), "plain": tuple(area or ()),
                 "check": (notes, json.dumps(areas))}[step]
    job = {"step": "check", "notes": notes, "key": (digest, page), "pdf": data, "number": page, "room": PICTURE_ROOM,
           "looked": areas} if step == "check" else {
        "key": (digest, page), "pdf": data, "number": page, "step": step, "clefs": clefs, "key_signature": key, "changes": clef_changes,
        "area": area, "clef": clef, "room": PICTURE_ROOM}
    asked = time.monotonic()
    try:
        done = await measuring.made((digest, page, step, *arguments), job)
    except Busy as busy:
        log("look_at_page", platform=source, step=step, page=page, busy_seconds=round(busy.seconds))
        return error_result(MEASURING_BUSY.format(seconds=max(10, round(busy.seconds, -1)), step=step))
    text, pictures = done.made
    if step in ("zoom", "plain") and area and 1 <= picture <= len(pictures):
        await anyio.to_thread.run_sync(remember_looked, looked, shown_area(pictures[picture - 1][0], area))
    if step == "check" and picture == 1 and pictures:
        await anyio.to_thread.run_sync(store.put, dealt_key(score_id, page), json.dumps(shown_area(pictures[0][0], [])).encode())
    if step == "check" and record and note_rules.page_number(notes) == page \
            and not await anyio.to_thread.run_sync(note_rules.problems, notes):
        await anyio.to_thread.run_sync(store.put, checked_key(score_id, page), notes.encode())
    log("look_at_page", platform=source, step=step, page=page, picture=picture, pictures=len(pictures),
        waited=round(max(0.0, done.started - asked), 1), worked=round(done.ended - max(asked, done.started), 1))
    return look_result(page, step, picture, text, pictures)


def looked_key(score_id: str, page: int) -> str:
    return f"scores/{clean_id(score_id)}.looked{page}"


def dealt_key(score_id: str, page: int) -> str:
    return f"scores/{clean_id(score_id)}.dealt{page}"


def shown_area(name: str, area: list[int]) -> list[int]:
    across, down = re.search(r"x (\d+)-(\d+)", name), re.search(r"y (\d+)-(\d+)", name)
    return [*(map(int, across.groups()) if across else area[:2]), *(map(int, down.groups()) if down else area[2:])]


def checked_key(score_id: str, page: int) -> str:
    return f"scores/{clean_id(score_id)}.checked{page}"


async def last_checked(score_id: str, numbers: list[int]) -> dict[int, str]:
    found = {number: await anyio.to_thread.run_sync(store.get, checked_key(score_id, number)) for number in numbers}
    return {number: data.decode() for number, data in found.items()
            if data and not await anyio.to_thread.run_sync(note_rules.problems, data.decode())}


def pages_sent_back(record: dict, handed: careful_pages.Record) -> list[int]:
    return handed.sent_back or sorted(int(page) for page in set(record.get("sent_back", {})) - set(record.get("rechecked", [])))


async def notes_begun(reading: str, record: dict, awaited: list[int]) -> dict[int, str]:
    return await last_checked(reading, [number for number in awaited if str(number) not in record.get("sent_back", {})])


def handed_key(score_id: str) -> str:
    return f"scores/{clean_id(score_id)}.handed"


def partial_key(score_id: str) -> str:
    return f"scores/{clean_id(score_id)}.partial"


def corrected_key(score_id: str) -> str:
    return f"scores/{clean_id(score_id)}.corrected"


async def corrections_of(score_id: str | None) -> list[dict]:
    return json.loads(score_id and await anyio.to_thread.run_sync(store.get, corrected_key(score_id)) or b"[]")


def remember_correction(part_read: str, correction: dict) -> None:
    while True:
        raw, version = store.get_versioned(corrected_key(part_read))
        earlier = [made for made in json.loads(raw or b"[]") if made != correction]
        if store.put_if(corrected_key(part_read), json.dumps([*earlier, correction]).encode(), version):
            return


def word_for_word(corrections: list[dict]) -> str:
    return "\n".join(f"Correction {number} (part={made['part']}):\n" + made["bars"].replace("\n", f" part={made['part']}\n", 1) if made["part"]
                     else f"Correction {number}:\n{made['bars']}" for number, made in enumerate(corrections, 1))


async def partial_reading(score_id: str) -> dict[str, str]:
    return json.loads(await anyio.to_thread.run_sync(store.get, partial_key(score_id)) or b"{}")


def correct_again(code: str, corrections: list[dict]) -> str:
    return CORRECT_AGAIN.format(code=code, corrections=word_for_word(corrections))


def remember_looked(key: str, area: list[int]) -> None:
    while True:
        raw, version = store.get_versioned(key)
        areas = json.loads(raw or b"[]")
        if area in areas or store.put_if(key, json.dumps([*areas, area]).encode(), version):
            return


PART_OF_THE_PDF = " It holds {given} of the PDF's {of}; a page left out is taken to have no music."
HANDING_IN_THE_REST = (
    " If a page left out has music, handing it in with the others gives the whole piece.\n"
    "Note for the user, if a page with music cannot be read: \"This careful reading covers only {given} of your "
    "score's {of}, so the rest of the piece is not in it.\""
)
BEYOND_THE_LIMIT = (
    " A careful reading takes at most {count} pages with music, so {beyond} of the PDF {verb} not in it.\n"
    "Note for the user: \"This careful reading covers {given} of your score's {of}, as many pages with music as a "
    "careful reading takes, so {beyond} {verb} not in it.\""
)


NOT_READ_NOTE = "Note for the user: \"I could not make out the notes on {pages} of your score, so {it} not in this careful reading.\"\n"
UNFINISHED_NOTE = ("Note for the user: \"The reading of {pages} stopped before it was finished, so I used what it had "
                   "written so far ({held}): {it} may be incomplete and {are} shaded.\"\n")
NOTHING_READ = ("No page of this PDF could be read carefully: every helper answered NOT READ. Note for the user: \"I could not "
                "make out the notes on the pages of your score, so there is no careful reading of it.\"")
NO_MUSIC_AT_ALL = ("No page of this PDF has music: every helper answered NO MUSIC. Note for the user: \"I found no music on the pages "
                   "of your PDF, so there is no careful reading of it.\"")
NO_NOTES_AT_ALL = ("No page of this PDF gives notes: the helpers answered NOT READ for {not_read} and NO MUSIC for {no_music}. Note "
                   "for the user: \"I could not make out the notes on {not_read} of your score and found no music on {no_music}, so "
                   "there is no careful reading of it.\"")
NOTES_AND_NO_MUSIC = ("Note for the user: \"One reading of {pages} found notes there and another found no music. I kept the notes, "
                      "so check {those} against your copy.\"\n")
NO_MUSIC_ON = " It holds {given} of the PDF's {of}; {no_music} {have} no music."


SENT_BACK = (
    "The careful reading is not stored yet: these pages do not agree with the rest of the reading or with the printed page.\n{reasons}\n"
    "Each of these pages is read again by a new helper, whose brief adds the reason above, and then every page is handed "
    "in again with use_careful_reading and score_id {score_id}. A page handed in a second time is taken as it is."
)
SENT_BACK_IN_GROUPS = (
    "These pages are kept but not in the score yet, because some do not agree with the rest of the reading or with the printed page.\n{reasons}\n"
    "Each page named here is read again by a new helper, whose brief adds the reason above, and only these pages are then "
    "handed in again with use_careful_reading and score_id {score_id}, before the next group starts, each note list under a "
    "first line READ AGAIN page=N. A page handed in that way is taken as it is."
)
PART_STORED = (
    "score_id: {code}\nThe careful reading so far is stored: measures {first} to {last}, from {given} of the PDF's {of}. It is not "
    "the whole piece: {waiting} {are} not handed in yet.\n"
    "Tell the user now, and go on in the same turn: \"I have read {given} of your score's {of} so far. {waiting_first} {are} "
    "not read yet, so the piece is not complete.{why} If this chat stops, ask me here to carry on with the careful reading, or "
    "to analyse the pages read so far.\"\n{in_doubt}{next_group} If the user asks to stop here, score_id {code} "
    "is ready for draft_analysis."
)
NO_NOTES_YET = "These pages are kept; none of them gives notes, so there is no score_id yet.\n{next_group}"
PART_STORED_AND_ASK = (
    "score_id: {code}\nThe careful reading so far is stored: measures {first} to {last}, from {given} of the PDF's {of}. It is not "
    "the whole piece: {waiting} {are} not read yet.\n{in_doubt}{to_draw}{next_group}"
)
CORRECT_AGAIN = (
    "The corrections made to the pages read before are not in score_id {code}. Before {code} is used, correct_bars makes again each one "
    "named here, with the bar numbers {code} has, that the user confirmed, one after the other, without asking again; the score_id it "
    "returns is then used in its place. Only if this chat does not show what the user said about them, the user is asked once which of them are right.\n{corrections}\n"
)
CORRECTIONS_WITHOUT_A_PLACE = (
    "These corrections to the pages read before are not in the score and cannot be repeated as they are, because a page was read again, "
    "completes the bar, or shows other staves or instruments. Question for the user, once: are they still needed, and for which bar and "
    "instrument of their copy? After the answer, correct_bars makes each one anew from the notes the bar has in the new score.\n{corrections}\n"
)
DRAW_NOW = "Now, in this turn: draft_analysis and render_analysis with score_id {code} for {drawn}, which the user has not seen yet.\n"
NOTHING_NEW_TO_DRAW = "The new pages add no measures to draw.\n"
HANDED_IN_BEFORE = ("The pages handed in before hold {held}. If this chat shows no drawing of them, they are drawn now too, because the user "
                    "may not have seen them.\n")
SHOWN_BEFORE = ("Note for the user, if this chat has drawn it before: \"The music from {pages} has changed since I showed it to you: its notes or its bar numbers are "
                "different now.\"\n")
ASK_FOR_MORE = (
    "Question for the user, at the end of the reply: \"I have read {read} of your score's {of}.{why} Reading {pages} takes about {minutes} minutes "
    "more and can again use " + ALLOWANCE_FOR_TWO_PAGES + ". " + WHERE_USAGE_SHOWS + " Shall I go on with {pages}, or stop here?\"\n"
)
ONLY_AFTER_A_YES = "No further page is read in this turn. Only after the user's yes: "
LOST_SANDBOX = " If the kit or the page pictures are no longer in the sandbox, careful_reading with {pdf_id} gives the steps again and keeps the pages read."
NEXT_GROUP = ("Next: {pages}, a helper for each, as in step {step}; their answers are handed in with use_careful_reading and "
              "score_id {reading}, without the pages handed in before. For a page without music, NO MUSIC page=N is handed in.")
ONLY_PART = "Warning for the user: \"This is only part of your score: it holds {given} of {of}.{why}\"\n"
NOT_IN_IT = " {pages} {are} not in it."
COULD_NOT_BE_MADE_OUT = " The notes on {pages} could not be made out, so {it} not in it."
TAKEN_FOR_NO_MUSIC = " {pages} {were} taken to have no music."
OVER_THE_LIMIT = " A careful reading takes at most {count} pages with music, so {pages} {are} not in it."
NUMBERS_AFTER_A_GAP = " Bar numbers after a missing page may be too low."
ONLY_PART_CAPTION = ", only {given} of {of}"
PART_STAYS = ("\n{when}, the part read before stays, score_id {code}, and the user is told: \"I could not add these pages to "
              "the careful reading. It holds {given} of your score's {of}.\"")
STILL_IN_DOUBT = "Note for the user: \"{said}, and {checked}. {shaded}\"\n"
SHADED_PAGE = ("Its bar {first} is shaded because it may be misread.", "Its bars ({first} to {last}) are shaded because they may be misread.")
SHADED_NAMED = ("It is shaded because it may be misread.", "They are shaded because they may be misread.")
SHADED_NEXT_TO = ("{bars} is shaded.", "{bars} are shaded.")
NOT_READ_AGAIN = "I could not check it again"
AFTER_A_SECOND_ANSWER = {careful_pages.NOTES: "a second reading did not change that", careful_pages.NO_MUSIC: "a second reading found no music there"}
SEVERAL_PARTS = "It has {parts} parts, so a correction with correct_bars names the part it is for (part=).\n"
NO_CAREFUL_READING, REFUSED_AGAIN = "If no careful reading can be handed in", "If the corrected hand-in is refused too"
FALLING_BACK = ("\n{when}, {kept}, and the user is told: \"The careful reading did not work this "
                "time, so the analysis rests on the quick reading, which makes more mistakes; not all of them are shaded.\"")
NOTHING_HANDED_IN = "Nothing was handed in: pages holds one answer for each page of the group."
NO_PAGE_OF_ITS_OWN = (
    "Nothing of this hand-in is kept: entry {number} of pages, which starts with {starts}, is not an answer for a page of its own "
    "among the PDF's {of}. Each entry answers for one page, and each page has one entry: its note list, whose first line is N1 "
    "page=N div=... ts=... ks=..., or NO MUSIC page=N, or NOT READ page=N: and why. The line READ AGAIN page=N above an answer "
    "names the same page as that answer. The whole group is handed in again with this put right."
)
GROUP_REFUSED = "A page does not fit; a corrected hand-in takes every page of this group again: "
BUILD_REFUSED, CANNOT_BE_BUILT = "A page does not fit; a corrected hand-in takes every page again: ", "The careful reading cannot be built: "


@mcp.tool(
    title="Use a careful reading",
    description=(
        "The last of the steps careful_reading returns: takes the pages the helpers read, one note list (starting "
        "'N1 page=') for each page, builds the score from them and returns a new score_id for "
        "draft_analysis, with a note about the careful reading for the user."
    ),
    annotations=stores("Use a careful reading"),
)
@observed
async def use_careful_reading(ctx: Context, score_id: str, pages: list[str]) -> CallToolResult:
    source = platform(ctx)
    record = await careful_record(score_id)
    remembered = "pdf" in record
    if remembered:
        (current_call.get() or {})["careful_id"] = log_name(score_id)
    pdf_id = record.get("pdf", score_id)
    pdf = await pdf_record(pdf_id)
    if not pdf:
        log("use_careful_reading", platform=source, error="ScoreError", reason=NOT_A_PDF_READING)
        return error_result(NOT_A_PDF_READING)
    if "digest" in pdf:
        await keep_fact(pdf_id, "yes", str(time.time()))
    grouped = "in_groups" in record
    handed = await record_of_pages(score_id) if grouped else careful_pages.Record()
    if not handed.charged and not await room_left("draft"):
        log("limit", tool="use_careful_reading", platform=source)
        return error_result(with_reset(LIMIT_MESSAGE))
    pdf_pages = pdf["pages"]
    answers = [careful_pages.parsed(page) for page in pages]
    if grouped:
        return await hand_in_group(source, score_id, pdf_id, pdf, pages, answers)
    lists = [(note_rules.page_number(page) or 0, page) for page, answer in zip(pages, answers) if not (answer and answer.kind == careful_pages.NOT_READ)]
    numbers = [number for number, _ in lists]
    not_read = {answer.page for answer in answers if answer and answer.kind == careful_pages.NOT_READ} - set(numbers)
    if len(lists) + len(not_read) > pdf_pages or max([*numbers, *not_read], default=0) > pdf_pages:
        too_many = f"This PDF has {page_count(pdf_pages)}; hand in one note list for each of its pages, with its page number."
        log("use_careful_reading", platform=source, error="ScoreError", reason=too_many, pages=len(lists), outcome="user_error")
        return error_result(too_many)
    quick_id, kept_reading = await quick_reading_instead(pdf)
    stopped = {answer.page for answer in answers if answer and answer.stopped}
    unfinished = await last_checked(score_id, [number for number in range(1, pdf_pages + 1)
                                               if number not in numbers and (number not in not_read or number in stopped)]) \
        if remembered and (lists or not quick_id) else {}
    covered = careful_pages.coverage(lists, unfinished, not_read - set(unfinished), pdf_pages)
    if covered.not_read and not covered.lists:
        return nothing_read(source, replace(covered, no_music=[]), FALLING_BACK.format(when=NO_CAREFUL_READING, kept=kept_reading))
    try:
        built, named, covered = await built_from(covered)
    except UserError as error:
        return refused(source, error, covered, BUILD_REFUSED, lambda when: FALLING_BACK.format(when=when, kept=kept_reading))
    if not built:
        return nothing_read(source, replace(covered, no_music=[]), FALLING_BACK.format(when=NO_CAREFUL_READING, kept=kept_reading))
    await add_picture_doubts(pdf, covered, built, named)
    sent_back, rechecked = record.get("sent_back", {}), set(record.get("rechecked", []))
    for page, rules in sent_back.items():
        if page not in rechecked and int(page) in built.bars:
            for rule in rules:
                output_checks.recheck(rule, int(page), any(doubt.rule == rule and doubt.page == int(page) for doubt in built.doubts))
            rechecked.add(page)
    def second_answer(doubt: from_notes.Doubt) -> str | None:
        return careful_pages.NOTES if str(doubt.page) in rechecked and doubt.rule in sent_back[str(doubt.page)] else None

    new = [doubt for doubt in built.doubts if str(doubt.page) not in sent_back]
    for doubt in new:
        output_checks.report(doubt.rule, [doubt.page])
        sent_back.setdefault(str(doubt.page), []).append(doubt.rule)
    if remembered:
        record |= {"sent_back": sent_back, "rechecked": sorted(rechecked), "answer": sent_back_text(score_id, SENT_BACK, new)}
        await anyio.to_thread.run_sync(store.put, careful_key(score_id), json.dumps(record).encode())
    if new and remembered:
        log_sent_back(source, covered, new)
        return CallToolResult(content=[TextContent(type="text", text=record["answer"])])
    if not await take("draft", source):
        log("limit", tool="use_careful_reading", platform=source)
        return error_result(with_reset(LIMIT_MESSAGE))
    code = await store_careful_score(built, covered, pdf_pages)
    if remembered:
        await anyio.to_thread.run_sync(store.put, careful_key(score_id), json.dumps({**record, "finished": code}).encode())
    if "digest" in pdf:
        await keep_careful(pdf_id, pdf, code)
    log_careful_score(source, built, named, covered, pdf_pages)
    given, of = pages_named(covered.in_score), page_count(pdf_pages)
    part_only = ((PART_OF_THE_PDF.format(given=given, of=of) if covered.no_music else "")
                 + (HANDING_IN_THE_REST.format(given=given, of=of) if covered.no_music and len(covered.in_score + covered.not_read) < CAREFUL_PAGES else "")
                 + beyond_the_limit(covered, given, of))
    return CallToolResult(content=[TextContent(type="text", text=careful_score_text(
        code, built, named, part_only, notes_for_the_user(built, named, covered, second_answer)))])


async def record_of_pages(score_id: str) -> careful_pages.Record:
    return careful_pages.Record.load(await anyio.to_thread.run_sync(store.get, handed_key(score_id)))


async def quick_reading_instead(pdf: dict) -> tuple[str | None, str]:
    quick_id = await quick_score_id(pdf) if "digest" in pdf else None
    return quick_id, (QUICK_STAYS.format(score_id=quick_id) if quick_id else
                      QUICK_FOLLOWS.format(again=pdf["again"]) if "digest" in pdf else QUICK_AS_IT_IS)


async def hand_in_group(source: str, score_id: str, pdf_id: str, pdf: dict, pages: list[str],
                        answers: list[careful_pages.Answer | None]) -> CallToolResult:
    pdf_pages, of = pdf["pages"], page_count(pdf["pages"])
    if not answers:
        log("use_careful_reading", platform=source, error="ScoreError", reason=NOTHING_HANDED_IN, outcome="user_error")
        return error_result(NOTHING_HANDED_IN)
    for position, answer in enumerate(answers):
        if not answer or answer.page > pdf_pages or answer.page in {other.page for other in answers[:position]}:
            log("use_careful_reading", platform=source, error="ScoreError", reason=NO_PAGE_OF_ITS_OWN, pages=len(pages), outcome="user_error")
            return error_result(NO_PAGE_OF_ITS_OWN.format(number=position + 1, starts=json.dumps(pages[position][:60]), of=of))
    _, kept_reading = await quick_reading_instead(pdf)
    checked = await last_checked(score_id, [answer.page for answer in answers if answer.stopped])
    to_give_back = False

    def falling_back(when: str) -> str:
        if not before.shown:
            return FALLING_BACK.format(when=when, kept=kept_reading)
        return (PART_STAYS.format(when=when, code=before.score_id, given=careful_pages.page_runs(sorted(before.shown)), of=of)
                + ("\n" + correct_again(before.score_id, corrections) if corrections else ""))

    try:
        while True:
            raw, version = await anyio.to_thread.run_sync(store.get_versioned, handed_key(score_id))
            before = careful_pages.Record.load(raw)
            corrections = await corrections_of(before.score_id)
            spent = any(answer.kind != careful_pages.NO_MUSIC for answer in answers)
            handed = before.with_answers(answers, checked)
            if handed.answer:
                log("use_careful_reading", platform=source, pages=len(answers), answer="same_again")
                return CallToolResult(content=[TextContent(type="text", text=handed.answer)])
            covered, code, again = handed.coverage(pdf_pages), None, []
            try:
                built, named, covered = await built_from(covered) if covered.lists else (None, {}, covered)
            except UserError as error:
                return refused(source, error, covered, GROUP_REFUSED, falling_back)
            if built:
                await add_picture_doubts(pdf, covered, built, named)
                again = handed.to_read_again(built.doubts)
            handed.sent_back = sorted({doubt.page for doubt in again})
            if again:
                handed.send_back(again)
                handed.answer = sent_back_text(score_id, SENT_BACK_IN_GROUPS, again)
            elif built:
                if not (handed.charged or to_give_back):
                    if not await take("draft", source):
                        log("limit", tool="use_careful_reading", platform=source)
                        return error_result(with_reset(LIMIT_MESSAGE))
                    to_give_back = True
                code = await store_careful_score(built, covered, pdf_pages)
                moved, without_a_place = [], []
                if corrections:
                    score_before = await anyio.to_thread.run_sync(store.get, f"scores/{before.score_id}")
                    moved, without_a_place = await in_turn(jobs.corrections_moved, corrections, score_before, before.shown, built, named)
                    await anyio.to_thread.run_sync(store.put, corrected_key(code), json.dumps(moved).encode())
                handed.charged, handed.score_id, handed.shown = True, code, as_shown(built, named, covered)
                handed.answer = group_text(source, code, score_id, pdf_id, built, named, covered, handed, of, before.shown, spent, moved, without_a_place)
            if await anyio.to_thread.run_sync(store.put_if, handed_key(score_id), handed.dump(), version):
                to_give_back = to_give_back and handed.charged == before.charged
                break
    finally:
        if to_give_back:
            await take("draft", source, -1)
    if not built:
        if not covered.awaited:
            return nothing_read(source, covered, falling_back(NO_CAREFUL_READING))
        log("use_careful_reading", platform=source, pages=0, answer="no_notes_yet", not_read=covered.not_read)
        return CallToolResult(content=[TextContent(type="text", text=NO_NOTES_YET.format(
            next_group=next_step_of_the_reading(source, score_id, pdf_id, covered, of, spent)))])
    for number, page in handed.pages.items():
        if page.second_answer == careful_pages.NOTES and before.pages[number].second_answer != careful_pages.NOTES and number in built.bars:
            for rule in page.doubted:
                output_checks.recheck(rule, number, any(doubt.rule == rule and doubt.page == number for doubt in built.doubts))
    for doubt in again:
        if doubt.page not in before.pages or not before.pages[doubt.page].doubted:
            output_checks.report(doubt.rule, [doubt.page])
    if again:
        log_sent_back(source, covered, again)
    else:
        if "digest" in pdf and not covered.awaited:
            await keep_careful(pdf_id, pdf, code)
        log_careful_score(source, built, named, covered, pdf_pages)
    return CallToolResult(content=[TextContent(type="text", text=handed.answer)])


def next_pages(source: str, covered: careful_pages.Coverage) -> str:
    group, room = for_product(CAREFUL_GROUP, source), CAREFUL_PAGES - len(covered.in_score + covered.not_read)
    return careful_pages.page_runs(covered.awaited[:min(group, room or group)])


def next_group(source: str, score_id: str, covered: careful_pages.Coverage) -> str:
    return NEXT_GROUP.format(pages=next_pages(source, covered), step=for_product({"claude": 1, "other": 4}, source), reading=clean_id(score_id))


def ask_for_more(source: str, covered: careful_pages.Coverage, of: str) -> str:
    read = careful_pages.page_runs(covered.in_score) if covered.in_score else "no page"
    return ASK_FOR_MORE.format(read=read, of=of, why=why_absent(covered), pages=next_pages(source, covered),
                               minutes=careful_minutes(CAREFUL_GROUP["other"], source))


def next_step_of_the_reading(source: str, score_id: str, pdf_id: str, covered: careful_pages.Coverage, of: str, spent: bool) -> str:
    following = next_group(source, score_id, covered)
    if source == "claude":
        return following
    following += LOST_SANDBOX.format(pdf_id=clean_id(pdf_id))
    return ask_for_more(source, covered, of) + ONLY_AFTER_A_YES + following if spent else following


def as_shown(built: from_notes.HandIn, named: dict[int, str], covered: careful_pages.Coverage) -> dict[int, str]:
    return {number: hashlib.sha256("\n".join([page, *(named[bar] for bar in built.bars[number])]).encode()).hexdigest()[:16]
            for number, page in covered.lists}


def measures_of(built: from_notes.HandIn, named: dict[int, str], pages: list[int]) -> str:
    bars = [bar for page in pages for bar in built.bars[page]]
    return f"measures {named[min(bars)]} to {named[max(bars)]}"


def group_text(source: str, code: str, score_id: str, pdf_id: str, built: from_notes.HandIn, named: dict[int, str],
               covered: careful_pages.Coverage, handed: careful_pages.Record, of: str, shown_before: dict[int, str], spent: bool,
               corrections: list[dict], without_a_place: list[dict]) -> str:
    given, bars = careful_pages.page_runs(covered.in_score), list(named.values())
    notes = notes_for_the_user(built, named, covered, handed.second_answer)
    if corrections:
        notes += correct_again(code, corrections)
    if without_a_place:
        notes += CORRECTIONS_WITHOUT_A_PLACE.format(corrections=word_for_word(without_a_place))
    if both := handed.both_notes_and_no_music(covered.in_score):
        notes += NOTES_AND_NO_MUSIC.format(pages=careful_pages.page_runs(both), those="that page" if len(both) == 1 else "those pages")
    if source != "claude":
        unseen = [number for number, said in handed.shown.items() if shown_before.get(number) != said]
        if changed := sorted(set(unseen) & set(shown_before)):
            notes += SHOWN_BEFORE.format(pages=careful_pages.page_runs(changed))
        to_draw = DRAW_NOW.format(code=code, drawn=measures_of(built, named, unseen)) if unseen else NOTHING_NEW_TO_DRAW
        if handed_in_before := [number for number in handed.shown if number not in unseen]:
            to_draw += HANDED_IN_BEFORE.format(held=measures_of(built, named, handed_in_before))
        if covered.awaited:
            return PART_STORED_AND_ASK.format(
                code=code, first=bars[0], last=bars[-1], given=given, of=of, waiting=careful_pages.page_runs(covered.awaited),
                are=is_or_are(covered.awaited), in_doubt=notes, to_draw=to_draw,
                next_group=next_step_of_the_reading(source, score_id, pdf_id, covered, of, spent))
        if shown_before:
            notes += to_draw
    if covered.awaited:
        waiting = careful_pages.page_runs(covered.awaited)
        return PART_STORED.format(code=code, first=bars[0], last=bars[-1], given=given, of=of, waiting=waiting, waiting_first=waiting.capitalize(),
                                  are=is_or_are(covered.awaited), why=why_absent(covered), in_doubt=notes, next_group=next_group(source, score_id, covered))
    part_only = NO_MUSIC_ON.format(given=given, of=of, no_music=careful_pages.page_runs(covered.no_music),
                                   have="has" if len(covered.no_music) == 1 else "have") if covered.no_music else ""
    return careful_score_text(code, built, named, part_only + beyond_the_limit(covered, given, of), notes)


def is_or_are(numbers: list[int]) -> str:
    return "is" if len(numbers) == 1 else "are"


async def built_from(covered: careful_pages.Coverage) -> tuple[from_notes.HandIn | None, dict[int, str], careful_pages.Coverage]:
    with stage("parse"):
        try:
            built = await in_turn(jobs.hand_in, [page for _, page in covered.lists])
        except UserError:
            if not covered.unfinished:
                raise
            covered = replace(covered, lists=[(number, page) for number, page in covered.lists if number not in covered.unfinished],
                              not_read=sorted([*covered.not_read, *covered.unfinished]), unfinished=[])
            if not covered.lists:
                return None, {}, covered
            built = await in_turn(jobs.hand_in, [page for _, page in covered.lists])
        named = {measure.number: measure.name for measure in (await in_turn(jobs.score_index, built.score)).measures}
    return built, named, covered


async def add_picture_doubts(pdf: dict, covered: careful_pages.Coverage, built: from_notes.HandIn, named: dict[int, str]) -> None:
    try:
        built.doubts.extend(await picture_doubts(pdf, [page for _, page in covered.lists], built, named))
    except Exception as error:
        output_checks.not_run(picture_check.MEASURED, sorted(built.bars), type(error).__name__)


def nothing_read(source: str, covered: careful_pages.Coverage, fallback: str) -> CallToolResult:
    why = (NO_MUSIC_AT_ALL if not covered.not_read else NOTHING_READ if not covered.no_music else NO_NOTES_AT_ALL.format(
        not_read=careful_pages.page_runs(covered.not_read), no_music=careful_pages.page_runs(covered.no_music)))
    log("use_careful_reading", platform=source, error="ScoreError", reason=why, not_read=covered.not_read, outcome="user_error")
    return error_result(why + fallback)


def refused(source: str, error: UserError, covered: careful_pages.Coverage, page_refused: str, falling_back) -> CallToolResult:
    log("use_careful_reading", platform=source, **logged(error), pages=len(covered.lists), outcome="user_error")
    whole = isinstance(error, from_notes.WholePieceError)
    return error_result((CANNOT_BE_BUILT if whole else page_refused) + str(error) + falling_back(NO_CAREFUL_READING if whole else REFUSED_AGAIN))


def log_sent_back(source: str, covered: careful_pages.Coverage, doubts: list[from_notes.Doubt]) -> None:
    log("use_careful_reading", platform=source, pages=len(covered.lists), answer="sent_back", sent_back=sorted({doubt.page for doubt in doubts}))


def sent_back_text(score_id: str, text: str, doubts: list[from_notes.Doubt]) -> str:
    return text.format(reasons="\n".join(f"- {doubt.reason}" for doubt in doubts), score_id=clean_id(score_id))


def bars_to_shade(built: from_notes.HandIn, covered: careful_pages.Coverage) -> list[int]:
    return sorted({bar for doubt in built.doubts for bar in doubt.bars or built.bars[doubt.page]}
                  | {bar for number in covered.unfinished for bar in built.bars[number]})


async def store_careful_score(built: from_notes.HandIn, covered: careful_pages.Coverage, pdf_pages: int) -> str:
    code, shaded = secrets.token_hex(8).upper(), json.dumps(bars_to_shade(built, covered)).encode()
    if covered.lacks:
        await anyio.to_thread.run_sync(store.put, partial_key(code), json.dumps(only_part(covered, page_count(pdf_pages))).encode())
    await anyio.to_thread.run_sync(store.put, shaded_key(code), shaded)
    await anyio.to_thread.run_sync(store.put, doubted_key(code), shaded)
    await anyio.to_thread.run_sync(store.put, f"scores/{code}", built.score)
    return code


def only_part(covered: careful_pages.Coverage, of: str) -> dict[str, str]:
    given, missing = careful_pages.page_runs(covered.in_score), [*covered.awaited, *covered.not_read]
    why = (NOT_IN_IT.format(pages=careful_pages.page_runs(covered.awaited).capitalize(), are=is_or_are(covered.awaited)) if covered.awaited else "")
    why += why_absent(covered) + (NUMBERS_AFTER_A_GAP if missing and min(missing) < covered.in_score[-1] else "")
    return {"warning": ONLY_PART.format(given=given, of=of, why=why), "caption": ONLY_PART_CAPTION.format(given=given, of=of)}


def why_absent(covered: careful_pages.Coverage) -> str:
    not_read, no_music, beyond = covered.not_read, covered.no_music, covered.beyond
    return ((COULD_NOT_BE_MADE_OUT.format(pages=careful_pages.page_runs(not_read), it="it is" if len(not_read) == 1 else "they are") if not_read else "")
            + (TAKEN_FOR_NO_MUSIC.format(pages=careful_pages.page_runs(no_music).capitalize(), were="was" if len(no_music) == 1 else "were") if no_music else "")
            + (OVER_THE_LIMIT.format(count=CAREFUL_PAGES, pages=careful_pages.page_runs(beyond), are=is_or_are(beyond)) if beyond else ""))


def log_careful_score(source: str, built: from_notes.HandIn, named: dict[int, str], covered: careful_pages.Coverage, pdf_pages: int) -> None:
    log("use_careful_reading", platform=source, pages=len(covered.lists), pdf_pages=pdf_pages, bars=len(named),
        chars_in=sum(len(page) for _, page in covered.lists), bars_shaded=len(bars_to_shade(built, covered)), not_read=covered.not_read,
        unfinished=covered.unfinished, waiting=covered.awaited or None)


def beyond_the_limit(covered: careful_pages.Coverage, given: str, of: str) -> str:
    return BEYOND_THE_LIMIT.format(count=CAREFUL_PAGES, beyond=pages_named(covered.beyond), given=given, of=of,
                                   verb=is_or_are(covered.beyond)) if covered.beyond else ""


def notes_for_the_user(built: from_notes.HandIn, named: dict[int, str], covered: careful_pages.Coverage, second_answer) -> str:
    unfinished, not_read = covered.unfinished, covered.not_read
    notes = still_in_doubt(built, named, second_answer) + "".join(f"Note for the user: \"{said}\"\n" for said in built.notes)
    notes += UNFINISHED_NOTE.format(
        pages=pages_named(unfinished), it="that page" if len(unfinished) == 1 else "those pages", are=is_or_are(unfinished),
        held="; ".join(f"page {number}: {len(built.bars[number])} bar{'s' * (len(built.bars[number]) != 1)}" for number in unfinished)) if unfinished else ""
    return notes + (NOT_READ_NOTE.format(pages=pages_named(not_read), it="that page is" if len(not_read) == 1 else "those pages are") if not_read else "")


def careful_score_text(code: str, built: from_notes.HandIn, named: dict[int, str], part_only: str, notes: str) -> str:
    bars, parts = list(named.values()), len(ET.fromstring(built.score).findall("part"))
    return (f"score_id: {code}\nThe careful reading is stored: measures {bars[0]} to {bars[-1]}.{part_only}\nIt is "
            "analysed and drawn as an attached MusicXML file is.\n" + (SEVERAL_PARTS.format(parts=parts) if parts > 1 else "") +
            "Note for the user: \"The page shows my careful reading of your score. It can still contain mistakes, so check "
            f"it against your copy.\"\n{notes}"
            f"score_id {code} is ready for draft_analysis.")


def still_in_doubt(built: from_notes.HandIn, named: dict[int, str], second_answer) -> str:
    grouped: dict[tuple[int, str, str | None], list[from_notes.Doubt]] = {}
    for doubt in sorted(built.doubts, key=lambda doubt: doubt.page):
        if built.bars[doubt.page]:
            grouped.setdefault((doubt.page, doubt.said, second_answer(doubt)), []).append(doubt)
    notes = []
    for (page, said, second), doubts in grouped.items():
        checked = AFTER_A_SECOND_ANSWER.get(second, NOT_READ_AGAIN)
        if all(doubt.bars for doubt in doubts):
            names = [named[bar] for bar in sorted({bar for doubt in doubts for bar in doubt.bars})]
            bars, one = picture_check.listed(names), len(names) == 1
            next_to = said in (picture_check.BAR_MISSING, picture_check.BAR_MISSING_FIRST)
            shaded = (SHADED_NEXT_TO if next_to else SHADED_NAMED)[not one].format(bars=bars.capitalize())
            said = said.format(page=page, bars=bars, verb="does" if one else "do")
        else:
            page_bars = built.bars[page]
            shaded = SHADED_PAGE[len(page_bars) > 1].format(first=named[page_bars[0]], last=named[page_bars[-1]])
            if any(doubt.rule == picture_check.HEADS_NOT_WRITTEN for doubt in doubts):
                said = said.format(page=page, bars="some bars", verb="do")
        notes.append(STILL_IN_DOUBT.format(said=said, checked=checked, shaded=shaded))
    return "".join(notes)


def doubted_key(score_id: str) -> str:
    return f"scores/{clean_id(score_id)}.doubted"


async def first_sent(pdf_id: str) -> str:
    return (pdf_id and await anyio.to_thread.run_sync(store.get, first_sent_key(pdf_id)) or pdf_id.encode()).decode()


def first_sent_key(pdf_id: str) -> str:
    return f"scores/{pdf_id}.first-sent"


def under_way_key(score_id: str, pdf: dict) -> str | None:
    if caller():
        return fact_key(clean_id(score_id), f"under-way-{caller()}")
    return fact_key(pdf["file"], "under-way") if pdf.get("file") else None


async def reading_under_way(score_id: str, pdf: dict) -> str | None:
    key = under_way_key(score_id, pdf)
    known = key and await anyio.to_thread.run_sync(store.get, key)
    return known.decode() if known and await goes_on(known.decode(), pdf["pages"]) else None


async def goes_on(reading: str, pages: int) -> bool:
    handed = await record_of_pages(reading)
    return "finished" not in await careful_record(reading) and bool(handed.coverage(pages).awaited or handed.sent_back)


async def pages_begun(score_id: str, pdf: dict) -> list[int]:
    if not (reading := await reading_under_way(score_id, pdf)):
        return []
    handed = await record_of_pages(reading)
    covered = handed.coverage(pdf["pages"])
    begun = await notes_begun(reading, await careful_record(reading), covered.awaited)
    return sorted({*answered_pages(covered, pdf["pages"]), *begun} - set(handed.sent_back))


async def careful_record(reading: str) -> dict:
    return json.loads(await anyio.to_thread.run_sync(store.get, careful_key(reading)) or b"{}")


def answered_pages(covered: careful_pages.Coverage, pages: int) -> list[int]:
    return [number for number in range(1, pages + 1) if number not in covered.awaited and number not in covered.beyond]


def log_name(reading: str) -> str:
    return hashlib.sha256(clean_id(reading).encode()).hexdigest()[:8]


def careful_key(score_id: str) -> str:
    return f"scores/{clean_id(score_id)}.careful"


LINK_NOT_A_SCORE = (
    "The link gave something other than a score file, usually a web page: a sign-in page when the file is "
    "not shared publicly, or a page about the file rather than the file itself. What works: the file shared so "
    f"anyone with the link can view it, or a direct link to it. The file is {FILES_TAKEN}."
)
NOT_THE_FILE_ITSELF = {"web page", "text", "xml", "empty", "unknown"}
LINK_ANSWERED = (
    "The link answered with an error (HTTP {status}). A link that works opens in a private browser window and is "
    "shared so anyone with the link can view it."
)


def link_host(url: str) -> str:
    try:
        host = (urlparse(url.strip()).hostname or "").lower()
    except ValueError:
        return "other"
    if is_imslp(host):
        return "imslp"
    return {"drive.google.com": "google_drive", "docs.google.com": "google_drive", "dropbox.com": "dropbox",
            "www.dropbox.com": "dropbox"}.get(host, "other")


@mcp.tool(
    title="Open a score from a link",
    description=(
        f"Downloads the user's score from a link they gave: a direct link to {FILES_TAKEN}, "
        f"or a Google Drive or Dropbox share link to one (https only, at most {MOST_MEGABYTES} MB). Returns a "
        f"score_id for draft_analysis (MusicXML, MIDI) or a pdf_id for read_fetched_pdf ({PDF_OR_PHOTO}). IMSLP links are not "
        "downloaded; the result explains why and what works instead. The server analyses only files that reach it "
        "this way or through choose_score, not a copy found by a web search or made in a code sandbox."
    ),
    annotations=stores("Open a score from a link", open_world=True),
)
@observed
async def fetch_score(ctx: Context, url: str) -> CallToolResult:
    source, host = platform(ctx), link_host(url)
    try:
        with stage("fetch"):
            data = await download(direct_link(url))
    except httpx.HTTPStatusError as error:
        log("fetch_score", platform=source, host=host, error="HTTPStatusError", status=error.response.status_code)
        return error_result(LINK_ANSWERED.format(status=error.response.status_code))
    except ScoreError as error:
        log("fetch_score", platform=source, host=host, **logged(error))
        return error_result(str(error))
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as error:
        log("fetch_score", platform=source, host=host, error=type(error).__name__)
        return error_result("The link could not be reached. A link that works opens in the user's browser.")
    try:
        arrival = await arrived(data)
    except FileRefused as error:
        log("fetch_score", platform=source, host=host, **logged(error))
        return error_result(LINK_NOT_A_SCORE if error.kind in NOT_THE_FILE_ITSELF else str(error))
    if refused := await take_score(caller(), source):
        log("limit", tool="fetch_score", platform=source, per=refused)
        return error_result(new_score_refused(refused))
    code = await keep_score(arrival)
    await keep_paid(code, caller())
    log("fetch_score", platform=source, host=host, kind=arrival.kind, score_bytes=len(data))
    return CallToolResult(content=[TextContent(type="text", text=next_step(arrival, code))])


async def keep_score(arrival: Arrival, code: str | None = None) -> str:
    code = code or secrets.token_hex(8).upper()
    await anyio.to_thread.run_sync(store.put, f"scores/{code}.pdf" if arrival.needs_reading else f"scores/{code}", arrival.data)
    return code


def next_step(arrival: Arrival, code: str) -> str:
    if arrival.needs_reading:
        made = "a picture, kept as a PDF," if arrival.kind in PICTURES else "a PDF,"
        return f"pdf_id: {code}\nIt is {made} for read_fetched_pdf ({PDF_NEXT})."
    made = "a MIDI file, rebuilt as a score," if arrival.kind == "midi" else "a MusicXML score,"
    return f"score_id: {code}\nIt is {made} ready for draft_analysis."


CLAUDE_DESCRIPTIONS = {
    "careful_reading": (
        "Returns the steps for a careful reading of a PDF, from the reading id or score_id that read_fetched_pdf "
        "returned: helper agents read one page each through look_at_page, and the pages are handed in with "
        "use_careful_reading. Because it starts helper agents, it is for after the user's yes to a careful reading."
    ),
    "use_careful_reading": (
        "Takes the pages the helpers read in the steps careful_reading returns, one note list (starting 'N1 page=') for "
        "each page, builds the score from them and returns a new score_id for draft_analysis, with a note about the careful "
        "reading for the user. A longer piece is handed in a group of pages at a time: the pages of every group are kept "
        "and built into one score, and the result says which pages it holds and which come next."
    ),
    "draft_analysis": DRAFT_ANALYSIS_USE + CLAUDE_SCORE_INPUT_HELP,
    "correct_bars": CORRECT_BARS_DESCRIPTION.replace("read_pdf", "read_fetched_pdf"),
}


@mcp.custom_route("/files/{name}", methods=["GET"])
async def files(request: Request) -> Response:
    name = request.path_params["name"]
    data = None
    if re.fullmatch(r"[A-Za-z0-9_-]+\.(png|pdf|musicxml|mid|rntxt)", name):
        data = await anyio.to_thread.run_sync(store.get, f"files/{name}")
        if data is None and name.endswith((WORKSHEET, ".mid")):
            async with files_being_made.setdefault(name, asyncio.Lock()):
                data = await anyio.to_thread.run_sync(store.get, f"files/{name}")
                if data is None:
                    try:
                        async with verovio_request(DRAWING_WAIT):
                            data = await made_when_opened(name)
                    except verovio_workers.WorkersBusy:
                        log("worksheet", outcome="busy")
                        return Response("The service is busy right now. Please try again in a minute.",
                                        status_code=503, headers={"Retry-After": "60"})
                    except Exception as error:
                        log("worksheet", error=type(error).__name__, stack_trace=traceback.format_exc())
                        return Response("This file could not be made; the analysis PDF is unaffected.",
                                        status_code=500)
                    if data:
                        await anyio.to_thread.run_sync(store.put, f"files/{name}", data)
    if not data:
        return Response("This file has expired; pages are kept for 90 days.", status_code=404)
    media_types = {"png": "image/png", "pdf": "application/pdf", "musicxml": "application/vnd.recordare.musicxml+xml",
                   "mid": "audio/midi", "rntxt": "text/plain; charset=utf-8"}
    extension = name.rsplit(".", 1)[1]
    friendly = ("worksheet" if name.endswith(WORKSHEET) else "clean-copy" if name.endswith(f"{CLEAN_FILE}.{extension}")
                else "analysis")
    disposition = "inline" if extension == "png" else "attachment"
    return Response(data, media_type=media_types[extension], headers={
        "Content-Disposition": f'{disposition}; filename="{friendly}.{extension}"',
        "Content-Security-Policy": "sandbox",
        "X-Content-Type-Options": "nosniff",
    })


@mcp.custom_route("/kit/{name}", methods=["GET"])
async def kit(request: Request) -> Response:
    name = request.path_params["name"]
    if name not in KIT_FILES:
        return Response("No such file.", status_code=404)
    return Response((KIT / name).read_bytes(), media_type="text/plain; charset=utf-8", headers={"X-Content-Type-Options": "nosniff"})


@mcp.custom_route("/source", methods=["GET"])
async def source_of_what_runs(request: Request) -> Response:
    return RedirectResponse(SOURCE)


UPLOAD_HEADERS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS",
                  "Access-Control-Allow-Headers": "content-type, x-device"}


async def body_within_limit(request: Request) -> bytes:
    if (announced := bytes_named(request.headers.get("content-length"))) > MAX_SCORE_BYTES:
        raise FileRefused(TOO_LARGE, "not looked at", announced)
    return await within_limit(request.stream(), bytes_named(request.query_params.get("bytes")))


def upload_refused(message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status, headers=UPLOAD_HEADERS)


@mcp.custom_route("/upload", methods=["POST", "OPTIONS"])
async def upload(request: Request) -> Response:
    if request.method == "OPTIONS":
        return Response(status_code=204, headers=UPLOAD_HEADERS)
    source = "claude" if (request.headers.get("origin") or "").endswith(".claudemcpcontent.com") else "other"
    code = clean_id(request.query_params.get("id", ""))
    waiting = await anyio.to_thread.run_sync(store.get, f"scores/{code}.waiting") if code else None
    mark = {"ours": True} if waiting == OWN_TEST_CARD else {}
    try:
        with anyio.fail_after(DOWNLOAD_SECONDS):
            data = await body_within_limit(request)
    except FileRefused as error:
        log("upload", platform=source, **mark, **logged(error))
        return upload_refused(str(error), 413)
    except TimeoutError:
        log("upload", platform=source, **mark, error="too slow")
        return upload_refused(f"The file took longer than {DOWNLOAD_SECONDS} seconds to arrive. Choose it again.", 408)
    if waiting is None:
        log("upload", platform=source, error="no card")
        return upload_refused("This card has expired. Ask Claude for a new one.", 404)
    for key in (f"scores/{code}", f"scores/{code}.pdf"):
        if await anyio.to_thread.run_sync(store.get, key) is not None:
            log("upload", platform=source, **mark, error="already chosen")
            return upload_refused("A file was already chosen in this card. To choose another, ask Claude for a new card.", 409)
    try:
        arrival = await arrived(data)
    except FileRefused as error:
        log("upload", platform=source, **mark, **logged(error))
        return upload_refused(str(error), 415)
    except verovio_workers.WorkersBusy:
        log("upload", platform=source, **mark, error="busy", file_kind=kind_of(data), file_bytes=len(data))
        return upload_refused(BUSY_CARD, 503)
    device = request.headers.get("x-device") or request.query_params.get("device", "")
    person = f"device:{device}" if re.fullmatch(r"[0-9a-f]{32}", device) else None
    if earlier := await sent_before(person, data):
        await anyio.to_thread.run_sync(store.put, first_sent_key(code), earlier.encode())
    else:
        if refused := await take_score(person, source):
            log("upload", platform=source, **mark, error=f"{refused} limit")
            return upload_refused(with_reset(UPLOAD_PERSON_MESSAGE if refused == "person" else UPLOAD_LIMIT_MESSAGE), 429)
        await remember_sent(person, data, code)
        await keep_paid(code, person)
    await keep_score(arrival, code)
    log("upload", platform=source, **mark, kind=arrival.kind, score_bytes=len(data))
    return JSONResponse({"kind": "picture" if arrival.kind in PICTURES else arrival.kind}, headers=UPLOAD_HEADERS)


@mcp.custom_route("/read-work", methods=["POST"])
async def read_work(request: Request) -> Response:
    asked = request.headers
    try:
        data = await body_within_limit(request)
    except FileRefused:
        return Response(status_code=413)
    if asked.get("x-read-machine", MACHINE) != MACHINE:
        return Response(status_code=ANOTHER_MACHINE)
    digest = hashlib.sha256(data).hexdigest()
    card_key = card_of(digest, await anyio.to_thread.run_sync(for_homr, data))
    held = json.loads(await anyio.to_thread.run_sync(store.get, marker_of(card_key)) or b"{}")
    if not asked.get("x-read-token") or held.get("token") != asked["x-read-token"]:
        return Response(status_code=403)
    result, details = await pdf_work(data, digest, asked["x-read-source"], card_key, asked["x-read-token"],
                                     asked["x-read-arrived"] == "1", asked.get("x-read-person"))
    card = isinstance(result, dict)
    return JSONResponse({"card": result if card else None, "refusal": None if card else result.model_dump(mode="json"),
                         "details": details})


@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request) -> Response:
    return Response("ok")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {"severity": record.levelname, "message": record.getMessage(), "logger": record.name, **ours()}
        if record.exc_info:
            entry["stack_trace"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def start_tracing(service: str) -> None:
    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(BatchSpanProcessor(CloudTraceSpanExporter(project_id=PROJECT)))
    trace.set_tracer_provider(provider)


def main() -> None:
    if sys.argv[1:2] == ["--list-files"]:
        read_ahead.save(SERVER_FILES, verovio_workers.library_files())
        return
    verovio_workers.start()
    write_line({"severity": "INFO", "message": "server imported", "imports_s": round(STARTED - IMPORTS_BEGUN, 1), "homr_reads_scans": HOMR_READS_SCANS,
                "read_ahead": read_ahead.report})
    if service := os.environ.get("K_SERVICE"):
        start_tracing(service)
    app = mcp.streamable_http_app(
        stateless_http=True,
        json_response=False,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.WARNING, handlers=[handler], force=True)
    tool_calls = logging.getLogger("mcp.server.mcpserver.server")
    tool_calls.setLevel(logging.INFO)
    tool_calls.addFilter(lambda record: record.levelno > logging.INFO or record.msg.startswith("Tool %r rejected arguments"))
    server = HttpServer(uvicorn.Config(marked_as_ours(traced(only_through_the_proxy(own_tests_known(without_event_stream(app))))), host="0.0.0.0", port=PORT, log_level="warning",
                                       log_config=None))
    server.run()
    if not server.started:
        sys.exit(STARTUP_FAILURE)


if __name__ == "__main__":
    main()
