from __future__ import annotations

import json
import threading
from typing import Any

import pytest

from gofer.ui.brain_research import checked_research_citations, pinned_quote
from tests.helpers.brain_library import library as library  # noqa: F401 - fixture
from tests.unit.test_brain_library import opened


@pytest.mark.parametrize(
    "text,quote,exact",
    [
        ("An exact\n  passage.", "An exact passage.", "An exact\n  passage."),
        ("The ‘quoted’\u00a0text.", "The 'quoted' text.", "The ‘quoted’\u00a0text."),
        ("A cafe\u0301 opened.", "A café opened.", "A cafe\u0301 opened."),
        ("Evidence costs 100 dollars.", "Evidence costs 10 dollars.", None),
        ("Alpha separated from omega.", "Alpha...omega.", None),
        ("Exact words.", "exact words.", None),
        ("A passage.", "  ", None),
    ],
)
def test_quote_formatting_restores_exact_source_text_without_changing_words(text, quote, exact):
    assert pinned_quote(text, quote) == exact


def test_quote_cannot_be_reattributed_to_another_passage():
    evidence = [
        {"id": "e1", "text": "First observation."},
        {"id": "e2", "text": "Different evidence."},
    ]
    output = {
        "claims": [
            {"text": "Claim", "citations": [{"evidence": "e1", "quote": "Different evidence."}]}
        ]
    }
    _, problems = checked_research_citations(output, evidence)
    assert len(problems) == 1 and problems[0]["evidence"] == "e1"


def response(evidence_id: str, quote: str) -> dict[str, Any]:
    return {
        "title": "Findings",
        "claims": [
            {
                "text": "A supported finding.",
                "support": "paraphrased",
                "citations": [{"evidence": evidence_id, "quote": quote}],
            }
        ],
    }


@pytest.mark.parametrize("failure", ["quote", "id"])
def test_report_corrects_invalid_citation_once_using_same_pinned_sources(
    library, tmp_path, failure
):
    brain, doc = opened(library, tmp_path)
    calls = []

    def generate(prompt, provider, cancel):
        calls.append(prompt)
        assert provider == {"id": "cursor"}
        if len(calls) == 1:
            return response("wrong-id" if failure == "id" else "e2", "Invented quote")
        assert "Citation correction:" in prompt
        assert (
            "Unknown evidence ID" in prompt if failure == "id" else "Quote is not present" in prompt
        )
        evidence = json.loads(prompt.split("Evidence:\n")[1].split("\nCitation correction:")[0])
        source = next(item for item in evidence if "exact evidence" in item["text"])
        return response(source["id"], "exact evidence")

    library.generate = generate
    result = library.report(
        {
            "brainId": brain["id"],
            "docIds": [doc["id"]],
            "question": "Evidence?",
            "provider": {"id": "cursor"},
            "allowCloudForTask": True,
        },
        threading.Event(),
        lambda _: None,
    )
    report = library.entity("reports", result["reportId"])
    assert len(calls) == 2
    assert report["citations"][0]["quote"] == "exact evidence"
    assert report["citations"][0]["quote"] in report["citations"][0]["snapshot"]


@pytest.mark.parametrize(
    "budget,cancelled,expected_calls", [(100, False, 2), (1, False, 1), (100, True, 1)]
)
def test_failed_correction_never_publishes_and_respects_budget_and_cancellation(
    library, tmp_path, budget, cancelled, expected_calls
):
    brain, doc = opened(library, tmp_path)
    calls = []
    cancel = threading.Event()

    def generate(prompt, provider, event):
        calls.append(prompt)
        if cancelled:
            event.set()
        return response("e1", "Invented")

    library.generate = generate
    with pytest.raises(InterruptedError if cancelled else ValueError):
        library.report(
            {
                "brainId": brain["id"],
                "docIds": [doc["id"]],
                "question": "Evidence?",
                "allowCloudForTask": True,
                "turnBudget": budget,
            },
            cancel,
            lambda _: None,
        )
    assert len(calls) == expected_calls
    assert library.entities("reports") == []
    assert not (tmp_path / "brain" / "Reports").exists()


def test_final_summary_cannot_cite_a_synthetic_join_of_separate_quotes(library, tmp_path):
    brain, doc = opened(library, tmp_path)
    doc["blocks"] = [
        {"id": f"b{i}", "text": "Beginning. " + "filler " * 12000 + "Ending."} for i in range(3)
    ]
    library.put("documents", doc)
    calls = []

    def generate(prompt, provider, cancel):
        calls.append(prompt)
        if len(calls) == 1:
            partial = response("e1", "Beginning.")
            partial["claims"][0]["citations"].append({"evidence": "e1", "quote": "Ending."})
            return partial
        if len(calls) == 2:
            return response("e1", "Beginning.\n\nEnding.")
        assert "Citation correction:" in prompt
        return response("e1", "Beginning.")

    library.generate = generate
    result = library.report(
        {
            "brainId": brain["id"],
            "docIds": [doc["id"]],
            "question": "Evidence?",
            "allowCloudForTask": True,
        },
        threading.Event(),
        lambda _: None,
    )
    assert len(calls) == 3
    assert library.entity("reports", result["reportId"])["citations"][0]["quote"] == "Beginning."


@pytest.mark.parametrize("budget", [3, 4])
def test_intermediate_correction_reserves_turns_for_remaining_batches_and_final_report(
    library, tmp_path, budget
):
    brain, doc = opened(library, tmp_path)
    doc["blocks"] = [
        {"id": f"b{i}", "text": f"Observation {i}. " + "filler " * 460} for i in range(81)
    ]
    library.put("documents", doc)
    calls = []

    def generate(prompt, provider, cancel):
        calls.append(prompt)
        if len(calls) == 1:
            return response("e1", "Invented")
        evidence = json.loads(
            prompt.split("Evidence:\n")[1]
            .split("\nIntermediate findings:")[0]
            .split("\nCitation correction:")[0]
        )
        source = evidence[0]
        return response(source["id"], source["text"].split(".")[0] + ".")

    library.generate = generate
    params = {
        "brainId": brain["id"],
        "docIds": [doc["id"]],
        "question": "Evidence?",
        "allowCloudForTask": True,
        "turnBudget": budget,
    }
    if budget == 3:
        with pytest.raises(ValueError, match="does not match"):
            library.report(params, threading.Event(), lambda _: None)
        assert len(calls) == 1
        assert not library.entities("reports")
    else:
        result = library.report(params, threading.Event(), lambda _: None)
        assert len(calls) == 4
        assert library.entity("reports", result["reportId"])["citations"]


def test_formatting_recovery_publishes_original_quote_and_selector_without_an_extra_turn(
    library, tmp_path
):
    brain, doc = opened(library, tmp_path)
    doc["blocks"] = [{"id": "formatting", "text": "The ‘exact’\n  evidence."}]
    library.put("documents", doc)
    calls = []

    def generate(prompt, provider, cancel):
        calls.append(prompt)
        return response("e1", "The 'exact' evidence.")

    library.generate = generate
    result = library.report(
        {
            "brainId": brain["id"],
            "docIds": [doc["id"]],
            "question": "Evidence?",
            "allowCloudForTask": True,
        },
        threading.Event(),
        lambda _: None,
    )
    citation = library.entity("reports", result["reportId"])["citations"][0]
    assert len(calls) == 1
    assert citation["quote"] == citation["selector"]["exact"] == doc["blocks"][0]["text"]


FEED = (
    "<rss><channel>"
    "<item><link>https://example.com/a</link></item>"
    "<item><link>javascript:alert(1)</link></item>"
    "<item><link>https://example.com/a</link></item>"
    "<item><link>http://example.org/b</link></item>"
    "</channel></rss>"
)


def test_web_sources_reads_links_from_a_plain_feed(monkeypatch):
    from gofer.ui import brain_research

    monkeypatch.setattr(brain_research, "fetch_public_page", lambda url, cancel: FEED)
    assert brain_research.web_sources("q", threading.Event()) == [
        "https://example.com/a",
        "http://example.org/b",
    ]


@pytest.mark.parametrize(
    "feed",
    [
        # Entity expansion ("billion laughs").
        '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaaaaaaaa">'
        '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
        "<rss><channel><item><link>https://x.test/&b;</link></item></channel></rss>",
        # External entity pointing at a local file.
        '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        "<rss><channel><item><link>&x;</link></item></channel></rss>",
        # A bare document type with no entities.
        '<!DOCTYPE rss SYSTEM "http://attacker.test/rss.dtd">' + FEED,
    ],
)
def test_web_sources_refuses_feeds_with_a_document_type(monkeypatch, feed):
    from gofer.ui import brain_research

    monkeypatch.setattr(brain_research, "fetch_public_page", lambda url, cancel: feed)
    with pytest.raises(ValueError, match="document type"):
        brain_research.web_sources("q", threading.Event())


def test_web_sources_reports_a_broken_feed_plainly(monkeypatch):
    from gofer.ui import brain_research

    monkeypatch.setattr(brain_research, "fetch_public_page", lambda url, cancel: "<rss><channel>")
    with pytest.raises(ValueError, match="valid feed"):
        brain_research.web_sources("q", threading.Event())


def test_a_capture_source_that_drips_its_headers_stops_at_the_capture_deadline(monkeypatch):
    """A source that sends a header line every 0.2 s would get a fresh 15-second wait for each
    one; the capture must still end at its own deadline and drop the connection."""
    import socket
    import time

    from gofer.ui import brain_research

    server = socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]
    dropped = threading.Event()
    stopped = threading.Event()

    def serve() -> None:
        try:
            client, _ = server.accept()
        except OSError:
            return
        with client:
            client.recv(65536)
            try:
                client.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n")
                for _ in range(50):
                    if stopped.wait(0.2):
                        return
                    client.sendall(b"X-Slow: a\r\n")
            except OSError:
                dropped.set()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    # A public answer for the name, then a connection to the loopback site in its place.
    resolve = socket.getaddrinfo

    def public(host, port, *args, **kwargs):
        if host == "slow.example":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
        return resolve(host, port, *args, **kwargs)

    monkeypatch.setattr(brain_research.socket, "getaddrinfo", public)
    connect = socket.create_connection
    monkeypatch.setattr(
        brain_research.socket,
        "create_connection",
        lambda _address, timeout=None: connect(("127.0.0.1", port), timeout=timeout),
    )
    monkeypatch.setattr(brain_research, "CAPTURE_DEADLINE_SECONDS", 1)
    started = time.monotonic()
    try:
        with pytest.raises(ValueError, match="took too long"):
            brain_research.fetch_public_page("http://slow.example/", threading.Event())
        assert time.monotonic() - started < 1 + 1
        assert dropped.wait(2)
    finally:
        stopped.set()
        server.close()
        thread.join(5)
