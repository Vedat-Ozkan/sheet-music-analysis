import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from server import app
from tests.test_server_process import CLAUDE_CALL, called
from tests.test_structured_results import served  # noqa: F401

LINK = "https://example.com/private-folder/my-own-score.pdf?token=abc123"


@pytest.fixture
def spans(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(app, "tracer", provider.get_tracer("test"))
    return exporter


def everything_traced(exporter):
    return repr([(span.name, span.status.description, dict(span.attributes or {}),
                  [(event.name, dict(event.attributes or {})) for event in span.events]) for span in exporter.get_finished_spans()])


@pytest.mark.parametrize("failure", [
    lambda: httpx.HTTPStatusError(f"Client error '404 Not Found' for url '{LINK}'",
                                  request=httpx.Request("GET", LINK), response=httpx.Response(404, request=httpx.Request("GET", LINK))),
    lambda: httpx.InvalidURL(f"Invalid URL {LINK!r}"),
    lambda: RuntimeError(f"unexpected, while fetching {LINK}"),
])
def test_a_failed_link_download_puts_no_part_of_the_link_in_the_traces(served, spans, monkeypatch, failure):  # noqa: F811
    address, _, _ = served

    async def failing(url):
        raise failure()

    monkeypatch.setattr(app, "download", failing)
    called(address, CLAUDE_CALL, "fetch_score", url=LINK)
    traced = everything_traced(spans)
    assert "fetch_score" in traced and "fetch" in traced
    assert "private-folder" not in traced and "abc123" not in traced, traced
