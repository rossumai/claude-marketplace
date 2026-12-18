"""Contract tests for MCP handlers (Phase 2f) — representative subset + harness.

Each test drives a real handler with the HTTP boundary monkeypatched to return a
canned API response, captures what the handler emits, and asserts on the request
it built and the output it shaped. No token, no network.

This catches OUR handler regressions (URL/param building, field projection,
response shaping, request-body construction). It does NOT detect live API drift —
that needs real recorded responses against a sandbox (Tier-2 live canary). The
fixtures here are hand-authored, representative shapes.

The harness (FakeHTTP + run_handler) is the reusable part; extend coverage by
adding more (handler, args, responder, assertions) cases.
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys

import pytest

import repo_lib as R

sys.path.insert(0, str(R.SERVER_PY.parent))
import server  # noqa: E402  (path must be set up before import)

BASE = "https://elis.rossum.ai"


class FakeHTTP:
    """Stand-in for server._http_request that records calls and returns canned data."""

    def __init__(self, responder):
        self.calls = []
        self._responder = responder  # (url, method, body) -> response | None

    def __call__(self, request_id, url, *, method="GET", body=None, parse_json=True):
        # parse_json is recorded so tests can assert on it (e.g. a handler that
        # asks for raw text), even though the responder still returns whatever
        # shape it wants — letting it canonical-shape per-test.
        self.calls.append({"url": url, "method": method, "body": body, "parse_json": parse_json})
        return self._responder(url, method, body)


def run_handler(monkeypatch, name, args, responder):
    """Run HANDLERS[name](args) with HTTP mocked + connection seeded; return (fake, emitted)."""
    monkeypatch.setattr(server, "_cached_base_url", BASE)
    monkeypatch.setattr(server, "_cached_token", "test-token")
    monkeypatch.setattr(server, "_token_validated", True)
    monkeypatch.setattr(server, "_cache_full_payload", lambda *a, **k: None)  # no FS writes
    fake = FakeHTTP(responder)
    monkeypatch.setattr(server, "_http_request", fake)
    emitted = []
    monkeypatch.setattr(server, "write_message", lambda msg: emitted.append(msg))
    server.HANDLERS[name](1, args)
    return fake, emitted


def emitted_payload(emitted):
    """Parse the JSON text out of the last emitted tool_result message."""
    assert emitted, "handler emitted nothing"
    text = emitted[-1]["result"]["content"][0]["text"]
    return json.loads(text)


# --- list pattern: param building + field projection + url-ref compaction ---

def test_list_queues_projects_and_compacts(monkeypatch):
    page = {
        "results": [{
            "id": 7, "name": "Q",
            "workspace": f"{BASE}/api/v1/workspaces/3",
            "schema": f"{BASE}/api/v1/schemas/4",
            "engine": f"{BASE}/api/v1/engines/99",
            "dedicated_engine": None,
            "generic_engine": None,
            "secret": "should be dropped",
        }],
        "pagination": {"total": 1, "next": None},
    }
    fake, emitted = run_handler(
        monkeypatch, "rossum_list_queues", {"workspace": 3},
        lambda url, method, body: page if "/api/v1/queues" in url else None,
    )
    # request: built the right URL with params
    assert "/api/v1/queues" in fake.calls[0]["url"]
    assert "page_size=100" in fake.calls[0]["url"]
    assert "workspace=3" in fake.calls[0]["url"]
    # output: only _QUEUE_FIELDS kept, URL refs compacted to bare ids, secret dropped
    out = emitted_payload(emitted)
    assert out["total"] == 1
    # workspace/schema and the engine triple are all in _URL_REF_FIELDS → non-null
    # URLs compacted to bare integer IDs; None engine bindings stay None
    assert out["results"] == [{
        "id": 7, "name": "Q",
        "workspace": 3, "schema": 4,
        "engine": 99,
        "dedicated_engine": None,
        "generic_engine": None,
    }]


# --- get pattern: passthrough of a single resource ---

def test_get_queue_passthrough(monkeypatch):
    resource = {"id": 7, "name": "Q", "inbox": f"{BASE}/api/v1/inboxes/2"}
    fake, emitted = run_handler(
        monkeypatch, "rossum_get_queue", {"queue_id": 7},
        lambda url, method, body: resource if url.endswith("/api/v1/queues/7") else None,
    )
    assert fake.calls[0]["url"].endswith("/api/v1/queues/7")
    assert fake.calls[0]["method"] == "GET"
    assert emitted_payload(emitted) == resource  # get does not project/compact


# --- data_storage pattern: body construction + limit capping ---

def test_data_storage_find_builds_body_and_caps_limit(monkeypatch):
    response = {"documents": [{"_id": 1}]}
    fake, emitted = run_handler(
        monkeypatch, "data_storage_find",
        {"collectionName": "vendors", "query": {"x": 1}, "limit": 5000},
        lambda url, method, body: response if "/svc/data-storage/api/v1/data/find" in url else None,
    )
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/svc/data-storage/api/v1/data/find")
    assert call["body"] == {"collectionName": "vendors", "query": {"x": 1}, "limit": 1000}  # capped
    assert emitted_payload(emitted) == response


# --- write pattern: request-body shaping, no real write ---

def test_create_rule_shapes_request_body(monkeypatch):
    created = {"id": 99, "name": "R", "enabled": True}
    fake, emitted = run_handler(
        monkeypatch, "rossum_create_rule",
        {"name": "R", "queue_ids": [7, 8], "trigger_condition": "1 == 1"},
        lambda url, method, body: created if url.endswith("/api/v1/rules") else None,
    )
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/api/v1/rules")
    assert call["body"] == {
        "name": "R",
        "enabled": True,  # defaulted
        "queues": [f"{BASE}/api/v1/queues/7", f"{BASE}/api/v1/queues/8"],  # ids -> URLs
        "trigger_condition": "1 == 1",
    }
    assert emitted_payload(emitted) == created


# --- compact merged view: the richest projection (meta + fields + tables + hooks) ---

def test_get_annotation_compact_merged_view(monkeypatch):
    meta = {
        "id": 55, "status": "to_review",
        "queue": f"{BASE}/api/v1/queues/7",
        "document": f"{BASE}/api/v1/documents/9",
        "modifier": None, "automation_blocker": None,
        "modified_at": "2026-06-10T00:00:00Z", "labels": [], "metadata": {},
    }
    content = {"results": [{
        "category": "section",
        "children": [
            {"category": "datapoint", "schema_id": "invoice_id",
             "content": {"value": "INV-1"}, "validation_sources": ["human"]},
            {"category": "multivalue", "schema_id": "line_items", "children": [
                {"category": "tuple", "children": [
                    {"category": "datapoint", "schema_id": "item_desc",
                     "content": {"value": "Widget"}, "validation_sources": ["score"]},
                ]},
            ]},
        ],
    }]}
    hook_logs = {"results": [{
        "hook_id": 12, "event": "annotation_content", "action": "started",
        "status": "success", "log_level": "INFO", "timestamp": "2026-06-10T00:00:01Z",
        "message": "ok",
    }]}

    def responder(url, method, body):
        if url.endswith("/content"):
            return content
        if "/hooks/logs" in url:
            return hook_logs
        if "/annotations/55" in url:
            return meta
        return None

    _, emitted = run_handler(monkeypatch, "rossum_get_annotation", {"annotation_id": 55}, responder)
    out = emitted_payload(emitted)
    assert out["annotation_id"] == 55 and out["status"] == "to_review"
    assert out["queue_id"] == 7 and out["document_id"] == 9   # url -> id
    assert out["fields"]["invoice_id"] == {"value": "INV-1", "src": "human"}
    assert out["tables"]["line_items"]["count"] == 1
    assert out["tables"]["line_items"]["rows"][0]["item_desc"]["value"] == "Widget"
    assert out["blocker"] is None                            # no automation_blocker
    assert len(out["recent_hooks"]) == 1 and out["recent_hooks"][0]["hook_id"] == 12
    assert out["_meta"]["view"] == "compact"


# --- error path: _http_request returns None (signaling it already emitted the error) ---

def test_handler_short_circuits_on_http_error(monkeypatch):
    """When _http_request returns None — the convention server-wide for "I already
    emitted the error tool_result, you bail out" — the handler must not try to
    add its own success response on top. The mock returns None without emitting,
    so a correctly-wired handler results in zero emitted messages here.

    Picks rossum_get_queue as a representative single-resource handler; the
    same contract applies to every other handler that calls _http_request.
    """
    fake, emitted = run_handler(
        monkeypatch, "rossum_get_queue", {"queue_id": 7},
        lambda url, method, body: None,   # simulate API failure / 404 / auth error
    )
    assert fake.calls, "handler should have at least tried the request"
    assert emitted == [], (
        f"handler should bail out silently when _http_request signals an error; "
        f"got unexpected emissions: {emitted}"
    )


# --- confirm annotation: POST /confirm, side-effecting write ---

def test_confirm_annotation_posts_and_reports(monkeypatch):
    fake, emitted = run_handler(
        monkeypatch, "rossum_confirm_annotation", {"annotation_id": 55},
        lambda url, method, body: 204 if url.endswith("/annotations/55/confirm") else None,
    )
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/api/v1/annotations/55/confirm")
    assert call["body"] is None            # no skip_workflows -> empty body
    assert call["parse_json"] is False     # 204 No Content -> status code, not JSON
    text = emitted[-1]["result"]["content"][0]["text"]
    assert "55" in text and "confirm" in text.lower()


def test_confirm_annotation_includes_skip_workflows(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_confirm_annotation",
        {"annotation_id": 55, "skip_workflows": True},
        lambda url, method, body: 204,
    )
    assert fake.calls[0]["body"] == {"skip_workflows": True}


def test_confirm_annotation_surfaces_http_error(monkeypatch):
    fake, emitted = run_handler(
        monkeypatch, "rossum_confirm_annotation", {"annotation_id": 55},
        lambda url, method, body: 409,
    )
    assert emitted[-1]["result"].get("isError") is True


# --- advanced annotation search: body shaping + POST-cursor pagination ---

def test_paginate_search_follows_next_reposting_body(monkeypatch):
    base = BASE
    page1 = {"pagination": {"total": 3, "next": f"{base}/api/v1/annotations/search?cursor=ABC"},
             "results": [{"id": 1, "queue": f"{base}/api/v1/queues/7", "status": "exported"}]}
    page2 = {"pagination": {"total": 3, "next": None},
             "results": [{"id": 2, "queue": f"{base}/api/v1/queues/7", "status": "exported"},
                         {"id": 3, "queue": f"{base}/api/v1/queues/7", "status": "exported"}]}
    def responder(url, method, body):
        return page1 if "cursor" not in url else page2
    fake, emitted = run_handler(
        monkeypatch, "rossum_search_annotations_advanced",
        {"queue": 7, "query_string": "acme", "max_results": 10},
        responder,
    )
    # Both calls are POST and carry the same body (cursor re-posts the query).
    assert all(c["method"] == "POST" for c in fake.calls)
    assert fake.calls[0]["body"] == {
        "query": {"$and": [{"queue": {"$in": [f"{base}/api/v1/queues/7"]}}]},
        "query_string": {"string": "acme"},
    }
    assert fake.calls[1]["body"] == fake.calls[0]["body"]   # body re-posted to next URL
    assert "page_size=" in fake.calls[0]["url"]
    out = emitted_payload(emitted)
    assert out["total"] == 3 and out["returned"] == 3
    assert [r["id"] for r in out["results"]] == [1, 2, 3]
    # url-ref compaction: queue URL -> bare id, only _ANNOTATION_FIELDS kept
    assert out["results"][0]["queue"] == 7


def test_paginate_search_respects_max_results(monkeypatch):
    base = BASE
    page1 = {"pagination": {"total": 99, "next": f"{base}/api/v1/annotations/search?cursor=X"},
             "results": [{"id": 1, "status": "exported"}, {"id": 2, "status": "exported"}]}
    fake, emitted = run_handler(
        monkeypatch, "rossum_search_annotations_advanced",
        {"query_string": "acme", "max_results": 1},
        lambda url, method, body: page1,
    )
    out = emitted_payload(emitted)
    assert out["returned"] == 1 and out["total"] == 99
    assert len(fake.calls) == 1   # stopped before following next


def test_upload_document_happy_path(monkeypatch, tmp_path):
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"%PDF-1.4 test")
    raw_calls = []

    def fake_raw(request_id, url, *, method="POST", raw_body=b"", content_type=None):
        raw_calls.append({"url": url, "body": raw_body, "ct": content_type})
        return {"url": f"{BASE}/api/v1/tasks/555"}

    monkeypatch.setattr(server, "_http_request_raw", fake_raw)
    monkeypatch.setattr(server.time, "sleep", lambda s: None)

    def responder(url, method, body):
        if "/tasks/555" in url:
            return {"status": "succeeded", "content": {"upload": f"{BASE}/api/v1/uploads/77"}}
        if "/uploads/77" in url:
            return {"annotations": [f"{BASE}/api/v1/annotations/900"]}
        if url.endswith("/annotations/900"):
            return {"id": 900, "status": "to_review"}
        return None

    fake, emitted = run_handler(
        monkeypatch, "rossum_upload_document",
        {"file_path": str(f), "queue_id": 8199}, responder,
    )
    out = emitted_payload(emitted)
    assert out["annotation_id"] == 900
    assert out["status"] == "to_review"
    assert out["queue_id"] == 8199
    assert raw_calls and "/api/v1/uploads?queue=8199" in raw_calls[0]["url"]
    assert raw_calls[0]["ct"].startswith("multipart/form-data; boundary=")
    assert b'filename="doc.pdf"' in raw_calls[0]["body"]
    assert b"application/pdf" in raw_calls[0]["body"]


def test_upload_document_missing_file(monkeypatch):
    fake, emitted = run_handler(
        monkeypatch, "rossum_upload_document",
        {"file_path": "/no/such/file.pdf", "queue_id": 1},
        lambda url, method, body: None,
    )
    res = emitted[-1]["result"]
    assert res.get("isError")
    assert "not found" in res["content"][0]["text"].lower()


def test_upload_document_too_large(monkeypatch, tmp_path):
    import os as _os
    f = tmp_path / "big.pdf"
    f.write_bytes(b"x")
    monkeypatch.setattr(_os.path, "getsize", lambda p: 41 * 1024 * 1024)
    fake, emitted = run_handler(
        monkeypatch, "rossum_upload_document",
        {"file_path": str(f), "queue_id": 1},
        lambda url, method, body: None,
    )
    res = emitted[-1]["result"]
    assert res.get("isError")
    assert "40" in res["content"][0]["text"]


def test_refire_reextract_patches_in_place_and_polls(monkeypatch):
    """reextract is the UI Re-extract call: PATCH status=importing with rir_poll_id
    cleared, then poll the SAME annotation past 'importing'. No new annotation id."""
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    patches = []
    state = {"status": "importing"}

    def responder(url, method, body):
        if url.endswith("/annotations/100") and method == "PATCH":
            patches.append(body)
            return {"id": 100, "status": "importing"}
        if url.endswith("/annotations/100"):
            s = state["status"]
            state["status"] = "to_review"  # next GET reports settled
            return {"id": 100, "status": s, "automation_blocker": None,
                    "document": f"{BASE}/api/v1/documents/7",
                    "queue": f"{BASE}/api/v1/queues/5"}
        if "/annotations/100/content" in url:
            return {"results": []}
        if "/hooks/logs" in url:
            return {"results": []}
        return {}

    fake, emitted = run_handler(
        monkeypatch, "rossum_refire_annotation",
        {"annotation_id": 100, "mode": "reextract"},
        responder,
    )
    payload = json.loads(emitted[-1]["result"]["content"][0]["text"])

    # the PATCH body is the contract — all three keys matter
    assert patches == [{"status": "importing", "rir_poll_id": None, "messages": []}]
    # in place: the response is about the SOURCE annotation, and no new id is minted
    assert payload["_refire"]["mode"] == "reextract"
    assert payload["_refire"]["source_annotation_id"] == 100
    assert "target_annotation_id" not in payload["_refire"]
    assert payload["annotation_id"] == 100
    # polled until it left 'importing'
    assert payload["_refire"]["final_status"] == "to_review"
    assert "timed_out" not in payload["_refire"]


def test_refire_reextract_flags_timeout(monkeypatch):
    """A document still importing when the budget runs out is reported, not silently
    returned as if it had settled."""
    monkeypatch.setattr(server.time, "sleep", lambda s: None)

    def responder(url, method, body):
        if url.endswith("/annotations/100") and method == "PATCH":
            return {"id": 100, "status": "importing"}
        if url.endswith("/annotations/100"):
            return {"id": 100, "status": "importing", "automation_blocker": None}
        if "/annotations/100/content" in url:
            return {"results": []}
        if "/hooks/logs" in url:
            return {"results": []}
        return {}

    fake, emitted = run_handler(
        monkeypatch, "rossum_refire_annotation",
        {"annotation_id": 100, "mode": "reextract", "poll_timeout": 0},
        responder,
    )
    payload = json.loads(emitted[-1]["result"]["content"][0]["text"])
    assert payload["_refire"]["timed_out"] is True
    assert payload["_refire"]["final_status"] == "importing"


def test_list_hook_logs_output_is_opt_in(monkeypatch):
    """stdout lives in `output`, which is untruncated — so it must be excluded by
    default and only appear when include_output is asked for."""
    row = {
        "hook_id": 1, "annotation_id": 2, "status": "completed", "message": "",
        "output": "PRINTED LINE\n", "timestamp": "2026-01-01T00:00:00Z",
    }
    responder = lambda url, method, body: {"results": [row], "pagination": {"total": 1}}

    _, emitted = run_handler(
        monkeypatch, "rossum_list_hook_logs", {"hook": 1}, responder)
    default = emitted[-1]["result"]["content"][0]["text"]
    assert "PRINTED LINE" not in default
    assert "output" not in json.loads(default)["results"][0]

    _, emitted = run_handler(
        monkeypatch, "rossum_list_hook_logs",
        {"hook": 1, "include_output": True}, responder)
    opted_in = json.loads(emitted[-1]["result"]["content"][0]["text"])
    assert opted_in["results"][0]["output"] == "PRINTED LINE\n"


def _job_log_row(uuid, hook_type="job"):
    return {"hook_id": 7, "hook_type": hook_type, "uuid": uuid, "status": "failed",
            "message": "", "timestamp": "2026-01-01T00:00:00Z"}


def _run_log_lines(n):
    return [{"timestamp": f"t{i}", "log_level": "INFO", "details": f"line {i}", "extra": "x"}
            for i in range(n)]


def _fake_run_log_status(pages_by_uuid, calls, *, omit=(), fail_pages=()):
    """Stand-in for _http_request_status serving /hooks/runs/<uuid>/logs pages.
    `omit` drops pagination keys; `fail_pages` answers those page numbers with 503."""
    def status(url, *, method="GET", body=None, timeout=None):
        calls.append(url)
        uuid = url.split("/hooks/runs/")[1].split("/")[0]
        if uuid not in pages_by_uuid:
            return 404, {"detail": "Not found."}
        lines = pages_by_uuid[uuid]
        size = int(url.split("page_size=")[1].split("&")[0])
        page = int(url.split("page=")[-1]) if "&page=" in url else 1
        total_pages = max(1, -(-len(lines) // size))
        if page in fail_pages:
            return 503, {"detail": "unavailable"}
        pagination = {"total": len(lines), "total_pages": total_pages}
        for key in omit:
            pagination.pop(key)
        return 200, {"pagination": pagination,
                     "results": lines[(page - 1) * size: page * size]}
    return status


def test_list_hook_logs_keeps_run_identity_without_fetching_run_logs(monkeypatch):
    """hook_type and uuid are the only way to reach a job run's log, so they stay in
    every row — but run logs are fetched only on request."""
    calls = []
    monkeypatch.setattr(server, "_http_request_status", _fake_run_log_status({}, calls))
    responder = lambda url, method, body: {"results": [_job_log_row("u1")], "pagination": {}}

    _, emitted = run_handler(monkeypatch, "rossum_list_hook_logs", {"hook": 7}, responder)
    row = emitted_payload(emitted)["results"][0]
    assert row["hook_type"] == "job" and row["uuid"] == "u1"
    assert "run_log" not in row
    assert calls == []


def test_list_hook_logs_attaches_run_log_to_job_rows_only(monkeypatch):
    calls = []
    monkeypatch.setattr(server, "_http_request_status",
                        _fake_run_log_status({"u1": _run_log_lines(3)}, calls))
    rows = [_job_log_row("u1"), _job_log_row("w1", hook_type="webhook")]
    responder = lambda url, method, body: {"results": rows, "pagination": {}}

    _, emitted = run_handler(monkeypatch, "rossum_list_hook_logs",
                             {"hook": 7, "include_run_log": True}, responder)
    job, webhook = emitted_payload(emitted)["results"]
    assert job["run_log"] == [{"timestamp": f"t{i}", "log_level": "INFO", "details": f"line {i}"}
                              for i in range(3)]
    assert "run_log" not in webhook
    assert calls == [f"{BASE}/api/v1/hooks/runs/u1/logs?page_size=100"]


def test_list_hook_logs_long_run_log_keeps_head_and_tail(monkeypatch):
    """A long import logs one line per page; the failure reason is last, so a long
    log is returned as its first and last lines with the gap counted."""
    calls = []
    monkeypatch.setattr(server, "_http_request_status",
                        _fake_run_log_status({"u1": _run_log_lines(250)}, calls))
    responder = lambda url, method, body: {"results": [_job_log_row("u1")], "pagination": {}}

    _, emitted = run_handler(monkeypatch, "rossum_list_hook_logs",
                             {"hook": 7, "include_run_log": True}, responder)
    row = emitted_payload(emitted)["results"][0]
    details = [e["details"] for e in row["run_log"]]
    assert details[:10] == [f"line {i}" for i in range(10)]
    assert details[-40:] == [f"line {i}" for i in range(210, 250)]
    assert row["run_log_total"] == 250 and row["run_log_omitted"] == 200
    assert calls[-1].endswith("page_size=100&page=3")


def _one_job_row_call(monkeypatch, status_fake, uuid="u1"):
    monkeypatch.setattr(server, "_http_request_status", status_fake)
    responder = lambda url, method, body: {"results": [_job_log_row(uuid)], "pagination": {}}
    _, emitted = run_handler(monkeypatch, "rossum_list_hook_logs",
                             {"hook": 7, "include_run_log": True}, responder)
    return emitted_payload(emitted)["results"][0]


def test_list_hook_logs_short_last_page_still_returns_full_tail(monkeypatch):
    """101 lines = a full first page + 1 line: the tail must reach back into the
    previous page, or the lines just before the failure are lost."""
    calls = []
    row = _one_job_row_call(monkeypatch, _fake_run_log_status({"u1": _run_log_lines(101)}, calls))
    details = [e["details"] for e in row["run_log"]]
    assert details[:10] == [f"line {i}" for i in range(10)]
    assert details[-40:] == [f"line {i}" for i in range(61, 101)]
    assert row["run_log_omitted"] == 101 - 50


def test_list_hook_logs_failed_tail_fetch_is_reported(monkeypatch):
    calls = []
    row = _one_job_row_call(monkeypatch, _fake_run_log_status(
        {"u1": _run_log_lines(250)}, calls, fail_pages=(3,)))
    assert "tail" in row["run_log_error"] and "HTTP 503" in row["run_log_error"]
    assert [e["details"] for e in row["run_log"]][:10] == [f"line {i}" for i in range(10)]


def test_list_hook_logs_survives_null_total_and_missing_total_pages(monkeypatch):
    calls = []
    row = _one_job_row_call(monkeypatch, _fake_run_log_status(
        {"u1": _run_log_lines(250)}, calls, omit=("total_pages",)))
    assert row["run_log_total"] == 250                     # pages derived from total
    assert [e["details"] for e in row["run_log"]][-1] == "line 249"

    def null_total(url, *, method="GET", body=None, timeout=None):
        return 200, {"pagination": {"total": None}, "results": _run_log_lines(3)}
    row = _one_job_row_call(monkeypatch, null_total)
    assert len(row["run_log"]) == 3 and "run_log_error" not in row


def test_list_hook_logs_fetches_each_run_once(monkeypatch):
    calls = []
    monkeypatch.setattr(server, "_http_request_status",
                        _fake_run_log_status({"u1": _run_log_lines(2)}, calls))
    responder = lambda url, method, body: {"results": [_job_log_row("u1"), _job_log_row("u1")],
                                           "pagination": {}}
    _, emitted = run_handler(monkeypatch, "rossum_list_hook_logs",
                             {"hook": 7, "include_run_log": True}, responder)
    rows = emitted_payload(emitted)["results"]
    assert len(calls) == 1
    assert rows[0]["run_log"] == rows[1]["run_log"]


def test_list_hook_logs_run_log_error_does_not_fail_the_listing(monkeypatch):
    calls = []
    monkeypatch.setattr(server, "_http_request_status", _fake_run_log_status({}, calls))
    responder = lambda url, method, body: {"results": [_job_log_row("gone")], "pagination": {}}

    _, emitted = run_handler(monkeypatch, "rossum_list_hook_logs",
                             {"hook": 7, "include_run_log": True}, responder)
    row = emitted_payload(emitted)["results"][0]
    assert "run_log" not in row
    assert row["run_log_error"].startswith("HTTP 404")


def test_list_hook_logs_caps_run_log_fetches(monkeypatch):
    calls = []
    uuids = [f"u{i}" for i in range(12)]
    monkeypatch.setattr(server, "_http_request_status",
                        _fake_run_log_status({u: _run_log_lines(1) for u in uuids}, calls))
    responder = lambda url, method, body: {"results": [_job_log_row(u) for u in uuids],
                                           "pagination": {}}

    _, emitted = run_handler(monkeypatch, "rossum_list_hook_logs",
                             {"hook": 7, "include_run_log": True, "max_results": 50}, responder)
    payload = emitted_payload(emitted)
    assert sum("run_log" in r for r in payload["results"]) == 10
    assert len(calls) == 10
    assert "10" in payload["run_log_note"]


def test_refire_reupload_uses_modern_uploads_endpoint(monkeypatch):
    monkeypatch.setattr(server, "_http_get_bytes", lambda rid, url: b"PDFBYTES")
    raw = {}

    def fake_raw(request_id, url, *, method="POST", raw_body=b"", content_type=None):
        raw["url"] = url
        return {"url": f"{BASE}/api/v1/tasks/42"}

    monkeypatch.setattr(server, "_http_request_raw", fake_raw)
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    state = {"new_status": "importing"}

    def responder(url, method, body):
        if "/tasks/42" in url:
            return {"status": "succeeded", "content": {"upload": f"{BASE}/api/v1/uploads/9"}}
        if url.endswith("/annotations/100"):
            return {"document": f"{BASE}/api/v1/documents/7",
                    "queue": f"{BASE}/api/v1/queues/5"}
        if "/documents/7" in url and "/content" not in url:
            return {"content": f"{BASE}/api/v1/documents/7/content",
                    "original_file_name": "src.pdf"}
        if url.endswith("/uploads/9"):
            return {"annotations": [f"{BASE}/api/v1/annotations/200"]}
        if url.endswith("/annotations/200"):
            s = state["new_status"]
            state["new_status"] = "to_review"  # next GET reports settled
            return {"id": 200, "status": s,
                    "document": f"{BASE}/api/v1/documents/7",
                    "queue": f"{BASE}/api/v1/queues/5",
                    "automation_blocker": None}
        if "/annotations/200/content" in url:
            return {"results": []}
        if "/hooks/logs" in url:
            return {"results": []}
        return None

    fake, emitted = run_handler(
        monkeypatch, "rossum_refire_annotation",
        {"annotation_id": 100, "mode": "reupload"}, responder,
    )
    out = emitted_payload(emitted)
    # routed through the modern endpoint, NOT /queues/5/upload
    assert "/api/v1/uploads?queue=5" in raw["url"]
    assert "/queues/5/upload" not in raw["url"]
    assert out["_refire"]["target_annotation_id"] == 200


def test_get_task_returns_task_object(monkeypatch):
    fake, emitted = run_handler(
        monkeypatch, "rossum_get_task", {"task_id": 5},
        lambda url, method, body: {"id": 5, "status": "succeeded",
                                   "result_url": f"{BASE}/api/v1/uploads/9"})
    out = emitted_payload(emitted)
    assert out["id"] == 5 and out["status"] == "succeeded"
    # must use the documented ?no_redirect=true so the task's own status is returned
    assert fake.calls[0]["url"].endswith("/tasks/5?no_redirect=true")


def test_delete_annotation_soft_delete_batch(monkeypatch):
    calls = []
    monkeypatch.setattr(server, "_http_request_silent",
                        lambda url, method="GET": calls.append((url, method)) or 204)
    fake, emitted = run_handler(monkeypatch, "rossum_delete_annotation",
                                {"annotation_ids": [11, 22]},
                                lambda url, method, body: None)
    out = emitted_payload(emitted)
    assert out["soft_deleted"] == [11, 22]
    assert out["errors"] == []
    assert all(m == "POST" and u.endswith("/delete") for u, m in calls)
    assert "purged" not in out  # purge not requested


def test_delete_annotation_purge_polls_until_purged(monkeypatch):
    monkeypatch.setattr(server, "_http_request_silent", lambda url, method="GET": 204)
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    state = {11: ["deleted", "purged"]}

    def responder(url, method, body):
        if url.endswith("/annotations/purge_deleted"):
            return {}  # 202-ish
        if url.endswith("/annotations/11"):
            return {"id": 11, "status": state[11].pop(0) if len(state[11]) > 1 else state[11][0]}
        return None

    fake, emitted = run_handler(monkeypatch, "rossum_delete_annotation",
                                {"annotation_ids": [11], "purge": True}, responder)
    out = emitted_payload(emitted)
    assert out["purged"] == [11]
    assert out["not_purged_in_time"] == []


def test_delete_annotation_purge_mid_poll_404_treated_as_purged(monkeypatch):
    # _http_request_silent: 204 for the soft-delete POST (/delete), 404 for the poll GET
    def silent(url, method="GET"):
        if url.endswith("/delete"):
            return 204  # soft-delete POST succeeds
        return 404      # poll GET: annotation already gone

    monkeypatch.setattr(server, "_http_request_silent", silent)
    monkeypatch.setattr(server.time, "sleep", lambda s: None)

    def responder(url, method, body):
        if url.endswith("/annotations/purge_deleted"):
            return {}  # 202-ish trigger
        return None  # poll GET should never reach _http_request

    fake, emitted = run_handler(monkeypatch, "rossum_delete_annotation",
                                {"annotation_ids": [11], "purge": True}, responder)
    out = emitted_payload(emitted)
    assert out["purged"] == [11], "mid-poll 404 must be counted as purged, not an error"
    assert out["not_purged_in_time"] == []
    # Confirm no error was surfaced
    assert not emitted[-1]["result"].get("isError")


def test_delete_annotation_records_per_id_errors(monkeypatch):
    monkeypatch.setattr(server, "_http_request_silent",
                        lambda url, method="GET": 404 if "/99/" in url else 204)
    fake, emitted = run_handler(monkeypatch, "rossum_delete_annotation",
                                {"annotation_ids": [11, 99]},
                                lambda url, method, body: None)
    out = emitted_payload(emitted)
    assert out["soft_deleted"] == [11]
    assert out["errors"] and out["errors"][0]["id"] == 99


# --- hook write tools (create-from-template / duplicate / invoke) ---

def test_create_hook_from_template_builds_body(monkeypatch):
    created = {"id": 50, "name": "From Tmpl", "type": "function"}
    fake, emitted = run_handler(
        monkeypatch, "rossum_create_hook_from_template",
        {"hook_template": 998877, "name": "From Tmpl", "queue_ids": [7], "token_owner": 3},
        lambda url, method, body: created
        if method == "POST" and url.endswith("/api/v1/hooks/create") else None,
    )
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/api/v1/hooks/create")
    assert call["body"]["hook_template"] == f"{BASE}/api/v1/hook_templates/998877"
    assert call["body"]["name"] == "From Tmpl"
    assert call["body"]["queues"] == [f"{BASE}/api/v1/queues/7"]
    assert call["body"]["token_owner"] == f"{BASE}/api/v1/users/3"
    assert emitted_payload(emitted) == created
    # optional pass-through fields not supplied must be absent
    for absent in ("events", "active", "settings", "config"):
        assert absent not in call["body"]


def test_duplicate_hook_builds_body(monkeypatch):
    dup = {"id": 99, "name": "Clone", "active": False}
    # Exercise all three real copy_* flags reaching the body (the spec accepts
    # name + copy_secrets + copy_dependencies + copy_queues).
    fake, emitted = run_handler(
        monkeypatch, "rossum_duplicate_hook",
        {"hook_id": 42, "name": "Clone", "copy_secrets": True,
         "copy_dependencies": True, "copy_queues": True},
        lambda url, method, body: dup
        if method == "POST" and url.endswith("/api/v1/hooks/42/duplicate") else None,
    )
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/api/v1/hooks/42/duplicate")
    assert call["body"] == {
        "name": "Clone", "copy_secrets": True,
        "copy_dependencies": True, "copy_queues": True,
    }
    assert emitted_payload(emitted) == dup


def test_duplicate_hook_omits_unset_flags(monkeypatch):
    # With only name supplied, the optional copy_* flags must be absent (not
    # defaulted in our handler) so the API applies its own defaults.
    fake, _ = run_handler(
        monkeypatch, "rossum_duplicate_hook", {"hook_id": 42, "name": "Clone"},
        lambda url, method, body: {"id": 99, "name": "Clone", "active": False},
    )
    assert fake.calls[0]["body"] == {"name": "Clone"}


def test_invoke_hook_posts_payload(monkeypatch):
    resp = {"results": [{"id": "req-1", "operations": []}]}
    fake, emitted = run_handler(
        monkeypatch, "rossum_invoke_hook",
        {"hook_id": 42, "payload": {"SAP_ID": "1234"}},
        lambda url, method, body: resp
        if method == "POST" and url.endswith("/api/v1/hooks/42/invoke") else None,
    )
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/api/v1/hooks/42/invoke")
    assert call["body"] == {"SAP_ID": "1234"}
    assert emitted_payload(emitted) == resp


def test_invoke_hook_defaults_empty_payload(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_invoke_hook", {"hook_id": 42},
        lambda url, method, body: {"ok": True},
    )
    assert fake.calls[0]["body"] == {}


# --- generate_payload: shape inspection without executing the hook ---

# A payload shaped like the real thing: credentials at the top level, and the
# annotation carrying `queue` as a URL (a required serializer field, so it is
# always present — the fact that makes a `queue == <int>` gate silently dead).
_GENERATED_PAYLOAD = {
    "event": "annotation_content",
    "action": "user_update",
    "rossum_authorization_token": "super-secret-token",
    "settings": {"queue_ids": [8199]},
    "secrets": {"api_key": "hunter2"},
    "annotation": {
        "id": 12345,
        "queue": "https://elis.rossum.ai/api/v1/queues/8199",
        "status": "to_review",
        "content": [{"schema_id": "invoice_id"}],
    },
    "hook": {"nested": {"token": "another-secret"}},
}


def test_generate_hook_payload_builds_body_and_redacts_credentials(monkeypatch):
    fake, emitted = run_handler(
        monkeypatch, "rossum_generate_hook_payload",
        {"hook_id": 42, "event": "annotation_content", "action": "user_update",
         "annotation_id": 12345},
        lambda url, method, body: copy.deepcopy(_GENERATED_PAYLOAD)
        if method == "POST" and url.endswith("/api/v1/hooks/42/generate_payload") else None,
    )
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["body"] == {
        "event": "annotation_content",
        "action": "user_update",
        "annotation": f"{BASE}/api/v1/annotations/12345",
        "status": "to_review",
        "previous_status": "importing",
    }
    out = emitted_payload(emitted)
    # Credentials redacted at every depth...
    assert out["rossum_authorization_token"] == "<redacted>"
    assert out["secrets"] == "<redacted>"
    assert out["hook"]["nested"]["token"] == "<redacted>"
    # ...while the payload shape a caller is debugging survives intact.
    assert out["annotation"]["queue"] == "https://elis.rossum.ai/api/v1/queues/8199"
    assert out["settings"] == {"queue_ids": [8199]}
    # The hook itself is never executed.
    assert not any(c["url"].endswith("/test") for c in fake.calls)


def test_generate_hook_payload_omits_annotation_for_non_annotation_events(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_generate_hook_payload",
        {"hook_id": 42, "event": "email", "action": "received"},
        lambda url, method, body: {"event": "email"},
    )
    assert fake.calls[0]["body"] == {"event": "email", "action": "received"}


def test_test_hook_returns_generated_payload_alongside_result(monkeypatch):
    """The generated payload is what answers 'what did the hook actually receive?'.
    Discarding it is what pushes callers into hand-building payloads to guess."""
    hook_result = {"log": "gate matched", "response": {"operations": []}, "stacktrace": None}

    def responder(url, method, body):
        if url.endswith("/generate_payload"):
            return copy.deepcopy(_GENERATED_PAYLOAD)
        if url.endswith("/hooks/42/test"):
            return hook_result
        return None

    _, emitted = run_handler(
        monkeypatch, "rossum_test_hook",
        {"hook_id": 42, "event": "annotation_content", "action": "user_update",
         "annotation_id": 12345},
        responder,
    )
    out = emitted_payload(emitted)
    assert out["hook_result"] == hook_result
    assert out["generated_payload"]["annotation"]["queue"].endswith("/queues/8199")
    assert out["generated_payload"]["rossum_authorization_token"] == "<redacted>"


def test_test_hook_sends_unredacted_payload_to_the_platform(monkeypatch):
    """Redaction is for what we show the caller — the hook must still execute
    against the real token, or the dry-run stops being representative."""
    def responder(url, method, body):
        if url.endswith("/generate_payload"):
            return copy.deepcopy(_GENERATED_PAYLOAD)
        return {"log": ""}

    fake, _ = run_handler(
        monkeypatch, "rossum_test_hook",
        {"hook_id": 42, "event": "annotation_content", "action": "user_update",
         "annotation_id": 12345},
        responder,
    )
    test_call = next(c for c in fake.calls if c["url"].endswith("/hooks/42/test"))
    assert test_call["body"]["payload"]["rossum_authorization_token"] == "super-secret-token"


def test_test_hook_include_payload_false_returns_bare_result(monkeypatch):
    hook_result = {"log": "", "response": {}}

    def responder(url, method, body):
        if url.endswith("/generate_payload"):
            return copy.deepcopy(_GENERATED_PAYLOAD)
        return hook_result

    _, emitted = run_handler(
        monkeypatch, "rossum_test_hook",
        {"hook_id": 42, "event": "annotation_content", "action": "user_update",
         "annotation_id": 12345, "include_payload": False},
        responder,
    )
    assert emitted_payload(emitted) == hook_result


def test_create_hook_from_template_always_sends_queues(monkeypatch):
    """Regression: POST /api/v1/hooks/create requires 'queues' field even when
    queue_ids is omitted. Empty list [] means unattached — still accepted by the
    API. Previously the key was absent, causing HTTP 400 from the real API."""
    created = {"id": 51, "name": "X", "type": "function"}
    fake, emitted = run_handler(
        monkeypatch, "rossum_create_hook_from_template",
        {"hook_template": 998877, "name": "X"},   # NO queue_ids supplied
        lambda url, method, body: created
        if method == "POST" and url.endswith("/api/v1/hooks/create") else None,
    )
    call = fake.calls[0]
    assert "queues" in call["body"], (
        "queues key must always be present in the request body — "
        "the API returns HTTP 400 if it is missing"
    )
    assert call["body"]["queues"] == [], (
        f"expected empty list for unattached hook, got {call['body']['queues']!r}"
    )


def test_create_hook_from_template_passes_through_optional_fields(monkeypatch):
    # When events/active/settings/config ARE supplied, they must reach the body
    # unmodified (objects/booleans untouched, lists not URL-ified like queues).
    events = ["annotation_content.initialize", "annotation_content.export"]
    settings = {"threshold": 0.9, "nested": {"a": [1, 2]}}
    config = {"runtime": "python3.12", "timeout_s": 20}
    fake, _ = run_handler(
        monkeypatch, "rossum_create_hook_from_template",
        {"hook_template": 998877, "name": "X", "events": events,
         "active": False, "settings": settings, "config": config},
        lambda url, method, body: {"id": 52, "name": "X"}
        if method == "POST" and url.endswith("/api/v1/hooks/create") else None,
    )
    body = fake.calls[0]["body"]
    assert body["events"] == events
    assert body["active"] is False
    assert body["settings"] == settings
    assert body["config"] == config


def test_create_hook_passes_through_description_settings_secrets_schema(monkeypatch):
    # The optional description/settings/secrets_schema fields must reach
    # POST /api/v1/hooks verbatim. Handlers pass objects through by reference,
    # so compare against deepcopy snapshots — equality against the same object
    # could not detect in-place mutation.
    secrets_schema = {
        "type": "object",
        "properties": {"api_key": {"type": "string", "minLength": 1,
                                   "description": "Vendor portal API key"}},
        "additionalProperties": False,
    }
    settings = {"endpoint": "https://x.example", "retry": 3}
    expected_schema = copy.deepcopy(secrets_schema)
    expected_settings = copy.deepcopy(settings)
    fake, _ = run_handler(
        monkeypatch, "rossum_create_hook",
        {"name": "H", "type": "webhook", "events": ["invocation.manual"],
         "config": {"url": "https://example.com/wh"},
         "description": "Test hook", "settings": settings,
         "secrets_schema": secrets_schema},
        lambda url, method, body: {"id": 60, "name": "H"}
        if method == "POST" and url.endswith("/api/v1/hooks") else None,
    )
    assert fake.calls, "handler should have issued the POST"
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/api/v1/hooks")
    assert call["body"]["description"] == "Test hook"
    assert call["body"]["settings"] == expected_settings
    assert call["body"]["secrets_schema"] == expected_schema


def test_create_hook_omits_unset_optional_fields(monkeypatch):
    # Unsupplied optional fields stay absent so the API applies its defaults.
    fake, _ = run_handler(
        monkeypatch, "rossum_create_hook",
        {"name": "H", "type": "webhook", "events": ["invocation.manual"],
         "config": {"url": "https://example.com/wh"}},
        lambda url, method, body: {"id": 61, "name": "H"},
    )
    assert fake.calls, "handler should have issued the POST"
    body = fake.calls[0]["body"]
    for absent in ("description", "settings", "secrets_schema"):
        assert absent not in body


def test_patch_hook_passes_through_description_and_secrets_schema(monkeypatch):
    secrets_schema = {
        "type": "object",
        "properties": {"token": {"type": "string", "minLength": 1}},
        "additionalProperties": False,
    }
    expected_schema = copy.deepcopy(secrets_schema)
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_hook",
        {"hook_id": 7, "description": "Updated", "secrets_schema": secrets_schema},
        lambda url, method, body: {"id": 7}
        if method == "PATCH" and url.endswith("/api/v1/hooks/7") else None,
    )
    assert fake.calls, "handler should have issued the PATCH"
    call = fake.calls[0]
    assert call["method"] == "PATCH"
    assert call["url"].endswith("/api/v1/hooks/7")
    assert call["body"]["description"] == "Updated"
    assert call["body"]["secrets_schema"] == expected_schema


def test_no_tool_accepts_secret_values():
    # Credential values must not flow through model context: NO tool in the
    # registry may accept a 'secrets' parameter (sweeping all tools catches a
    # future hook tool growing one). secrets_schema declares key NAMES only;
    # a human fills the values in the UI Secrets editor.
    for name, tool in server.TOOLS.items():
        props = tool["inputSchema"].get("properties", {})
        assert "secrets" not in props, f"{name} must not accept secret values"
    for tool in ("rossum_create_hook", "rossum_patch_hook"):
        assert "secrets_schema" in server.TOOLS[tool]["inputSchema"]["properties"]


def test_hook_write_tools_reject_secret_values_loudly(monkeypatch):
    # The dispatch layer does not validate inputSchema, so a 'secrets' argument
    # would be silently dropped and reported as success — the model would
    # believe credentials were stored. Both handlers must refuse it instead.
    create_args = {"name": "H", "type": "webhook", "events": ["invocation.manual"],
                   "config": {"url": "https://example.com/wh"},
                   "secrets": {"api_key": "hunter2"}}
    patch_args = {"hook_id": 7, "secrets": {"api_key": "hunter2"}}
    for handler, args in (("rossum_create_hook", create_args),
                          ("rossum_patch_hook", patch_args)):
        fake, emitted = run_handler(
            monkeypatch, handler, args,
            lambda url, method, body: {"id": 60},
        )
        assert not fake.calls, f"{handler} must not reach the API with secrets"
        res = emitted[-1]["result"]
        assert res.get("isError"), f"{handler} must surface an error"
        assert "secret" in res["content"][0]["text"].lower()


# --- email template tools: body shaping, render-as-read, delete, annotations ---

def test_create_email_template_shapes_request_body(monkeypatch):
    created = {"id": 9, "name": "Rejection"}
    fake, _ = run_handler(
        monkeypatch, "rossum_create_email_template",
        {"name": "Rejection", "queue_id": 7, "type": "rejection",
         "subject": "Re: your invoice", "message": "<p>Rejected</p>",
         "to": [{"email": "a@b.com", "name": "A"}], "automate": False},
        lambda url, method, body: created if url.endswith("/api/v1/email_templates") else None,
    )
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/api/v1/email_templates")
    assert call["body"] == {
        "name": "Rejection",
        "queue": f"{BASE}/api/v1/queues/7",
        "type": "rejection",
        "subject": "Re: your invoice",
        "message": "<p>Rejected</p>",
        "to": [{"email": "a@b.com", "name": "A"}],
        "automate": False,
    }


def test_create_email_template_omits_unset_optionals(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_create_email_template",
        {"name": "Minimal", "queue_id": 7},
        lambda url, method, body: {"id": 1} if url.endswith("/api/v1/email_templates") else None,
    )
    body = fake.calls[0]["body"]
    assert body == {"name": "Minimal", "queue": f"{BASE}/api/v1/queues/7"}
    for absent in ("type", "subject", "message", "to", "cc", "bcc", "automate", "triggers"):
        assert absent not in body


def test_create_email_template_maps_trigger_ids_to_urls(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_create_email_template",
        {"name": "T", "queue_id": 7, "triggers": [5, 6]},
        lambda url, method, body: {"id": 1},
    )
    assert fake.calls[0]["body"]["triggers"] == [
        f"{BASE}/api/v1/triggers/5", f"{BASE}/api/v1/triggers/6",
    ]


def test_patch_email_template_shapes_request_body(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_email_template",
        {"email_template_id": 9, "subject": "New subject", "automate": True},
        lambda url, method, body: {"id": 9} if url.endswith("/api/v1/email_templates/9") else None,
    )
    call = fake.calls[0]
    assert call["method"] == "PATCH"
    assert call["url"].endswith("/api/v1/email_templates/9")
    assert call["body"] == {"subject": "New subject", "automate": True}


def test_patch_email_template_remaps_queue_id(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_email_template",
        {"email_template_id": 9, "queue_id": 12},
        lambda url, method, body: {"id": 9},
    )
    assert fake.calls[0]["body"] == {"queue": f"{BASE}/api/v1/queues/12"}


def test_patch_email_template_maps_trigger_ids_to_urls(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_email_template",
        {"email_template_id": 9, "triggers": [5, 6]},
        lambda url, method, body: {"id": 9},
    )
    assert fake.calls[0]["body"] == {
        "triggers": [f"{BASE}/api/v1/triggers/5", f"{BASE}/api/v1/triggers/6"],
    }


def test_delete_email_template_calls_delete(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_delete_email_template",
        {"email_template_id": 9},
        lambda url, method, body: 204 if url.endswith("/api/v1/email_templates/9") else None,
    )
    call = fake.calls[0]
    assert call["method"] == "DELETE"
    assert call["url"].endswith("/api/v1/email_templates/9")


def test_render_email_template_is_post_with_resolved_urls(monkeypatch):
    rendered = {"subject": "Hi", "message": "<p>body</p>", "to": [{"email": "x@y.com"}]}
    fake, _ = run_handler(
        monkeypatch, "rossum_render_email_template",
        {"email_template_id": 9,
         "annotation_list": [55],
         "document_list": [3],
         "parent_email": f"{BASE}/api/v1/emails/3",
         "template_values": {"foo": "bar"}},
        lambda url, method, body: rendered if url.endswith("/api/v1/email_templates/9/render") else None,
    )
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/api/v1/email_templates/9/render")
    assert call["body"] == {
        "template_values": {"foo": "bar"},
        "parent_email": f"{BASE}/api/v1/emails/3",
        "annotation_list": [f"{BASE}/api/v1/annotations/55"],
        "document_list": [f"{BASE}/api/v1/documents/3"],
    }


def test_render_email_template_empty_body_when_no_args(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_render_email_template",
        {"email_template_id": 9},
        lambda url, method, body: {"subject": "", "message": ""},
    )
    assert fake.calls[0]["body"] == {}


def test_render_email_template_is_read_only_annotation():
    assert server.TOOLS["rossum_render_email_template"]["annotations"]["readOnlyHint"] is True


def test_email_template_write_destructive_annotations():
    assert server.TOOLS["rossum_create_email_template"]["annotations"]["readOnlyHint"] is False
    assert server.TOOLS["rossum_create_email_template"]["annotations"]["destructiveHint"] is False
    assert server.TOOLS["rossum_patch_email_template"]["annotations"]["readOnlyHint"] is False
    assert server.TOOLS["rossum_delete_email_template"]["annotations"]["destructiveHint"] is True


# --- queue lifecycle tools (from_template / duplicate / patch / delete-cascade) ---

def test_create_queue_from_template_builds_body(monkeypatch):
    fake, emitted = run_handler(
        monkeypatch, "rossum_create_queue_from_template",
        {"name": "Test Q", "template_name": "EU Demo Template",
         "workspace_id": 3, "engine_id": 8, "legacy": True},
        lambda url, method, body: {"id": 7},
    )
    call = fake.calls[0]
    assert call["url"].endswith("/api/v1/queues/from_template?legacy=true")
    assert call["method"] == "POST"
    assert call["body"] == {
        "name": "Test Q",
        "template_name": "EU Demo Template",
        "workspace": f"{BASE}/api/v1/workspaces/3",
        "include_documents": False,  # required by the live API, defaulted off
        "engine": f"{BASE}/api/v1/engines/8",
    }


def test_create_queue_from_template_minimal(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_create_queue_from_template",
        {"name": "Q", "template_name": "EU Demo Template", "workspace_id": 3},
        lambda url, method, body: {"id": 7},
    )
    call = fake.calls[0]
    assert call["url"].endswith("/api/v1/queues/from_template")  # no ?legacy
    assert "engine" not in call["body"]
    assert call["body"]["include_documents"] is False


def test_duplicate_queue_builds_body(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_duplicate_queue",
        {"queue_id": 7, "name": "Copy", "copy_permissions": False},
        lambda url, method, body: {"id": 8},
    )
    call = fake.calls[0]
    assert call["url"].endswith("/api/v1/queues/7/duplicate")
    assert call["method"] == "POST"
    # only the explicitly-passed flag is sent; the rest keep API defaults (true)
    assert call["body"] == {"name": "Copy", "copy_permissions": False}


def test_patch_queue_maps_ids_to_urls(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_queue",
        {"queue_id": 7, "name": "Renamed", "automation_level": "confident",
         "schema_id": 4, "hook_ids": [1, 2], "engine_id": None},
        lambda url, method, body: {"id": 7},
    )
    call = fake.calls[0]
    assert call["url"].endswith("/api/v1/queues/7")
    assert call["method"] == "PATCH"
    assert call["body"] == {
        "name": "Renamed",
        "automation_level": "confident",
        "schema": f"{BASE}/api/v1/schemas/4",
        "hooks": [f"{BASE}/api/v1/hooks/1", f"{BASE}/api/v1/hooks/2"],
        "engine": None,  # explicit null detaches back to the generic engine
    }


_QUEUE_TO_DELETE = {
    "id": 7,
    "schema": f"{BASE}/api/v1/schemas/4",
    "inbox": f"{BASE}/api/v1/inboxes/5",
    "engine": f"{BASE}/api/v1/engines/6",
}


def _delete_queue_responder(url, method, body):
    if method == "GET" and url.endswith("/api/v1/queues/7"):
        return _QUEUE_TO_DELETE
    if method == "DELETE" and "delete_after=0" in url:
        return 202  # parse_json=False path returns the status code
    return None


def test_delete_queue_cascades_owned_deps(monkeypatch):
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    silent_calls = []

    def silent(url, method="GET"):
        silent_calls.append((url, method))
        if method == "GET":
            return 404  # poll: queue already gone
        return 204      # schema/engine DELETE

    def status(url, method="GET", body=None):
        # sharedness re-reads go through the LIST endpoints (?id=), not retrieves
        if "/api/v1/schemas?id=4" in url:
            return 200, {"pagination": {"total": 1},
                         "results": [{"id": 4, "queues": []}]}   # orphaned -> delete
        if "/api/v1/inboxes?id=5" in url:
            return 200, {"pagination": {"total": 0},
                         "results": []}                          # auto-removed with the queue
        if "queues?engine=6" in url:
            return 200, {"pagination": {"total": 0}, "results": []}
        return None, "unexpected"

    monkeypatch.setattr(server, "_http_request_silent", silent)
    monkeypatch.setattr(server, "_http_request_status", status)
    fake, emitted = run_handler(monkeypatch, "rossum_delete_queue",
                                {"queue_id": 7}, _delete_queue_responder)
    assert "delete_after=0" in fake.calls[1]["url"]
    out = emitted_payload(emitted)
    assert out["queue_deleted"] is True
    assert out["schema"] == {"id": 4, "result": "deleted"}
    assert out["inbox"] == {"id": 5, "result": "already_gone"}
    assert out["engine"] == {"id": 6, "result": "deleted"}
    deletes = [u for u, m in silent_calls if m == "DELETE"]
    assert any("/api/v1/schemas/4" in u for u in deletes)
    assert any("/api/v1/engines/6" in u for u in deletes)


def test_delete_queue_skips_shared_deps(monkeypatch):
    monkeypatch.setattr(server.time, "sleep", lambda s: None)

    def silent(url, method="GET"):
        assert method == "GET", f"must not DELETE a shared dependency: {url}"
        return 404  # poll: queue gone

    def status(url, method="GET", body=None):
        assert method == "GET"
        if "/api/v1/schemas?id=4" in url:
            return 200, {"pagination": {"total": 1},
                         "results": [{"id": 4, "queues": [f"{BASE}/api/v1/queues/9"]}]}
        if "/api/v1/inboxes?id=5" in url:
            return 200, {"pagination": {"total": 0}, "results": []}
        if "queues?engine=6" in url:
            return 200, {"pagination": {"total": 1}, "results": [{"id": 9}]}
        return None, "unexpected"

    monkeypatch.setattr(server, "_http_request_silent", silent)
    monkeypatch.setattr(server, "_http_request_status", status)
    _, emitted = run_handler(monkeypatch, "rossum_delete_queue",
                             {"queue_id": 7}, _delete_queue_responder)
    out = emitted_payload(emitted)
    assert out["schema"] == {"id": 4, "result": "skipped_shared", "queues": [9]}
    assert out["engine"] == {"id": 6, "result": "skipped_shared",
                             "queues_still_using_it": 1}


def test_delete_queue_ignores_stale_backreference_to_deleted_queue(monkeypatch):
    # The dependency lists may still name the just-deleted queue while its async
    # deletion settles — that must not be misread as "shared with another queue".
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    monkeypatch.setattr(server, "_http_request_silent",
                        lambda url, method="GET": 404 if method == "GET" else 204)

    def status(url, method="GET", body=None):
        if "/api/v1/schemas?id=4" in url:
            return 200, {"pagination": {"total": 1},
                         "results": [{"id": 4, "queues": [f"{BASE}/api/v1/queues/7"]}]}
        if "/api/v1/inboxes?id=5" in url:
            return 200, {"pagination": {"total": 0}, "results": []}
        if "queues?engine=6" in url:
            return 200, {"pagination": {"total": 1}, "results": [{"id": 7}]}
        return None, "unexpected"

    monkeypatch.setattr(server, "_http_request_status", status)
    _, emitted = run_handler(monkeypatch, "rossum_delete_queue",
                             {"queue_id": 7}, _delete_queue_responder)
    out = emitted_payload(emitted)
    assert out["schema"] == {"id": 4, "result": "deleted"}
    assert out["engine"] == {"id": 6, "result": "deleted"}


def test_delete_queue_engine_check_fails_closed(monkeypatch):
    # A 2xx usage response without pagination.total must SKIP the engine delete,
    # not default to "0 users -> delete".
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    monkeypatch.setattr(server, "_http_request_silent",
                        lambda url, method="GET": (_ for _ in ()).throw(
                            AssertionError("engine must not be deleted"))
                        if method == "DELETE" else 404)

    def status(url, method="GET", body=None):
        if "/api/v1/schemas?id=4" in url or "/api/v1/inboxes?id=5" in url:
            return 200, {"pagination": {"total": 0}, "results": []}
        if "queues?engine=6" in url:
            return 200, {"results": []}  # no pagination.total
        return None, "unexpected"

    monkeypatch.setattr(server, "_http_request_status", status)
    _, emitted = run_handler(monkeypatch, "rossum_delete_queue",
                             {"queue_id": 7}, _delete_queue_responder)
    out = emitted_payload(emitted)
    assert out["engine"]["result"].startswith("skipped (could not check usage")


def test_delete_cascade_dep_retries_while_deletion_settles(monkeypatch):
    # 400/409 = async queue deletion not settled server-side: one retry, then an
    # actionable "settling" skip instead of a hard failure.
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    codes = [400, 204]
    monkeypatch.setattr(server, "_http_request_silent",
                        lambda url, method="GET": codes.pop(0))
    assert server._delete_cascade_dep(f"{BASE}/api/v1/engines/6", 6) == {
        "id": 6, "result": "deleted"}

    codes = [409, 409]
    out = server._delete_cascade_dep(f"{BASE}/api/v1/schemas/4", 4)
    assert out["id"] == 4
    assert "still settling" in out["result"]


def test_delete_queue_no_cascade_on_poll_timeout(monkeypatch):
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    poll_gets = []
    monkeypatch.setattr(server, "_http_request_silent",
                        lambda url, method="GET": poll_gets.append(url) or 200)
    monkeypatch.setattr(server, "_http_request_status",
                        lambda url, method="GET", body=None: (_ for _ in ()).throw(
                            AssertionError("cascade must not run on timeout")))
    _, emitted = run_handler(monkeypatch, "rossum_delete_queue",
                             {"queue_id": 7, "poll_timeout": 0}, _delete_queue_responder)
    out = emitted_payload(emitted)
    assert out["queue_deleted"] is False
    assert poll_gets, "even a degenerate timeout must make at least one poll GET"
    assert "schema" not in out and "inbox" not in out and "engine" not in out
    assert "cascade was NOT attempted" in out["note"]


def test_delete_queue_cascade_false_skips_deps(monkeypatch):
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    monkeypatch.setattr(server, "_http_request_silent", lambda url, method="GET": 404)
    monkeypatch.setattr(server, "_http_request_status",
                        lambda url, method="GET", body=None: (_ for _ in ()).throw(
                            AssertionError("cascade=false must not touch dependencies")))
    fake, emitted = run_handler(monkeypatch, "rossum_delete_queue",
                                {"queue_id": 7, "cascade": False}, _delete_queue_responder)
    out = emitted_payload(emitted)
    assert out["queue_deleted"] is True
    # no pre-read either: the only _http_request call is the DELETE itself
    assert [c["method"] for c in fake.calls] == ["DELETE"]
    assert "schema" not in out and "inbox" not in out and "engine" not in out


def test_queue_lifecycle_annotations():
    assert server.TOOLS["rossum_create_queue_from_template"]["annotations"]["readOnlyHint"] is False
    assert server.TOOLS["rossum_create_queue_from_template"]["annotations"]["destructiveHint"] is False
    assert server.TOOLS["rossum_duplicate_queue"]["annotations"]["destructiveHint"] is False
    assert server.TOOLS["rossum_patch_queue"]["annotations"]["destructiveHint"] is False
    assert server.TOOLS["rossum_delete_queue"]["annotations"]["destructiveHint"] is True


# --- engine-field CRUD + schema validate (engine-bound schema editing bundle) ---

def test_validate_schema_builds_body_and_reports_valid(monkeypatch):
    fake, emitted = run_handler(
        monkeypatch, "rossum_validate_schema",
        {"content": [{"category": "section", "id": "s", "children": []}], "schema_id": 42},
        lambda url, method, body: {},  # live API: HTTP 200 + {} means valid
    )
    call = fake.calls[0]
    assert call["url"].endswith("/api/v1/schemas/validate")
    assert call["method"] == "POST"
    assert call["body"] == {
        "content": [{"category": "section", "id": "s", "children": []}],
        "id": 42,  # schema_id maps to the API's 'id' key (enables engine checks)
    }
    out = emitted_payload(emitted)
    assert out == {"valid": True, "errors": {}, "source": "inline", "datapoints": 0}


def test_validate_schema_surfaces_error_tree(monkeypatch):
    tree = {"content": [{"children": {"3": {"id": ["Engine restriction: ..."]}}}]}
    fake, emitted = run_handler(
        monkeypatch, "rossum_validate_schema",
        {"content": [{"category": "section", "id": "s", "children": []}]},
        lambda url, method, body: tree,
    )
    assert "id" not in fake.calls[0]["body"]  # no schema_id -> no 'id' key
    out = emitted_payload(emitted)
    assert out["valid"] is False
    assert out["errors"] == tree


def test_create_engine_field_builds_body(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_create_engine_field",
        {"engine_id": 8, "name": "doc_ref", "label": "Doc Ref", "type": "string",
         "subtype": "alphanumeric", "pre_trained_field_id": "document_id",
         "tabular": True, "multiline": "false"},
        lambda url, method, body: {"id": 3},
    )
    call = fake.calls[0]
    assert call["url"].endswith("/api/v1/engine_fields")
    assert call["method"] == "POST"
    assert call["body"] == {
        "engine": f"{BASE}/api/v1/engines/8",
        "name": "doc_ref",
        "label": "Doc Ref",
        "type": "string",
        "subtype": "alphanumeric",
        "pre_trained_field_id": "document_id",
        "tabular": True,
        "multiline": "false",
    }


def test_create_engine_field_minimal_omits_optionals(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_create_engine_field",
        {"engine_id": 8, "name": "doc_ref", "label": "Doc Ref", "type": "string"},
        lambda url, method, body: {"id": 3},
    )
    body = fake.calls[0]["body"]
    assert set(body) == {"engine", "name", "label", "type"}


def test_patch_engine_field_partial_body(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_engine_field",
        {"engine_field_id": 3, "label": "Renamed", "subtype": None},
        lambda url, method, body: {"id": 3},
    )
    call = fake.calls[0]
    assert call["url"].endswith("/api/v1/engine_fields/3")
    assert call["method"] == "PATCH"
    # explicit null clears subtype; unspecified fields are not sent at all
    assert call["body"] == {"label": "Renamed", "subtype": None}


def test_delete_engine_field_success(monkeypatch):
    monkeypatch.setattr(server, "_http_request_status",
                        lambda url, method="GET", body=None: (204, None))
    _, emitted = run_handler(monkeypatch, "rossum_delete_engine_field",
                             {"engine_field_id": 3},
                             lambda url, method, body: None)
    text = emitted[-1]["result"]["content"][0]["text"]
    assert "deleted" in text
    assert not emitted[-1]["result"].get("isError")


def _delete_409_responder(calls, *, field=None, queues=None):
    """Responder for the delete-engine-field 409 path with pluggable lookups."""
    field = field if field is not None else {
        "name": "doc_ref", "engine": f"{BASE}/api/v1/engines/8"}
    queues = queues if queues is not None else {
        "pagination": {"total": 1},
        "results": [{"schema": f"{BASE}/api/v1/schemas/44"}]}

    def status(url, method="GET", body=None):
        calls.append((method, url))
        if method == "DELETE":
            return 409, {"detail": "Cannot delete engine field used in a schema.",
                         "code": "conflict_referenced"}
        if "/api/v1/engine_fields/3?fields=name,engine" in url:
            return 200, field
        if "/api/v1/queues?engine=8" in url:
            return 200, queues
        raise AssertionError(f"unexpected request {method} {url}")
    return status


def test_delete_engine_field_409_guard_names_schemas(monkeypatch):
    calls = []
    monkeypatch.setattr(server, "_http_request_status", _delete_409_responder(calls))
    _, emitted = run_handler(monkeypatch, "rossum_delete_engine_field",
                             {"engine_field_id": 3},
                             lambda url, method, body: None)
    result = emitted[-1]["result"]
    assert result.get("isError")
    text = result["content"][0]["text"]
    assert "rossum_patch_schema" in text          # remediation order is spelled out
    assert "'doc_ref'" in text                    # field name resolved
    assert "44" in text                           # offending schema candidates listed
    assert "only the first" not in text           # single full page -> no truncation note
    assert calls[0][0] == "DELETE"                # no pre-flight reads before the DELETE


def test_delete_engine_field_409_flags_truncated_queue_page(monkeypatch):
    queues = {"pagination": {"total": 150},
              "results": [{"schema": f"{BASE}/api/v1/schemas/44"}] * 100}
    monkeypatch.setattr(server, "_http_request_status",
                        _delete_409_responder([], queues=queues))
    _, emitted = run_handler(monkeypatch, "rossum_delete_engine_field",
                             {"engine_field_id": 3},
                             lambda url, method, body: None)
    text = emitted[-1]["result"]["content"][0]["text"]
    assert "only the first 100 of 150 queues" in text


def test_delete_engine_field_409_survives_unparseable_schema_url(monkeypatch):
    # one odd schema URL must not TypeError the whole remediation (mixed int/str sort)
    queues = {"pagination": {"total": 2},
              "results": [{"schema": f"{BASE}/api/v1/schemas/44"},
                          {"schema": f"{BASE}/api/v1/schemas/oddball/"}]}
    monkeypatch.setattr(server, "_http_request_status",
                        _delete_409_responder([], queues=queues))
    _, emitted = run_handler(monkeypatch, "rossum_delete_engine_field",
                             {"engine_field_id": 3},
                             lambda url, method, body: None)
    text = emitted[-1]["result"]["content"][0]["text"]
    assert "44" in text
    assert "Internal error" not in text


def test_delete_engine_field_409_skips_queue_lookup_without_engine(monkeypatch):
    calls = []
    monkeypatch.setattr(server, "_http_request_status",
                        _delete_409_responder(calls, field={"name": "doc_ref",
                                                            "engine": None}))
    _, emitted = run_handler(monkeypatch, "rossum_delete_engine_field",
                             {"engine_field_id": 3},
                             lambda url, method, body: None)
    text = emitted[-1]["result"]["content"][0]["text"]
    assert "'doc_ref'" in text                    # name still reported
    assert "engine=None" not in "".join(u for _, u in calls)
    assert all("/queues?" not in u for _, u in calls)


def test_delete_engine_field_transport_failure_not_reported_as_http(monkeypatch):
    monkeypatch.setattr(server, "_http_request_status",
                        lambda url, method="GET", body=None: (None, "URLError: timed out"))
    _, emitted = run_handler(monkeypatch, "rossum_delete_engine_field",
                             {"engine_field_id": 3},
                             lambda url, method, body: None)
    result = emitted[-1]["result"]
    assert result.get("isError")
    text = result["content"][0]["text"]
    assert "HTTP None" not in text                # transport failure, not an API answer
    assert text.startswith("Error:")
    assert "may or may not have reached" in text


def test_delete_engine_field_401_invalidates_and_keeps_body(monkeypatch):
    monkeypatch.setattr(server, "_http_request_status",
                        lambda url, method="GET", body=None:
                        (401, {"detail": "Token belongs to another organization."}))
    invalidated = []
    monkeypatch.setattr(server, "_invalidate_connection",
                        lambda: invalidated.append(True))
    _, emitted = run_handler(monkeypatch, "rossum_delete_engine_field",
                             {"engine_field_id": 3},
                             lambda url, method, body: None)
    text = emitted[-1]["result"]["content"][0]["text"]
    assert invalidated
    assert "rossum_set_token" in text
    assert "another organization" in text         # API error detail preserved


def test_engine_field_bundle_annotations():
    assert server.TOOLS["rossum_validate_schema"]["annotations"]["readOnlyHint"] is True
    assert server.TOOLS["rossum_create_engine_field"]["annotations"]["destructiveHint"] is False
    assert server.TOOLS["rossum_patch_engine_field"]["annotations"]["destructiveHint"] is False
    assert server.TOOLS["rossum_delete_engine_field"]["annotations"]["destructiveHint"] is True


# --- operational outliers: bulk label apply + user patch ---

def test_apply_labels_builds_bulk_body(monkeypatch):
    fake, emitted = run_handler(
        monkeypatch, "rossum_apply_labels",
        {"annotation_ids": [10, 11], "add_label_ids": [42], "remove_label_ids": [43]},
        lambda url, method, body: 204,  # live API: 204 No Content
    )
    call = fake.calls[0]
    assert call["url"] == f"{BASE}/api/v1/labels/apply"
    assert call["method"] == "POST"
    assert call["parse_json"] is False            # 204 has no body to parse
    assert call["body"] == {
        "operations": {
            "add": [f"{BASE}/api/v1/labels/42"],
            "remove": [f"{BASE}/api/v1/labels/43"],
        },
        "objects": {
            "annotations": [
                f"{BASE}/api/v1/annotations/10",
                f"{BASE}/api/v1/annotations/11",
            ],
        },
    }
    text = emitted[-1]["result"]["content"][0]["text"]
    assert "2 annotation" in text


def test_apply_labels_add_only_omits_remove(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_apply_labels",
        {"annotation_ids": [10], "add_label_ids": [42]},
        lambda url, method, body: 204,
    )
    assert fake.calls[0]["body"]["operations"] == {"add": [f"{BASE}/api/v1/labels/42"]}


def test_apply_labels_requires_add_or_remove(monkeypatch):
    fake, emitted = run_handler(
        monkeypatch, "rossum_apply_labels",
        {"annotation_ids": [10]},
        lambda url, method, body: 204,
    )
    assert not fake.calls                          # no request without an operation
    res = emitted[-1]["result"]
    assert res.get("isError")
    assert "add_label_ids" in res["content"][0]["text"]


def test_patch_user_maps_ids_to_urls(monkeypatch):
    user = {"id": 5, "url": f"{BASE}/api/v1/users/5", "is_active": False}
    fake, emitted = run_handler(
        monkeypatch, "rossum_patch_user",
        {"user_id": 5, "queue_ids": [1, 2], "group_ids": [3],
         "is_active": False, "first_name": "Ann"},
        lambda url, method, body: user,
    )
    call = fake.calls[0]
    assert call["url"] == f"{BASE}/api/v1/users/5"
    assert call["method"] == "PATCH"
    assert call["body"] == {
        "queues": [f"{BASE}/api/v1/queues/1", f"{BASE}/api/v1/queues/2"],
        "groups": [f"{BASE}/api/v1/groups/3"],
        "is_active": False,
        "first_name": "Ann",
    }
    assert emitted_payload(emitted) == user


def test_patch_user_partial_body(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_user",
        {"user_id": 5, "is_active": True},
        lambda url, method, body: {"id": 5},
    )
    assert fake.calls[0]["body"] == {"is_active": True}


def test_patch_user_requires_a_field(monkeypatch):
    fake, emitted = run_handler(
        monkeypatch, "rossum_patch_user",
        {"user_id": 5},
        lambda url, method, body: {"id": 5},
    )
    assert not fake.calls                          # nothing to change -> no request
    res = emitted[-1]["result"]
    assert res.get("isError")


def test_operational_outlier_annotations():
    assert server.TOOLS["rossum_apply_labels"]["annotations"]["readOnlyHint"] is False
    assert server.TOOLS["rossum_apply_labels"]["annotations"]["destructiveHint"] is False
    assert server.TOOLS["rossum_patch_user"]["annotations"]["readOnlyHint"] is False
    assert server.TOOLS["rossum_patch_user"]["annotations"]["destructiveHint"] is False


def test_apply_labels_schema_rejects_empty_targets():
    # annotation_ids: [] would POST "annotations": [] and report success for a
    # no-op — minItems pushes that to the validation layer (delete_annotation parity).
    props = server.TOOLS["rossum_apply_labels"]["inputSchema"]["properties"]
    assert props["annotation_ids"]["minItems"] == 1


def test_rossum_patch_rejects_empty_body_family_wide(monkeypatch):
    # The empty-body guard lives in _rossum_patch so EVERY patch tool gets it:
    # a PATCH {} round-trip returns the unchanged resource and reads as success.
    fake, emitted = run_handler(
        monkeypatch, "rossum_patch_hook", {"hook_id": 7},
        lambda url, method, body: {"id": 7},
    )
    assert not fake.calls
    res = emitted[-1]["result"]
    assert res.get("isError")
    assert "nothing to update" in res["content"][0]["text"].lower()


# --- update_annotation_content: compact/verbose projection (usability fix 1) ---
#
# The content-operations endpoint echoes the full merged content tree (~hundreds
# of KB on real annotations). The tool must default to a compact projection —
# ops applied + touched datapoints + status/blocker summary — reusing the same
# projection helpers as rossum_get_annotation, with view="verbose" preserving
# the old full echo.

_OPS_TREE = {"results": [{
    "category": "section",
    "children": [
        {"category": "datapoint", "id": 101, "schema_id": "customer_match",
         "content": {"value": "ACME"}, "validation_sources": ["human"]},
        {"category": "datapoint", "id": 102, "schema_id": "invoice_id",
         "content": {"value": "INV-1"}, "validation_sources": ["score"]},
        {"category": "multivalue", "id": 300, "schema_id": "line_items", "children": [
            {"category": "tuple", "id": 301, "children": [
                {"category": "datapoint", "id": 302, "schema_id": "item_desc",
                 "content": {"value": "Widget"}, "validation_sources": ["human"]},
            ]},
        ]},
    ],
}]}


_ME_URL = "https://x.example/api/v1/users/9"


def _run_update(monkeypatch, args, *, ann_meta=None, ops_response=_OPS_TREE,
                guard_code=200, guard_body=None, whoami=(200, {"url": _ME_URL})):
    """Drive rossum_update_annotation_content with the pre-write status guard,
    the whoami owner check, the ops call, and the best-effort post-write
    annotation read all mocked."""
    silent_calls = []
    monkeypatch.setattr(
        server, "_http_request_silent",
        lambda url, method="GET": silent_calls.append(url) or 200,
    )
    status_calls = []
    if ann_meta is None:
        ann_meta = {"id": 55, "status": "to_review", "automation_blocker": None}

    def fake_status(url, *, method="GET", body=None):
        status_calls.append(url)
        if "auth/user" in url:
            return whoami
        return (guard_code, ann_meta) if guard_code == 200 else (guard_code, guard_body)

    monkeypatch.setattr(server, "_http_request_status", fake_status)

    def responder(url, method, body):
        if url.endswith("/content/operations"):
            return ops_response
        return None

    fake, emitted = run_handler(
        monkeypatch, "rossum_update_annotation_content", args, responder)
    return fake, emitted, silent_calls, status_calls


def test_update_annotation_content_compact_default(monkeypatch):
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]
    fake, emitted, silent_calls, _ = _run_update(
        monkeypatch, {"annotation_id": 55, "operations": ops})
    # request contract: status-guarded direct write — no start, no cancel
    assert fake.calls[0]["url"].endswith("/annotations/55/content/operations")
    assert fake.calls[0]["body"] == {"operations": ops}
    assert silent_calls == []
    assert not any(c["url"].endswith("/start") for c in fake.calls)
    out = emitted_payload(emitted)
    assert out["annotation_id"] == 55
    assert out["operations_applied"] == 1
    assert "result" not in out                       # full tree NOT echoed
    assert out["touched"] == [
        {"id": 101, "schema_id": "customer_match", "value": "ACME", "src": "human"},
    ]
    assert out["status"] == "to_review"
    assert out["blocker"] is None
    # the whole response stays small — that's the point of the fix
    assert len(emitted[-1]["result"]["content"][0]["text"]) < 2000


def test_update_annotation_content_compact_remove_ops(monkeypatch):
    ops = [{"op": "remove", "id": 301}]
    _, emitted, _, _ = _run_update(
        monkeypatch, {"annotation_id": 55, "operations": ops})
    out = emitted_payload(emitted)
    assert out["removed_ids"] == [301]
    assert out["touched"] == []                      # removed node no longer in tree


def test_update_annotation_content_fields_filter(monkeypatch):
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]
    _, emitted, _, _ = _run_update(
        monkeypatch,
        {"annotation_id": 55, "operations": ops, "fields": ["customer_match"]})
    out = emitted_payload(emitted)
    # same projection shape as rossum_get_annotation, filtered to the schema_id,
    # plus the datapoint id needed for follow-up operations
    assert out["fields"] == {"customer_match": {"value": "ACME", "src": "human", "id": 101}}
    assert "invoice_id" not in out["fields"]


def test_update_annotation_content_verbose_preserves_full_result(monkeypatch):
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]
    _, emitted, _, status_calls = _run_update(
        monkeypatch,
        {"annotation_id": 55, "operations": ops, "view": "verbose"})
    out = emitted_payload(emitted)
    # exact legacy shape: full ops response echoed under "result"
    assert out == {"annotation_id": 55, "operations_applied": 1, "result": _OPS_TREE}
    assert len(status_calls) == 1                    # guard only; no post-write read in verbose mode


def test_update_annotation_content_schema_has_view_and_fields():
    props = server.TOOLS["rossum_update_annotation_content"]["inputSchema"]["properties"]
    assert props["view"]["enum"] == ["compact", "verbose"]
    assert props["fields"]["type"] == "array"
    desc = server.TOOLS["rossum_update_annotation_content"]["description"]
    assert "view" in desc and "fields" in desc


# --- update_annotation_content: status guard (no start/cancel lock ritual) ---
#
# Verified live 2026-07-23: content/operations needs NO review session — it
# succeeds on to_review, postponed, and even confirmed annotations, preserving
# the status. The tool therefore writes directly (no start/cancel, no
# annotation_content.started side effects) and guards on status itself, because
# the API would silently accept an edit on a confirmed/exported document.

def test_update_annotation_content_allows_postponed_without_start(monkeypatch):
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]
    fake, emitted, silent_calls, _ = _run_update(
        monkeypatch, {"annotation_id": 55, "operations": ops},
        ann_meta={"id": 55, "status": "postponed", "automation_blocker": None})
    assert fake.calls[0]["url"].endswith("/annotations/55/content/operations")
    assert silent_calls == []                        # no cancel — status untouched
    out = emitted_payload(emitted)
    assert out["status"] == "postponed"              # read-back reflects preserved status


def test_update_annotation_content_refuses_confirmed(monkeypatch):
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]
    fake, emitted, silent_calls, status_calls = _run_update(
        monkeypatch, {"annotation_id": 55, "operations": ops},
        ann_meta={"id": 55, "status": "confirmed"})
    assert fake.calls == []                          # nothing written
    assert silent_calls == []
    assert len(status_calls) == 1                    # guard read only
    res = emitted[-1]["result"]
    assert res.get("isError")
    text = res["content"][0]["text"]
    assert "'confirmed'" in text and "refusing" in text


def test_update_annotation_content_refuses_on_guard_read_failure(monkeypatch):
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]
    fake, emitted, _, _ = _run_update(
        monkeypatch, {"annotation_id": 55, "operations": ops},
        guard_code=503, guard_body="bad gateway")
    assert fake.calls == []                          # never writes blind
    res = emitted[-1]["result"]
    assert res.get("isError")
    # delegated to _emit_http_error: real status + the API's error detail
    assert "HTTP 503" in res["content"][0]["text"]
    assert "bad gateway" in res["content"][0]["text"]


def test_update_annotation_content_guard_401_prompts_reauth(monkeypatch):
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]
    fake, emitted, _, _ = _run_update(
        monkeypatch, {"annotation_id": 55, "operations": ops},
        guard_code=401, guard_body={"detail": "Invalid token."})
    assert fake.calls == []
    res = emitted[-1]["result"]
    assert res.get("isError")
    # the guard must go through the standard 401 ladder (re-auth hint +
    # connection invalidation), not a hand-rolled opaque message
    assert "rossum_set_token" in res["content"][0]["text"]


def test_update_annotation_content_allows_own_reviewing_session(monkeypatch):
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]
    fake, emitted, _, status_calls = _run_update(
        monkeypatch, {"annotation_id": 55, "operations": ops},
        ann_meta={"id": 55, "status": "reviewing", "modifier": _ME_URL,
                  "automation_blocker": None})
    assert fake.calls[0]["url"].endswith("/annotations/55/content/operations")
    assert any("auth/user" in u for u in status_calls)   # owner check ran
    out = emitted_payload(emitted)
    assert out["status"] == "reviewing"


def test_update_annotation_content_refuses_foreign_reviewing_session(monkeypatch):
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]
    fake, emitted, _, _ = _run_update(
        monkeypatch, {"annotation_id": 55, "operations": ops},
        ann_meta={"id": 55, "status": "reviewing",
                  "modifier": "https://x.example/api/v1/users/777"})
    assert fake.calls == []                          # nothing written
    res = emitted[-1]["result"]
    assert res.get("isError")
    assert "another user" in res["content"][0]["text"]
    assert "users/777" in res["content"][0]["text"]


def test_update_annotation_content_refuses_reviewing_when_whoami_fails(monkeypatch):
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]
    fake, emitted, _, _ = _run_update(
        monkeypatch, {"annotation_id": 55, "operations": ops},
        ann_meta={"id": 55, "status": "reviewing", "modifier": _ME_URL},
        whoami=(503, None))
    assert fake.calls == []                          # fail closed
    assert emitted[-1]["result"].get("isError")


def test_update_annotation_content_no_success_payload_when_ops_fail(monkeypatch):
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]
    fake, emitted, _, _ = _run_update(
        monkeypatch, {"annotation_id": 55, "operations": ops}, ops_response=None)
    # guard passed, the ops POST failed (the real _http_request emits its own
    # error) — the handler must not fabricate a success payload on top
    assert fake.calls[0]["url"].endswith("/annotations/55/content/operations")
    assert emitted == []


# --- dispatch-level required-argument validation (usability fix 2) ---

def test_validate_tool_arguments_missing_required():
    msg = server._validate_tool_arguments("rossum_get_annotation", {"id": 5})
    assert msg is not None
    assert "annotation_id" in msg
    assert "missing" in msg.lower()
    assert "'id'" in msg                # names the unexpected key as likely misnamed


def test_validate_tool_arguments_null_counts_as_missing():
    msg = server._validate_tool_arguments("rossum_get_annotation", {"annotation_id": None})
    assert msg is not None and "annotation_id" in msg


def test_validate_tool_arguments_ok():
    assert server._validate_tool_arguments(
        "rossum_get_annotation", {"annotation_id": 5}) is None
    # tools without required params accept empty args
    assert server._validate_tool_arguments("rossum_whoami", {}) is None


# --- auth-expiry ergonomics (usability fix 3): every path says rossum_set_token ---

def test_http_request_status_not_connected_directs_to_set_token(monkeypatch):
    monkeypatch.setattr(server, "_cached_token", None)
    status, body = server._http_request_status("https://x/api/v1/annotations/1")
    assert status is None
    assert "rossum_set_token" in body


def _fake_401(monkeypatch):
    import io
    import urllib.error

    def fake_urlopen(req, timeout=None, context=None):
        raise urllib.error.HTTPError(
            req.full_url, 401, "Unauthorized", {},
            io.BytesIO(b'{"detail":"Invalid token."}'))

    monkeypatch.setattr(server.urllib.request, "urlopen", fake_urlopen)


def _seed_connection(monkeypatch):
    monkeypatch.setattr(server, "_cached_base_url", BASE)
    monkeypatch.setattr(server, "_cached_token", "expired-token")
    monkeypatch.setattr(server, "_token_validated", True)


def test_http_request_raw_401_directs_to_set_token(monkeypatch):
    _seed_connection(monkeypatch)
    _fake_401(monkeypatch)
    emitted = []
    monkeypatch.setattr(server, "write_message", lambda msg: emitted.append(msg))
    out = server._http_request_raw(1, f"{BASE}/api/v1/uploads", raw_body=b"x")
    assert out is None
    res = emitted[-1]["result"]
    assert res.get("isError")
    text = res["content"][0]["text"]
    assert "rossum_set_token" in text
    # 401 means invalid OR expired OR revoked — the message must not claim expiry only
    assert "invalid, expired, or revoked" in text
    assert server._token_validated is False          # connection invalidated


def test_http_get_bytes_401_directs_to_set_token(monkeypatch):
    _seed_connection(monkeypatch)
    _fake_401(monkeypatch)
    emitted = []
    monkeypatch.setattr(server, "write_message", lambda msg: emitted.append(msg))
    out = server._http_get_bytes(1, f"{BASE}/api/v1/documents/1/content")
    assert out is None
    res = emitted[-1]["result"]
    assert res.get("isError")
    assert "rossum_set_token" in res["content"][0]["text"]
    assert "invalid, expired, or revoked" in res["content"][0]["text"]
    assert server._token_validated is False


_NO_AUTH_TOOLS = {
    "rossum_set_token",                  # establishes the connection itself
    "rossum_generate_export_settings",   # pure local transform
    "data_storage_healthz",              # explicitly auth-free (live reachability probe)
}


def _dummy_args(schema):
    """Minimal syntactically-valid arguments for a tool schema (required only)."""
    args = {}
    props = schema.get("properties", {})
    for name in schema.get("required", []):
        ptype = props.get(name, {}).get("type", "string")
        if isinstance(ptype, list):
            ptype = ptype[0]
        args[name] = {
            "integer": 1, "number": 1, "boolean": False,
            "array": ["x"], "object": {"x": "y"},
        }.get(ptype, "x")
    return args


def test_every_auth_tool_directs_to_set_token_when_disconnected(monkeypatch):
    """Sweep: with no cached connection, every auth-dependent tool must emit the
    'call rossum_set_token' guidance — never a raw exception or a silent no-op."""
    monkeypatch.setattr(server, "_cached_base_url", None)
    monkeypatch.setattr(server, "_cached_token", None)
    monkeypatch.setattr(server, "_token_validated", False)

    def no_network(*a, **k):
        raise AssertionError("network call attempted before connection check")

    for helper in ("_http_request", "_http_request_raw", "_http_get_bytes",
                   "_http_get_typed", "_http_request_silent"):
        monkeypatch.setattr(server, helper, no_network)
    # _http_request_status stays real: with no token it must itself return the
    # set_token message (covered above) without touching the network.

    offenders = []
    for name, tool in server.TOOLS.items():
        if name in _NO_AUTH_TOOLS:
            continue
        emitted = []
        monkeypatch.setattr(server, "write_message",
                            lambda msg, _e=emitted: _e.append(msg))
        try:
            server.HANDLERS[name](1, _dummy_args(tool["inputSchema"]))
        except Exception as e:  # noqa: BLE001 — collecting offenders
            offenders.append((name, f"raised {type(e).__name__}: {e}"))
            continue
        if not emitted:
            offenders.append((name, "emitted nothing"))
            continue
        res = emitted[-1]["result"]
        text = res["content"][0]["text"]
        if not res.get("isError") or "rossum_set_token" not in text:
            offenders.append((name, text[:120]))
    assert not offenders, offenders


# --- rossum_set_token base_url alias (usability fix 4) ---

def test_set_token_accepts_base_url_alias(monkeypatch):
    monkeypatch.setattr(server, "_cached_base_url", None)
    monkeypatch.setattr(server, "_cached_token", None)
    monkeypatch.setattr(server, "_token_validated", False)
    monkeypatch.setattr(server, "_probe_token", lambda base, tok: (True, "ok"))
    emitted = []
    monkeypatch.setattr(server, "write_message", lambda msg: emitted.append(msg))
    server.HANDLERS["rossum_set_token"](
        1, {"token": "tok", "base_url": "https://elis.rossum.ai"})
    text = emitted[-1]["result"]["content"][0]["text"]
    assert not emitted[-1]["result"].get("isError"), text
    assert "Connected to https://elis.rossum.ai" in text
    assert server._cached_base_url == "https://elis.rossum.ai"


def test_set_token_schema_declares_base_url_alias():
    props = server.TOOLS["rossum_set_token"]["inputSchema"]["properties"]
    assert "base_url" in props           # schema-validating clients must allow it


# --- review round: dispatch validation rejects unknown params unconditionally ---
#
# Every tool schema declares additionalProperties:false; the validator must
# enforce it even when all required params are present — otherwise a misnamed
# OPTIONAL argument (queue_id for queue, veiw for view) is silently dropped and
# the tool "succeeds" with different semantics than the caller asked for.

def test_validate_tool_arguments_rejects_unknown_optional():
    # rossum_list_hooks has no required params; 'queue_id' should be 'queue'
    msg = server._validate_tool_arguments("rossum_list_hooks", {"queue_id": 123})
    assert msg is not None
    assert "queue_id" in msg
    assert "'queue'" in msg                  # suggests the declared counterpart


def test_validate_tool_arguments_suggests_snake_case_counterpart():
    msg = server._validate_tool_arguments(
        "data_storage_find", {"collection_name": "invoices"})
    assert msg is not None
    assert "'collectionName'" in msg         # case-normalized match


def test_validate_tool_arguments_suggests_close_typo():
    msg = server._validate_tool_arguments(
        "rossum_update_annotation_content",
        {"annotation_id": 1, "operations": [], "veiw": "verbose"})
    assert msg is not None
    assert "'view'" in msg


def test_validate_tool_arguments_lists_valid_params_on_unknown():
    msg = server._validate_tool_arguments("rossum_list_hooks", {"bogus_xyz": 1})
    assert msg is not None and "queue" in msg   # valid-parameter listing


# --- review round: HTTP error-body reads must never raise; 401 ladder deduped ---

def _fake_401_latin1(monkeypatch):
    import io
    import urllib.error

    def fake_urlopen(req, timeout=None, context=None):
        raise urllib.error.HTTPError(
            req.full_url, 401, "Unauthorized", {},
            io.BytesIO("échec d'authentification".encode("latin-1")))

    monkeypatch.setattr(server.urllib.request, "urlopen", fake_urlopen)


def test_http_helpers_survive_non_utf8_401_body(monkeypatch):
    """A Latin-1 401 body (corporate proxy / SSO page) must not raise
    UnicodeDecodeError past the 401 branch into -32603 — every helper must
    still invalidate the connection and emit the rossum_set_token guidance."""
    helpers = [
        lambda: server._http_request(1, f"{BASE}/api/v1/queues/1"),
        lambda: server._http_request_raw(1, f"{BASE}/api/v1/uploads", raw_body=b"x"),
        lambda: server._http_get_bytes(1, f"{BASE}/api/v1/documents/1/content"),
        lambda: server._http_get_typed(1, f"{BASE}/api/v1/tasks/1"),
    ]
    for call in helpers:
        _seed_connection(monkeypatch)
        _fake_401_latin1(monkeypatch)
        emitted = []
        monkeypatch.setattr(server, "write_message",
                            lambda msg, _e=emitted: _e.append(msg))
        out = call()                             # must not raise
        assert out in (None, (None, None))
        res = emitted[-1]["result"]
        assert res.get("isError")
        assert "rossum_set_token" in res["content"][0]["text"]
        assert server._token_validated is False


def test_401_message_has_single_source_of_truth():
    """This PR's own history: rewording the 401 message required touching 5
    copies. After deduplication through _emit_http_error it must exist once."""
    src = R.SERVER_PY.read_text("utf-8")
    assert src.count("invalid, expired, or revoked") == 1


def test_http_helpers_emit_not_connected_without_token(monkeypatch):
    """The no-token early paths must answer the request (docstrings promise
    'error already sent'); a silent None would leave the MCP client hanging."""
    monkeypatch.setattr(server, "_cached_base_url", None)
    monkeypatch.setattr(server, "_cached_token", None)
    monkeypatch.setattr(server, "_token_validated", False)
    helpers = [
        lambda: server._http_request(1, f"{BASE}/api/v1/queues/1"),
        lambda: server._http_request_raw(1, f"{BASE}/api/v1/uploads", raw_body=b"x"),
        lambda: server._http_get_bytes(1, f"{BASE}/api/v1/documents/1/content"),
        lambda: server._http_get_typed(1, f"{BASE}/api/v1/tasks/1"),
    ]
    for call in helpers:
        emitted = []
        monkeypatch.setattr(server, "write_message",
                            lambda msg, _e=emitted: _e.append(msg))
        out = call()
        assert out in (None, (None, None))
        assert emitted, "no-token path must emit a tool_result"
        res = emitted[-1]["result"]
        assert res.get("isError")
        assert "rossum_set_token" in res["content"][0]["text"]


# --- review round: update_annotation_content compact-mode gaps ---

def test_update_fields_projection_includes_datapoint_and_row_ids(monkeypatch):
    """Rows created by 'add' ops are only reachable through the fields=[...]
    read-back — so that projection must carry the datapoint ids (and row ids)
    needed for follow-up replace/remove ops."""
    ops = [{"op": "add", "id": 300,
            "value": [{"schema_id": "item_desc", "content": {"value": "Widget"}}]}]
    _, emitted, _, _ = _run_update(
        monkeypatch,
        {"annotation_id": 55, "operations": ops, "fields": ["item_desc"]})
    out = emitted_payload(emitted)
    row = out["tables"]["line_items"]["rows"][0]
    assert row["item_desc"]["id"] == 302      # cell datapoint id for replace ops
    assert row["_row_id"] == 301              # tuple id for remove-row ops


def test_update_verbose_with_fields_applies_projection(monkeypatch):
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]
    _, emitted, _, _ = _run_update(
        monkeypatch,
        {"annotation_id": 55, "operations": ops,
         "view": "verbose", "fields": ["customer_match"]})
    out = emitted_payload(emitted)
    assert out["result"] == _OPS_TREE                       # full echo intact
    assert out["fields"]["customer_match"]["value"] == "ACME"  # not silently dropped


def test_update_fields_filter_drops_unmatched_tables(monkeypatch):
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]
    _, emitted, _, _ = _run_update(
        monkeypatch,
        {"annotation_id": 55, "operations": ops, "fields": ["customer_match"]})
    out = emitted_payload(emitted)
    # line_items has no requested cell -> no {} row skeletons re-bloating the response
    assert out["tables"] == {}


def test_update_marks_failed_blocker_readback(monkeypatch):
    ann = {"id": 55, "status": "to_review",
           "automation_blocker": f"{BASE}/api/v1/automation_blockers/9"}

    def fake_status(url, *, method="GET", body=None):
        if "automation_blockers" in url:
            return 502, "bad gateway"
        return 200, ann

    monkeypatch.setattr(server, "_http_request_status", fake_status)
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]

    def responder(url, method, body):
        if url.endswith("/content/operations"):
            return _OPS_TREE
        return None

    _, emitted = run_handler(
        monkeypatch, "rossum_update_annotation_content",
        {"annotation_id": 55, "operations": ops}, responder)
    out = emitted_payload(emitted)
    assert out["status"] == "to_review"
    # a failed blocker read must NOT read as "no blocker" (null)
    assert out["blocker"] is not None
    assert "read-back failed" in out["blocker"]


def test_update_marks_failed_annotation_readback(monkeypatch):
    # pre-write status guard succeeds; the post-write read-back fails
    status_responses = iter([
        (200, {"id": 55, "status": "to_review", "automation_blocker": None}),
        (502, "bad gateway"),
    ])
    monkeypatch.setattr(server, "_http_request_status",
                        lambda url, method="GET", body=None: next(status_responses))
    ops = [{"op": "replace", "id": 101, "value": {"content": {"value": "ACME"}}}]

    def responder(url, method, body):
        if url.endswith("/content/operations"):
            return _OPS_TREE
        return None

    _, emitted = run_handler(
        monkeypatch, "rossum_update_annotation_content",
        {"annotation_id": 55, "operations": ops}, responder)
    out = emitted_payload(emitted)
    assert "status" not in out                # unknown, not fabricated
    assert "read-back failed" in out["_meta"]["read_back"]


def test_configuration_changelog_snapshot_is_opt_in_and_gated(monkeypatch):
    """A single object snapshot can exceed 100 kB, so it must be excluded by default
    and only fetched for an explicitly named version_id."""
    row = {
        "version_id": 900001, "object_type": "schema", "object_id": 1042,
        "name": "Invoice Schema", "version_event": "update", "changed_fields": ["content"],
        "version_created_at": "2026-01-01T00:00:00Z", "modifier_id": 77,
        "description": None, "snapshot": {"content": ["HUGE"]},
    }
    responder = lambda url, method, body: {"results": [row], "pagination": {"total": 1}}

    fake, emitted = run_handler(
        monkeypatch, "rossum_list_configuration_changelog",
        {"object_type": "schema"}, responder)
    default = emitted[-1]["result"]["content"][0]["text"]
    assert "HUGE" not in default
    assert "snapshot" not in json.loads(default)["results"][0]
    assert "include_snapshot" not in fake.calls[0]["url"]

    fake, emitted = run_handler(
        monkeypatch, "rossum_list_configuration_changelog",
        {"version_id": "900001", "include_snapshot": True}, responder)
    opted_in = json.loads(emitted[-1]["result"]["content"][0]["text"])
    assert opted_in["results"][0]["snapshot"] == {"content": ["HUGE"]}
    assert "include_snapshot=true" in fake.calls[0]["url"]


def test_configuration_changelog_snapshot_without_version_id_is_refused(monkeypatch):
    """include_snapshot on an unfiltered list would return megabytes — refuse before
    spending the request."""
    responder = lambda url, method, body: {"results": [], "pagination": {"total": 0}}
    fake, emitted = run_handler(
        monkeypatch, "rossum_list_configuration_changelog",
        {"include_snapshot": True}, responder)
    assert fake.calls == []
    result = emitted[-1]["result"]
    assert result["isError"] is True
    assert "requires version_id" in result["content"][0]["text"]


def test_configuration_changelog_passes_multivalue_filters_verbatim(monkeypatch):
    """The API takes comma-separated multi-value filters; the handler must not mangle them."""
    responder = lambda url, method, body: {"results": [], "pagination": {"total": 0}}
    fake, _ = run_handler(
        monkeypatch, "rossum_list_configuration_changelog",
        {"object_type": "hook,rule", "changed_fields": "content,settings",
         "version_event": "update,delete", "max_results": 5}, responder)
    url = fake.calls[0]["url"]
    assert "object_type=hook%2Crule" in url
    assert "changed_fields=content%2Csettings" in url
    assert "version_event=update%2Cdelete" in url
    assert "page_size=5" in url


def _changelog_pages(row, pages=5, per_page=100):
    """Responder yielding a finite but oversized paginated feed — enough rows (500) to blow
    past every cap in the handler if one is missing, but bounded, so a regression fails on an
    assertion instead of hanging the suite on an endless walk."""
    state = {"n": 0}

    def responder(url, method, body):
        state["n"] += 1
        next_url = (f"{BASE}/api/v1/configuration_changelog?p={state['n'] + 1}"
                    if state["n"] < pages else None)
        return {
            "results": [dict(row, version_id=i) for i in range(per_page)],
            "pagination": {"total": pages * per_page, "next": next_url},
        }
    return responder


def test_configuration_changelog_caps_are_enforced_not_just_defaulted(monkeypatch):
    """The caps are the point of the tool: snapshot mode must stay at 3 even when a larger
    max_results is asked for, and plain mode must stop at 200 of an endless feed."""
    row = {"version_id": 1, "object_type": "schema", "object_id": 2, "name": "s",
           "version_event": "update", "changed_fields": ["content"],
           "version_created_at": "2026-01-01T00:00:00Z", "modifier_id": 3,
           "description": None, "snapshot": {"content": ["HUGE"]}}
    responder = _changelog_pages(row)

    # Snapshot mode: an explicit larger max_results must not widen the page or the result set.
    fake, emitted = run_handler(
        monkeypatch, "rossum_list_configuration_changelog",
        {"version_id": "1", "include_snapshot": True, "max_results": 50}, responder)
    assert "page_size=3" in fake.calls[0]["url"]
    assert len(json.loads(emitted[-1]["result"]["content"][0]["text"])["results"]) == 3

    # Plain mode: 200 is the ceiling on an endless feed, page_size stays at the API max.
    fake, emitted = run_handler(
        monkeypatch, "rossum_list_configuration_changelog",
        {"max_results": 1000}, responder)
    assert "page_size=100" in fake.calls[0]["url"]
    assert len(json.loads(emitted[-1]["result"]["content"][0]["text"])["results"]) == 200


def test_configuration_changelog_falsy_max_results_does_not_disable_the_cap(monkeypatch):
    """_paginate's caps are `if max_results and ...`, so a falsy 0 would walk every page —
    with snapshots attached that is megabytes. It must clamp to 1, not to unlimited."""
    row = {"version_id": 1, "object_type": "schema", "object_id": 2, "name": "s",
           "version_event": "update", "changed_fields": [], "version_created_at": "x",
           "modifier_id": 3, "description": None, "snapshot": {"content": ["HUGE"]}}
    responder = _changelog_pages(row)

    for args in ({"max_results": 0}, {"max_results": -5}):
        fake, emitted = run_handler(
            monkeypatch, "rossum_list_configuration_changelog", args, responder)
        payload = json.loads(emitted[-1]["result"]["content"][0]["text"])
        assert len(payload["results"]) == 1, args
        assert len(fake.calls) == 1, args
        assert "page_size=1" in fake.calls[0]["url"], args


# --- rossum_patch_annotation: metadata merge semantics ---
# The Rossum API REPLACES annotation.metadata on PATCH. The tool's contract is to
# read-modify-write so callers do not silently destroy unrelated keys (idempotency
# records, classification flags) that other parts of a pipeline own.


def _annotation_with_metadata(metadata):
    """Responder: GET returns an annotation carrying `metadata`, PATCH echoes its body."""
    def responder(url, method, body):
        if method == "GET":
            return {"id": 55, "status": "to_review", "metadata": copy.deepcopy(metadata)}
        return {"id": 55, "status": "to_review", "metadata": (body or {}).get("metadata", {})}
    return responder


def _patched_body(fake):
    """The body of the single PATCH the handler issued."""
    patches = [c for c in fake.calls if c["method"] == "PATCH"]
    assert len(patches) == 1, f"expected exactly one PATCH, got {patches}"
    return patches[0]["body"]


def test_patch_annotation_merges_metadata_with_existing_keys(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_annotation",
        {"annotation_id": 55, "metadata": {"probe_only": True}},
        _annotation_with_metadata(
            {"routing": {"role": "training_copy"}, "vde_dispatch": {"outcome": "recovered"}}),
    )
    assert _patched_body(fake)["metadata"] == {
        "routing": {"role": "training_copy"},
        "vde_dispatch": {"outcome": "recovered"},
        "probe_only": True,
    }


def test_patch_annotation_merge_false_replaces_whole_metadata(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_annotation",
        {"annotation_id": 55, "metadata": {"probe_only": True}, "merge": False},
        _annotation_with_metadata({"routing": {"role": "training_copy"}}),
    )
    assert _patched_body(fake)["metadata"] == {"probe_only": True}
    assert not [c for c in fake.calls if c["method"] == "GET"], (
        "merge=False must not read the annotation first"
    )


def test_patch_annotation_merge_is_top_level_not_deep(monkeypatch):
    """A colliding top-level key is replaced wholesale — nested keys under it are NOT merged."""
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_annotation",
        {"annotation_id": 55, "metadata": {"routing": {"role": "probe"}}},
        _annotation_with_metadata(
            {"routing": {"role": "training_copy", "source": 12}, "keep_me": "yes"}),
    )
    assert _patched_body(fake)["metadata"] == {
        "routing": {"role": "probe"},   # "source" is gone: replaced, not deep-merged
        "keep_me": "yes",               # untouched sibling survives
    }


def test_patch_annotation_without_metadata_does_not_read_the_annotation(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_annotation",
        {"annotation_id": 55, "status": "to_review"},
        _annotation_with_metadata({"routing": {"role": "training_copy"}}),
    )
    assert not [c for c in fake.calls if c["method"] == "GET"]
    assert _patched_body(fake) == {"status": "to_review"}


def test_patch_annotation_sends_training_enabled_without_reading(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_annotation",
        {"annotation_id": 55, "training_enabled": False},
        _annotation_with_metadata({"routing": {"role": "training_copy"}}),
    )
    assert not [c for c in fake.calls if c["method"] == "GET"]
    assert _patched_body(fake) == {"training_enabled": False}


def test_patch_annotation_keeps_training_enabled_through_the_metadata_merge(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_annotation",
        {"annotation_id": 55, "training_enabled": False, "metadata": {"probe": True}},
        _annotation_with_metadata({"keep_me": "yes"}),
    )
    assert _patched_body(fake) == {"training_enabled": False,
                                   "metadata": {"keep_me": "yes", "probe": True}}


def test_patch_annotation_aborts_when_existing_metadata_cannot_be_read(monkeypatch):
    """If the pre-read fails, PATCHing anyway would replace — the destructive outcome the
    merge exists to prevent. Abort instead."""
    def responder(url, method, body):
        return None if method == "GET" else {"id": 55}

    fake, emitted = run_handler(
        monkeypatch, "rossum_patch_annotation",
        {"annotation_id": 55, "metadata": {"probe_only": True}}, responder,
    )
    assert not [c for c in fake.calls if c["method"] == "PATCH"]
    # In production _http_request emits the HTTP error itself before returning None;
    # FakeHTTP does not, so the handler must simply not emit a success here. Asserting
    # `emitted == [] or isError` would short-circuit on the empty list and prove nothing.
    assert [c["method"] for c in fake.calls] == ["GET"]
    assert not any(
        m["result"]["content"][0]["text"].startswith("{") and not m["result"].get("isError")
        for m in emitted
    ), "must not report a successful patch when the pre-read failed"


# --- hook code: file-path input + landed-code integrity digest ---
# Real function hooks run to tens of KB. Reproducing that source verbatim into a tool
# call is expensive and unverifiable, so the code may come from a local file instead,
# and every write reports the sha256 of the code that actually LANDED.

CODE = "def rossum_hook_request_handler(payload):\n    return {'messages': []}\n"
CODE_SHA = hashlib.sha256(CODE.encode("utf-8")).hexdigest()


def _code_file(tmp_path, text=CODE):
    path = tmp_path / "hook.py"
    path.write_text(text, encoding="utf-8")
    return str(path)


def _hook_echo(landed_code=None):
    """Responder: POST/PATCH return a hook whose config.code echoes what was sent,
    unless `landed_code` forces a different value (to simulate a corrupted write)."""
    def responder(url, method, body):
        sent = ((body or {}).get("config") or {}).get("code")
        return {"id": 9, "name": "H", "config": {
            "runtime": "python3.12",
            "code": landed_code if landed_code is not None else sent,
        }}
    return responder


def test_create_hook_reads_code_from_file(monkeypatch, tmp_path):
    fake, _ = run_handler(
        monkeypatch, "rossum_create_hook",
        {"name": "H", "type": "function", "events": ["annotation_content.export"],
         "config": {"runtime": "python3.12"}, "code_file_path": _code_file(tmp_path)},
        _hook_echo(),
    )
    body = fake.calls[0]["body"]
    assert body["config"]["code"] == CODE
    assert body["config"]["runtime"] == "python3.12", "other config keys must survive"


def test_patch_hook_reads_code_from_file(monkeypatch, tmp_path):
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_hook",
        {"hook_id": 9, "code_file_path": _code_file(tmp_path)},
        _hook_echo(),
    )
    assert fake.calls[0]["method"] == "PATCH"
    assert fake.calls[0]["body"]["config"]["code"] == CODE


def test_test_hook_reads_code_from_file(monkeypatch, tmp_path):
    def responder(url, method, body):
        return {"payload": 1} if url.endswith("/generate_payload") else {"result": "ok"}

    fake, _ = run_handler(
        monkeypatch, "rossum_test_hook",
        {"hook_id": 9, "event": "annotation_content", "action": "export",
         "annotation_id": 55, "code_file_path": _code_file(tmp_path)},
        responder,
    )
    test_call = [c for c in fake.calls if c["url"].endswith("/test")][0]
    assert test_call["body"]["config"]["code"] == CODE


def test_patch_hook_reports_sha256_of_landed_code(monkeypatch, tmp_path):
    _, emitted = run_handler(
        monkeypatch, "rossum_patch_hook",
        {"hook_id": 9, "code_file_path": _code_file(tmp_path)},
        _hook_echo(),
    )
    out = emitted_payload(emitted)
    assert out["code_integrity"]["sent_sha256"] == CODE_SHA
    assert out["code_integrity"]["sent_characters"] == len(CODE)
    assert out["code_integrity"]["landed_sha256"] == CODE_SHA
    assert out["code_integrity"]["verified"] is True
    assert out["hook"]["id"] == 9


def test_patch_hook_flags_code_that_did_not_land_intact(monkeypatch, tmp_path):
    """A 2xx does not mean the bytes landed. If the returned hook's code differs from
    what was sent, say so loudly rather than reporting success."""
    _, emitted = run_handler(
        monkeypatch, "rossum_patch_hook",
        {"hook_id": 9, "code_file_path": _code_file(tmp_path)},
        _hook_echo(landed_code="def rossum_hook_request_handler(payload):\n    pass\n"),
    )
    assert emitted[-1]["result"].get("isError") is True
    out = emitted_payload(emitted)
    assert out["code_integrity"]["verified"] is False
    assert out["code_integrity"]["sent_sha256"] == CODE_SHA
    assert out["code_integrity"]["landed_sha256"] != CODE_SHA


def test_inline_code_is_also_digested(monkeypatch):
    """The integrity readback is not a file-path feature — the inline path gets it too."""
    _, emitted = run_handler(
        monkeypatch, "rossum_patch_hook",
        {"hook_id": 9, "config": {"code": CODE}},
        _hook_echo(),
    )
    assert emitted_payload(emitted)["code_integrity"]["sent_sha256"] == CODE_SHA


def test_hook_write_without_code_keeps_the_bare_hook_shape(monkeypatch):
    """No code in play → no integrity block, and the raw hook object is returned unwrapped."""
    _, emitted = run_handler(
        monkeypatch, "rossum_patch_hook", {"hook_id": 9, "active": False},
        lambda url, method, body: {"id": 9, "active": False},
    )
    out = emitted_payload(emitted)
    assert out == {"id": 9, "active": False}


@pytest.mark.parametrize("tool,extra", [
    ("rossum_patch_hook", {"hook_id": 9}),
    ("rossum_create_hook", {"name": "H", "type": "function",
                            "events": ["annotation_content.export"]}),
    ("rossum_test_hook", {"hook_id": 9, "event": "annotation_content",
                          "action": "export", "annotation_id": 55}),
])
def test_code_file_path_conflicts_with_inline_code(monkeypatch, tmp_path, tool, extra):
    fake, emitted = run_handler(
        monkeypatch, tool,
        {**extra, "config": {"code": CODE}, "code_file_path": _code_file(tmp_path)},
        _hook_echo(),
    )
    assert emitted[-1]["result"].get("isError") is True
    assert fake.calls == [], "must not touch the API when the inputs conflict"


@pytest.mark.parametrize("tool,extra", [
    ("rossum_patch_hook", {"hook_id": 9}),
    ("rossum_create_hook", {"name": "H", "type": "function",
                            "events": ["annotation_content.export"], "config": {}}),
    ("rossum_test_hook", {"hook_id": 9, "event": "annotation_content",
                          "action": "export", "annotation_id": 55}),
])
def test_code_file_path_missing_file_errors_before_any_call(monkeypatch, tmp_path, tool, extra):
    fake, emitted = run_handler(
        monkeypatch, tool,
        {**extra, "code_file_path": str(tmp_path / "nope.py")},
        _hook_echo(),
    )
    assert emitted[-1]["result"].get("isError") is True
    assert fake.calls == []


# --- rossum_copy_annotation ---

def _copy_responder(url, method, body, source_queue=7):
    """GET the source annotation (to learn its queue); POST /copy returns the API's real
    shape — an object carrying only the new annotation's URL."""
    if method == "GET":
        return {"id": 55, "queue": f"{BASE}/api/v1/queues/{source_queue}"}
    return {"annotation": f"{BASE}/api/v1/annotations/77"}


def _copy_from_queue(source_queue):
    return lambda url, method, body: _copy_responder(url, method, body, source_queue)


def test_copy_annotation_posts_target_queue_as_url_and_status(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_copy_annotation",
        {"annotation_id": 55, "target_queue": 12, "target_status": "importing"},
        _copy_responder,
    )
    post = [c for c in fake.calls if c["method"] == "POST"][0]
    assert post["url"] == f"{BASE}/api/v1/annotations/55/copy"
    assert post["body"] == {
        "target_queue": f"{BASE}/api/v1/queues/12",
        "target_status": "importing",
    }


def test_copy_annotation_omits_only_unspecified_status(monkeypatch):
    """target_queue is mandatory (the API 400s without it); target_status is not."""
    fake, _ = run_handler(
        monkeypatch, "rossum_copy_annotation",
        {"annotation_id": 55, "target_queue": 12}, _copy_responder)
    post = [c for c in fake.calls if c["method"] == "POST"][0]
    assert post["body"] == {"target_queue": f"{BASE}/api/v1/queues/12"}


def test_copy_annotation_surfaces_the_new_annotation_id(monkeypatch):
    """The API returns only a URL; a caller needs the bare id for every follow-up call."""
    _, emitted = run_handler(
        monkeypatch, "rossum_copy_annotation",
        {"annotation_id": 55, "target_queue": 12, "target_status": "importing"},
        _copy_responder,
    )
    out = emitted_payload(emitted)
    assert out["annotation_id"] == 77
    assert out["copy"]["annotation"] == f"{BASE}/api/v1/annotations/77"


def test_copy_annotation_warns_on_cross_queue_copy_that_keeps_the_source_schema(monkeypatch):
    """Only target_status='importing' retargets the schema. Any other status leaves the
    copy on the SOURCE schema — harmless within one queue, a broken hybrid across queues."""
    _, emitted = run_handler(
        monkeypatch, "rossum_copy_annotation",
        {"annotation_id": 55, "target_queue": 12, "target_status": "to_review"},
        _copy_from_queue(7),
    )
    out = emitted_payload(emitted)
    assert "schema" in out["warning"].lower()
    assert "importing" in out["warning"]


def test_copy_annotation_does_not_warn_for_a_same_queue_copy(monkeypatch):
    """target_queue is mandatory, so the ordinary park-a-copy pattern passes the SOURCE
    queue explicitly. That is not a cross-queue copy and must not warn."""
    _, emitted = run_handler(
        monkeypatch, "rossum_copy_annotation",
        {"annotation_id": 55, "target_queue": 7, "target_status": "to_review"},
        _copy_from_queue(7),
    )
    assert "warning" not in emitted_payload(emitted)


def test_copy_annotation_names_the_defaulted_status_in_the_warning(monkeypatch):
    """Omitted target_status defaults to 'to_review' API-side — so the omitted case IS the
    broken-hybrid case. The message must not render a bare None."""
    _, emitted = run_handler(
        monkeypatch, "rossum_copy_annotation",
        {"annotation_id": 55, "target_queue": 12}, _copy_from_queue(7),
    )
    warning = emitted_payload(emitted)["warning"]
    assert "None" not in warning
    assert "to_review" in warning


def test_copy_annotation_does_not_warn_when_importing_retargets_the_schema(monkeypatch):
    _, emitted = run_handler(
        monkeypatch, "rossum_copy_annotation",
        {"annotation_id": 55, "target_queue": 12, "target_status": "importing"},
        _copy_responder,
    )
    assert "warning" not in emitted_payload(emitted)


def test_copy_annotation_skips_the_source_read_when_no_warning_is_possible(monkeypatch):
    """target_status='importing' can never warn, so do not spend a round-trip on it."""
    fake, _ = run_handler(
        monkeypatch, "rossum_copy_annotation",
        {"annotation_id": 55, "target_queue": 12, "target_status": "importing"},
        _copy_responder,
    )
    assert [c["method"] for c in fake.calls] == ["POST"]


def test_copy_annotation_still_copies_when_the_source_queue_cannot_be_read(monkeypatch):
    """The warning is advisory — a failed pre-read must not block the copy itself."""
    def responder(url, method, body):
        return None if method == "GET" else {"annotation": f"{BASE}/api/v1/annotations/77"}

    fake, emitted = run_handler(
        monkeypatch, "rossum_copy_annotation",
        {"annotation_id": 55, "target_queue": 12, "target_status": "to_review"}, responder)
    assert [c["method"] for c in fake.calls] == ["GET", "POST"]
    assert emitted_payload(emitted)["annotation_id"] == 77


def test_copy_annotation_requires_target_queue():
    """Pinned against the schema, since the API rejects a copy without it."""
    schema = server.TOOLS["rossum_copy_annotation"]["inputSchema"]
    assert set(schema["required"]) == {"annotation_id", "target_queue"}


def test_copy_annotation_warns_on_cross_queue_copy_that_keeps_the_source_schema(monkeypatch):
    """Only target_status='importing' retargets the schema. Any other status leaves the
    copy on the SOURCE schema — harmless within one queue, a broken hybrid across queues."""
    _, emitted = run_handler(
        monkeypatch, "rossum_copy_annotation",
        {"annotation_id": 55, "target_queue": 12, "target_status": "to_review"},
        _copy_responder,
    )
    out = emitted_payload(emitted)
    assert "schema" in out["warning"].lower()
    assert "importing" in out["warning"]


def test_copy_annotation_does_not_warn_when_importing_retargets_the_schema(monkeypatch):
    _, emitted = run_handler(
        monkeypatch, "rossum_copy_annotation",
        {"annotation_id": 55, "target_queue": 12, "target_status": "importing"},
        _copy_responder,
    )
    assert "warning" not in emitted_payload(emitted)




# --- regression tests for defects found by live review of the first cut ---

def test_code_integrity_tolerates_the_api_stripping_surrounding_whitespace(monkeypatch, tmp_path):
    """The Rossum API .strip()s hook code. Comparing raw bytes marks every POSIX-conformant
    source file (trailing newline) as a failed write. Compare on stripped text instead."""
    path = tmp_path / "hook.py"
    path.write_text("\n" + CODE + "\n\n  ", encoding="utf-8")

    _, emitted = run_handler(
        monkeypatch, "rossum_patch_hook", {"hook_id": 9, "code_file_path": str(path)},
        lambda url, method, body: {"id": 9, "config": {
            "code": ((body or {}).get("config") or {}).get("code", "").strip()}},
    )
    assert emitted[-1]["result"].get("isError") is not True
    integrity = emitted_payload(emitted)["code_integrity"]
    assert integrity["verified"] is True
    assert integrity["landed_sha256"] == hashlib.sha256(
        (("\n" + CODE + "\n\n  ").strip()).encode("utf-8")).hexdigest()


def test_code_integrity_still_flags_a_genuine_corruption(monkeypatch, tmp_path):
    _, emitted = run_handler(
        monkeypatch, "rossum_patch_hook", {"hook_id": 9, "code_file_path": _code_file(tmp_path)},
        _hook_echo(landed_code="def rossum_hook_request_handler(payload):\n    pass\n"),
    )
    assert emitted[-1]["result"].get("isError") is True
    assert emitted_payload(emitted)["code_integrity"]["verified"] is False


def test_create_hook_mismatch_is_not_an_error_and_names_the_created_hook(monkeypatch, tmp_path):
    """create is NOT idempotent: reporting isError on a hook that WAS created makes a model
    retry and mint duplicates. Report the id and say not to retry instead."""
    _, emitted = run_handler(
        monkeypatch, "rossum_create_hook",
        {"name": "H", "type": "function", "events": ["annotation_content.export"],
         "config": {"runtime": "python3.12"}, "code_file_path": _code_file(tmp_path)},
        _hook_echo(landed_code="something else entirely"),
    )
    assert emitted[-1]["result"].get("isError") is not True
    integrity = emitted_payload(emitted)["code_integrity"]
    assert integrity["verified"] is False
    assert "9" in integrity["note"] and "retry" in integrity["note"].lower()


@pytest.mark.parametrize("tool,args", [
    ("rossum_patch_hook", {"hook_id": 9, "code_file_path": "/nonexistent/dir/hook.py"}),
    ("rossum_create_hook", {"name": "H", "type": "function",
                            "events": ["annotation_content.export"],
                            "code_file_path": "/nonexistent/dir/hook.py"}),
    ("rossum_test_hook", {"hook_id": 9, "event": "annotation_content", "action": "export",
                          "annotation_id": 55, "code_file_path": "/nonexistent/dir/hook.py"}),
])
def test_hook_handlers_check_connection_before_reading_files(monkeypatch, tool, args):
    """Aligned with the schema handlers (#139): disconnected + a bad file path must report
    'not connected' (rossum_set_token guidance), not 'file not found'. The connection is
    the precondition for the whole call; local-file errors come second."""
    monkeypatch.setattr(server, "_cached_base_url", None)
    monkeypatch.setattr(server, "_cached_token", None)
    monkeypatch.setattr(server, "_token_validated", False)
    monkeypatch.setattr(server, "_http_request",
                        lambda *a, **k: pytest.fail("network before connection check"))
    emitted = []
    monkeypatch.setattr(server, "write_message", lambda msg: emitted.append(msg))
    server.HANDLERS[tool](1, args)
    res = emitted[-1]["result"]
    assert res.get("isError") is True
    assert "rossum_set_token" in res["content"][0]["text"]
    assert "not found" not in res["content"][0]["text"].lower()


# --- hook settings: file-path input + landed-settings integrity readback ---
# MDH matching and Request Processor configs live in hook.settings and the largest run to
# tens of thousands of tokens. The settings may come from a local file: the object itself,
# a rossum_get_hook out_file_path dump, or a prd2 hook.json (both whole-hook wrappers).

SETTINGS = {"configurations": [{"source": {"queries": [{"$match": {"vat": "{sender_vat}"}}]}}],
            "threshold": 0.8}


def _settings_file(tmp_path, doc, name="settings.json"):
    p = tmp_path / name
    p.write_text(json.dumps(doc) if not isinstance(doc, str) else doc, encoding="utf-8")
    return str(p)


def _hook_obj(settings=SETTINGS, **over):
    obj = {"id": 9, "type": "function", "name": "H", "url": f"{BASE}/api/v1/hooks/9",
           "events": ["annotation_content.user_update"], "queues": [f"{BASE}/api/v1/queues/7"],
           "active": True, "settings": settings,
           "config": {"runtime": "python3.12", "code": CODE}, "modified_at": "2026-01-01T00:00:00Z"}
    obj.update(over)
    return obj


def _settings_echo(landed_settings=None):
    """Responder: POST/PATCH return a hook whose settings echo what was sent unless
    `landed_settings` forces another value (simulating a write that did not land)."""
    def responder(url, method, body):
        sent = (body or {}).get("settings")
        return _hook_obj(settings=landed_settings if landed_settings is not None else sent)
    return responder


@pytest.mark.parametrize("doc", [SETTINGS, _hook_obj()], ids=["bare-object", "whole-hook"])
def test_patch_hook_reads_settings_from_file_in_either_shape(monkeypatch, tmp_path, doc):
    fake, _ = run_handler(monkeypatch, "rossum_patch_hook",
                          {"hook_id": 9, "settings_file_path": _settings_file(tmp_path, doc)},
                          _settings_echo())
    assert fake.calls[0]["method"] == "PATCH"
    assert fake.calls[0]["url"].endswith("/api/v1/hooks/9")
    assert fake.calls[0]["body"] == {"settings": SETTINGS}, "only settings is sent from the file"


def test_create_hook_reads_settings_from_file(monkeypatch, tmp_path):
    fake, _ = run_handler(
        monkeypatch, "rossum_create_hook",
        {"name": "H", "type": "webhook", "events": ["invocation.manual"],
         "config": {"url": "https://example.com/wh"},
         "settings_file_path": _settings_file(tmp_path, _hook_obj())},
        _settings_echo(),
    )
    assert fake.calls[0]["method"] == "POST"
    assert fake.calls[0]["body"]["settings"] == SETTINGS
    assert fake.calls[0]["body"]["config"] == {"url": "https://example.com/wh"}, \
        "the file's config must NOT leak into the request"


def test_inline_settings_still_pass_through_unchanged(monkeypatch):
    fake, _ = run_handler(monkeypatch, "rossum_patch_hook",
                          {"hook_id": 9, "settings": {"a": 1}, "active": False}, _settings_echo())
    assert fake.calls[0]["body"] == {"active": False, "settings": {"a": 1}}


def test_inline_empty_settings_is_the_explicit_wipe_and_is_sent(monkeypatch):
    fake, _ = run_handler(monkeypatch, "rossum_patch_hook",
                          {"hook_id": 9, "settings": {}}, _settings_echo())
    assert fake.calls[0]["body"] == {"settings": {}}


@pytest.mark.parametrize("tool,extra", [
    ("rossum_patch_hook", {"hook_id": 9}),
    ("rossum_create_hook", {"name": "H", "type": "webhook", "events": ["invocation.manual"],
                            "config": {"url": "https://example.com/wh"}}),
])
def test_settings_file_path_errors_before_any_call(monkeypatch, tmp_path, tool, extra):
    def check(args, fragment):
        fake, emitted = run_handler(monkeypatch, tool, {**extra, **args},
                                    lambda url, method, body: pytest.fail("HTTP call made"))
        assert fake.calls == []
        assert emitted[-1]["result"].get("isError") is True
        assert fragment in emitted[-1]["result"]["content"][0]["text"]

    check({"settings": SETTINGS, "settings_file_path": "x.json"}, "not both")
    check({"settings": None}, "settings: null")
    check({"settings_file_path": str(tmp_path / "nope.json")}, "File not found")
    check({"settings_file_path": _settings_file(tmp_path, {})}, "WIPES")
    check({"settings_file_path": _settings_file(tmp_path, {"settings": {"a": 1}})}, "cannot be told apart")
    check({"settings_file_path": _settings_file(tmp_path, [1, 2])}, "must contain a JSON object")
    # settings: null alongside a settings_file_path is "both given", not the null-specific
    # case — the mutual-exclusion guard must run first or the file is silently never read.
    check({"settings": None, "settings_file_path": _settings_file(tmp_path, SETTINGS)}, "not both")


def test_settings_null_only_message_is_honest_for_create_too(monkeypatch):
    """The null-specific message used to say 'omitting settings leaves the hook's settings
    unchanged' — true for patch, but _resolve_hook_settings also serves rossum_create_hook,
    where there is nothing to leave unchanged. The message must not assert that either way."""
    _, emitted = run_handler(
        monkeypatch, "rossum_create_hook",
        {"name": "H", "type": "webhook", "events": ["invocation.manual"],
         "config": {"url": "https://example.com/wh"}, "settings": None},
        lambda url, method, body: pytest.fail("HTTP call made"),
    )
    assert emitted[-1]["result"].get("isError") is True
    text = emitted[-1]["result"]["content"][0]["text"]
    assert "settings: null" in text
    assert "unchanged" not in text


def test_settings_file_path_is_declared_on_patch_and_create_only():
    for tool in ("rossum_patch_hook", "rossum_create_hook"):
        props = server.TOOLS[tool]["inputSchema"]["properties"]
        assert "settings_file_path" in props and props["settings_file_path"]["type"] == "string"
    assert "settings_file_path" not in server.TOOLS["rossum_test_hook"]["inputSchema"]["properties"]


def test_create_hook_supplies_a_runtime_for_a_function_hook(monkeypatch, tmp_path):
    """code_file_path with no config is schema-valid; without runtime the API 400s."""
    fake, _ = run_handler(
        monkeypatch, "rossum_create_hook",
        {"name": "H", "type": "function", "events": ["annotation_content.export"],
         "code_file_path": _code_file(tmp_path)},
        _hook_echo(),
    )
    assert fake.calls[0]["body"]["config"] == {"runtime": "python3.12", "code": CODE}


def test_create_hook_does_not_override_an_explicit_runtime(monkeypatch, tmp_path):
    fake, _ = run_handler(
        monkeypatch, "rossum_create_hook",
        {"name": "H", "type": "function", "events": ["annotation_content.export"],
         "config": {"runtime": "python3.8"}, "code_file_path": _code_file(tmp_path)},
        _hook_echo(),
    )
    assert fake.calls[0]["body"]["config"]["runtime"] == "python3.8"


def test_create_hook_does_not_invent_a_runtime_for_a_webhook(monkeypatch):
    fake, _ = run_handler(
        monkeypatch, "rossum_create_hook",
        {"name": "H", "type": "webhook", "events": ["annotation_content.export"],
         "config": {"url": "https://example.com/h"}},
        _hook_echo(),
    )
    assert "runtime" not in fake.calls[0]["body"]["config"]


def test_test_hook_fills_the_runtime_from_the_hook_under_test(monkeypatch, tmp_path):
    """POST /hooks/{id}/test requires config.runtime whenever config is sent. The server
    knows the hook id, so it must not make the caller supply it."""
    def responder(url, method, body):
        if url.endswith("/hooks/9"):
            return {"id": 9, "config": {"runtime": "python3.12", "code": "old"}}
        if url.endswith("/generate_payload"):
            return {"payload": 1}
        return {"result": "ok"}

    fake, _ = run_handler(
        monkeypatch, "rossum_test_hook",
        {"hook_id": 9, "event": "annotation_content", "action": "export",
         "annotation_id": 55, "code_file_path": _code_file(tmp_path)},
        responder,
    )
    test_call = [c for c in fake.calls if c["url"].endswith("/test")][0]
    assert test_call["body"]["config"] == {"runtime": "python3.12", "code": CODE}


def test_patch_hook_settings_write_strips_echo_and_reports_integrity(monkeypatch, tmp_path):
    _, emitted = run_handler(monkeypatch, "rossum_patch_hook",
                             {"hook_id": 9, "settings_file_path": _settings_file(tmp_path, SETTINGS)},
                             _settings_echo())
    out = emitted_payload(emitted)
    assert set(out) == {"hook", "settings_integrity"}
    assert "settings" not in out["hook"], "the echo would defeat the file path"
    assert out["hook"]["id"] == 9 and out["hook"]["config"]["code"] == CODE
    si = out["settings_integrity"]
    assert si["verified"] is True
    assert si["sent_sha256"] == si["landed_sha256"] == server._canonical_sha256(SETTINGS)
    assert si["sent_keys"] == si["landed_keys"] == 2
    assert "intact" in si["note"]
    assert "injected_defaults" not in si and "ignored_keys" not in si
    assert emitted[-1]["result"].get("isError") is not True


def test_settings_integrity_is_structural_not_bytewise(monkeypatch, tmp_path):
    """The API stores settings as jsonb and returns keys reordered (length, then bytes).
    Same object, different key order, must verify."""
    reordered = {"threshold": 0.8, "configurations": SETTINGS["configurations"]}
    _, emitted = run_handler(monkeypatch, "rossum_patch_hook",
                             {"hook_id": 9, "settings_file_path": _settings_file(tmp_path, SETTINGS)},
                             _settings_echo(landed_settings=reordered))
    assert emitted_payload(emitted)["settings_integrity"]["verified"] is True


def test_settings_integrity_reports_dropped_and_changed_without_error(monkeypatch, tmp_path):
    landed = {"threshold": 0.9}     # 'configurations' gone, threshold altered
    _, emitted = run_handler(monkeypatch, "rossum_patch_hook",
                             {"hook_id": 9, "settings_file_path": _settings_file(tmp_path, SETTINGS)},
                             _settings_echo(landed_settings=landed))
    assert emitted[-1]["result"].get("isError") is not True, "the write landed; a retry lands the same"
    si = emitted_payload(emitted)["settings_integrity"]
    assert si["verified"] is False
    assert si["dropped"] == ["settings.configurations"]
    assert si["changed"] == [{"path": "settings.threshold", "sent": 0.8, "landed": 0.9}]
    assert "do NOT retry" in si["note"]


def test_settings_integrity_flags_injected_defaults_as_unexpected_for_settings(monkeypatch, tmp_path):
    """Unlike schema content, hook settings is measured to be stored verbatim — an extra
    key coming back that was never sent is a signal the API started normalising, not
    routine noise, even though it does not fail `verified` (see _json_integrity)."""
    landed = dict(SETTINGS, extra_key_the_api_added="surprise")
    _, emitted = run_handler(monkeypatch, "rossum_patch_hook",
                             {"hook_id": 9, "settings_file_path": _settings_file(tmp_path, SETTINGS)},
                             _settings_echo(landed_settings=landed))
    si = emitted_payload(emitted)["settings_integrity"]
    assert si["verified"] is True
    assert si["injected_defaults"] == {"extra_key_the_api_added": 1}
    assert "NOT expected" in si["note"]


def test_settings_integrity_when_response_has_no_settings(monkeypatch, tmp_path):
    _, emitted = run_handler(monkeypatch, "rossum_patch_hook",
                             {"hook_id": 9, "settings_file_path": _settings_file(tmp_path, SETTINGS)},
                             lambda url, method, body: {"id": 9, "name": "H"})
    si = emitted_payload(emitted)["settings_integrity"]
    assert si["verified"] is False and si["landed_sha256"] is None and si["landed_keys"] is None
    assert "rossum_get_hook" in si["note"]
    # This branch has nothing to structurally compare (no settings object came back at
    # all) — the note must not point at 'dropped'/'changed' (those never ran) or assert
    # the write landed; it must say only that what landed could not be checked.
    assert "dropped" not in si["note"] and "'changed'" not in si["note"]
    assert "WAS updated" not in si["note"] and "WAS created" not in si["note"]


def test_settings_integrity_lists_ignored_keys_and_flags_foreign_file_id(monkeypatch, tmp_path):
    foreign = _hook_obj(id=123, name="Other hook")
    _, emitted = run_handler(monkeypatch, "rossum_patch_hook",
                             {"hook_id": 9, "settings_file_path": _settings_file(tmp_path, foreign)},
                             _settings_echo())
    si = emitted_payload(emitted)["settings_integrity"]
    assert si["verified"] is True
    assert si["ignored_keys"] == [k for k in foreign if k != "settings"]
    assert si["file_id"] == 123
    assert "123" in si["note"] and "different hook" in si["note"]


def test_settings_integrity_survives_a_non_dict_inline_settings(monkeypatch):
    """Tool-argument validation only checks required/unknown keys, never types (see
    _reject_secret_values), so `settings: 5` reaches the handler same as any other value.
    _json_integrity degrades gracefully for a non-dict `sent`; sent_keys must too instead
    of `len(5)` raising and turning this into a JSON-RPC -32603 Internal error."""
    _, emitted = run_handler(monkeypatch, "rossum_patch_hook",
                             {"hook_id": 9, "settings": 5},
                             _settings_echo(landed_settings=SETTINGS))
    si = emitted_payload(emitted)["settings_integrity"]
    assert si["sent_keys"] is None
    assert si["verified"] is False


def test_create_hook_settings_mismatch_is_not_an_error_and_names_the_hook(monkeypatch, tmp_path):
    _, emitted = run_handler(
        monkeypatch, "rossum_create_hook",
        {"name": "H", "type": "webhook", "events": ["invocation.manual"],
         "config": {"url": "https://example.com/wh"},
         "settings_file_path": _settings_file(tmp_path, SETTINGS)},
        _settings_echo(landed_settings={"threshold": 0.8}),
    )
    assert emitted[-1]["result"].get("isError") is not True
    si = emitted_payload(emitted)["settings_integrity"]
    assert si["verified"] is False
    assert "9" in si["note"] and "retry" in si["note"].lower()
    assert "file_id" not in si, "a create from another hook's file is a legitimate clone"


def test_create_hook_from_foreign_file_does_not_flag_file_id(monkeypatch, tmp_path):
    _, emitted = run_handler(
        monkeypatch, "rossum_create_hook",
        {"name": "H", "type": "webhook", "events": ["invocation.manual"],
         "config": {"url": "https://example.com/wh"},
         "settings_file_path": _settings_file(tmp_path, _hook_obj(id=123))},
        _settings_echo(),
    )
    si = emitted_payload(emitted)["settings_integrity"]
    assert si["verified"] is True and "file_id" not in si


def test_hook_write_with_code_and_settings_reports_both_blocks(monkeypatch, tmp_path):
    _, emitted = run_handler(
        monkeypatch, "rossum_patch_hook",
        {"hook_id": 9, "code_file_path": _code_file(tmp_path),
         "settings_file_path": _settings_file(tmp_path, SETTINGS)},
        lambda url, method, body: _hook_obj(settings=body["settings"],
                                            config={"runtime": "python3.12", "code": body["config"]["code"]}),
    )
    out = emitted_payload(emitted)
    assert set(out) == {"hook", "code_integrity", "settings_integrity"}
    assert out["code_integrity"]["verified"] is True and out["settings_integrity"]["verified"] is True
    assert "settings" not in out["hook"]


def test_hook_write_with_code_only_keeps_settings_in_the_echo(monkeypatch, tmp_path):
    """Stripping is licensed by the readback; a write that did not carry settings has none."""
    _, emitted = run_handler(monkeypatch, "rossum_patch_hook",
                             {"hook_id": 9, "code_file_path": _code_file(tmp_path)},
                             lambda url, method, body: _hook_obj(config={"runtime": "python3.12",
                                                                         "code": body["config"]["code"]}))
    out = emitted_payload(emitted)
    assert set(out) == {"hook", "code_integrity"}
    assert out["hook"]["settings"] == SETTINGS


def test_code_mismatch_on_patch_stays_an_error_even_with_settings(monkeypatch, tmp_path):
    _, emitted = run_handler(
        monkeypatch, "rossum_patch_hook",
        {"hook_id": 9, "code_file_path": _code_file(tmp_path),
         "settings_file_path": _settings_file(tmp_path, SETTINGS)},
        lambda url, method, body: _hook_obj(settings=body["settings"],
                                            config={"runtime": "python3.12", "code": "corrupted"}),
    )
    assert emitted[-1]["result"].get("isError") is True
    out = emitted_payload(emitted)
    assert out["code_integrity"]["verified"] is False and out["settings_integrity"]["verified"] is True


def test_patch_annotation_explicit_null_merge_does_not_replace(monkeypatch):
    """`arguments.get("merge", True)` only defaults on an ABSENT key — an explicit null is
    falsy and silently took the destructive replace branch."""
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_annotation",
        {"annotation_id": 55, "metadata": {"probe": True}, "merge": None},
        _annotation_with_metadata({"idem": {"sent": True}}),
    )
    assert _patched_body(fake)["metadata"] == {"idem": {"sent": True}, "probe": True}


def test_patch_annotation_null_metadata_does_not_crash(monkeypatch):
    """merged.update(None) raised TypeError and surfaced as JSON-RPC -32603. Let the value
    through so the API's own clear 'may not be null' error reaches the caller."""
    fake, emitted = run_handler(
        monkeypatch, "rossum_patch_annotation",
        {"annotation_id": 55, "metadata": None},
        _annotation_with_metadata({"idem": {"sent": True}}),
    )
    assert emitted, "handler must emit something rather than raising"
    assert _patched_body(fake)["metadata"] is None


# --- schema content: file-path I/O ---
# 87% of real schemas exceed 1,000 lines; the datapoint tree cannot cross a tool call
# intact in either direction. rossum_get_schema can write the object to a file and
# return an envelope; validate/patch can read content back from that file.

SCHEMA_CONTENT = [{"category": "section", "id": "s", "label": "S", "children": [
    {"category": "datapoint", "id": "f", "label": "F", "type": "string"}]}]


def _schema_obj(content=SCHEMA_CONTENT, **over):
    obj = {"id": 4, "name": "S", "queues": [f"{BASE}/api/v1/queues/7", f"{BASE}/api/v1/queues/8"],
           "url": f"{BASE}/api/v1/schemas/4", "content": content, "metadata": {},
           "modified_by": None, "modified_at": "2026-01-01T00:00:00.000000Z"}
    obj.update(over)
    return obj


def test_get_schema_without_out_file_is_unchanged(monkeypatch):
    _, emitted = run_handler(monkeypatch, "rossum_get_schema", {"schema_id": 4},
                             lambda url, method, body: _schema_obj())
    assert emitted_payload(emitted) == _schema_obj()


def test_get_schema_out_file_writes_object_and_returns_envelope(monkeypatch, tmp_path):
    path = str(tmp_path / "nested" / "schema.json")
    fake, emitted = run_handler(monkeypatch, "rossum_get_schema",
                                {"schema_id": 4, "out_file_path": path},
                                lambda url, method, body: _schema_obj())
    assert fake.calls[0]["url"].endswith("/api/v1/schemas/4")
    on_disk = json.loads(open(path, encoding="utf-8").read())
    assert on_disk == _schema_obj()
    assert list(on_disk) == ["id", "name", "queues", "url", "content", "metadata", "modified_by", "modified_at"]
    out = emitted_payload(emitted)
    assert "content" not in out, "the whole point is not to return the tree"
    assert out == {
        "id": 4, "name": "S", "queue_ids": [7, 8], "modified_at": "2026-01-01T00:00:00.000000Z",
        "sections": 1, "datapoints": 1, "written_to": path,
        "characters": len(open(path, encoding="utf-8").read()),
        "content_sha256": server._canonical_sha256(SCHEMA_CONTENT),
    }


def test_get_schema_out_file_refuses_to_clobber_a_differing_file(monkeypatch, tmp_path):
    path = tmp_path / "schema.json"
    path.write_text('{"edited": true}', encoding="utf-8")
    _, emitted = run_handler(monkeypatch, "rossum_get_schema",
                             {"schema_id": 4, "out_file_path": str(path)},
                             lambda url, method, body: _schema_obj())
    assert emitted[-1]["result"].get("isError") is True
    assert "Refusing to overwrite" in emitted[-1]["result"]["content"][0]["text"]
    assert path.read_text(encoding="utf-8") == '{"edited": true}'


def test_get_schema_out_file_write_failure_does_not_fall_back_to_inline(monkeypatch, tmp_path):
    (tmp_path / "isafile").write_text("x", encoding="utf-8")
    path = str(tmp_path / "isafile" / "schema.json")     # parent is a file -> OSError
    _, emitted = run_handler(monkeypatch, "rossum_get_schema",
                             {"schema_id": 4, "out_file_path": path},
                             lambda url, method, body: _schema_obj())
    assert emitted[-1]["result"].get("isError") is True
    assert '"content"' not in emitted[-1]["result"]["content"][0]["text"]


def test_get_schema_stays_read_only():
    assert server.TOOLS["rossum_get_schema"]["annotations"]["readOnlyHint"] is True
    assert "out_file_path" in server.TOOLS["rossum_get_schema"]["inputSchema"]["properties"]


def _content_file(tmp_path, doc, name="schema.json"):
    p = tmp_path / name
    p.write_text(json.dumps(doc) if not isinstance(doc, str) else doc, encoding="utf-8")
    return str(p)


@pytest.mark.parametrize("doc", [SCHEMA_CONTENT, _schema_obj()], ids=["bare-array", "whole-object"])
def test_validate_schema_reads_content_from_file_in_either_shape(monkeypatch, tmp_path, doc):
    fake, emitted = run_handler(
        monkeypatch, "rossum_validate_schema",
        {"content_file_path": _content_file(tmp_path, doc), "schema_id": 4},
        lambda url, method, body: {},
    )
    assert fake.calls[0]["body"] == {"content": SCHEMA_CONTENT, "id": 4}
    out = emitted_payload(emitted)
    assert out["valid"] is True and out["source"] == "file" and out["datapoints"] == 1


def test_validate_schema_whole_object_file_reports_ignored_keys(monkeypatch, tmp_path):
    _, emitted = run_handler(
        monkeypatch, "rossum_validate_schema",
        {"content_file_path": _content_file(tmp_path, _schema_obj()), "schema_id": 4},
        lambda url, method, body: {},
    )
    out = emitted_payload(emitted)
    assert out["ignored_keys"] == ["id", "name", "queues", "url", "metadata", "modified_by", "modified_at"]


def test_validate_schema_does_not_infer_schema_id_from_the_file(monkeypatch, tmp_path):
    fake, _ = run_handler(
        monkeypatch, "rossum_validate_schema",
        {"content_file_path": _content_file(tmp_path, _schema_obj(id=999))},
        lambda url, method, body: {},
    )
    assert "id" not in fake.calls[0]["body"], "a prd2 file's id belongs to ITS environment"


@pytest.mark.parametrize("args", [
    {},                                                    # neither
    {"content": SCHEMA_CONTENT, "content_file_path": "x"},  # both
], ids=["neither", "both"])
def test_validate_schema_requires_exactly_one_content_source(monkeypatch, args):
    fake, emitted = run_handler(monkeypatch, "rossum_validate_schema", {**args, "schema_id": 4},
                                lambda url, method, body: {})
    assert emitted[-1]["result"].get("isError") is True
    assert fake.calls == [], "argument errors must be raised before any HTTP call"


@pytest.mark.parametrize("tool,extra", [
    ("rossum_validate_schema", {}),
    ("rossum_patch_schema", {"schema_id": 4}),
])
def test_content_file_path_errors_before_any_call(monkeypatch, tmp_path, tool, extra):
    for doc in ({"id": 1}, '{"content": [', "[]"):
        fake, emitted = run_handler(monkeypatch, tool,
                                    {**extra, "content_file_path": _content_file(tmp_path, doc)},
                                    lambda url, method, body: {})
        assert emitted[-1]["result"].get("isError") is True, doc
        assert fake.calls == [], doc
    fake, emitted = run_handler(monkeypatch, tool,
                                {**extra, "content_file_path": str(tmp_path / "nope.json")},
                                lambda url, method, body: {})
    assert emitted[-1]["result"].get("isError") is True and fake.calls == []


def test_empty_content_from_file_is_refused_but_inline_is_allowed(monkeypatch, tmp_path):
    fake, emitted = run_handler(monkeypatch, "rossum_validate_schema",
                                {"content_file_path": _content_file(tmp_path, [])},
                                lambda url, method, body: {})
    assert emitted[-1]["result"].get("isError") is True
    assert "content: []" in emitted[-1]["result"]["content"][0]["text"]
    assert fake.calls == []
    fake, _ = run_handler(monkeypatch, "rossum_validate_schema", {"content": []},
                          lambda url, method, body: {})
    assert fake.calls[0]["body"] == {"content": []}, "inline [] is the deliberate escape hatch"


def _schema_echo(landed=None, **over):
    """Responder: PATCH returns the schema with content echoing what was sent, unless
    `landed` forces a different tree (to simulate the API normalising or dropping keys)."""
    def responder(url, method, body):
        sent = (body or {}).get("content")
        return _schema_obj(content=landed if landed is not None else sent, **over)
    return responder


def _landed_with_defaults(content):
    """What the API really hands back for SCHEMA_CONTENT: the same tree plus injected defaults."""
    landed = copy.deepcopy(content)
    landed[0]["icon"] = None
    landed[0]["children"][0] = {"rir_field_names": [], "default_value": None, **landed[0]["children"][0]}
    return landed


def test_patch_schema_reads_content_from_file_and_strips_content_from_echo(monkeypatch, tmp_path):
    fake, emitted = run_handler(
        monkeypatch, "rossum_patch_schema",
        {"schema_id": 4, "content_file_path": _content_file(tmp_path, SCHEMA_CONTENT)},
        _schema_echo(),
    )
    assert fake.calls[0]["method"] == "PATCH"
    assert fake.calls[0]["body"] == {"content": SCHEMA_CONTENT}
    out = emitted_payload(emitted)
    assert "content" not in out["schema"]
    assert out["schema"]["id"] == 4
    ci = out["content_integrity"]
    assert ci["verified"] is True
    assert ci["sent_sha256"] == ci["landed_sha256"] == server._canonical_sha256(SCHEMA_CONTENT)
    assert ci["sent_datapoints"] == ci["landed_datapoints"] == 1
    assert "injected_defaults" not in ci and "dropped" not in ci and "ignored_keys" not in ci


def test_patch_schema_whole_object_file_sends_content_only_and_reports_ignored_keys(monkeypatch, tmp_path):
    fake, emitted = run_handler(
        monkeypatch, "rossum_patch_schema",
        {"schema_id": 4, "content_file_path": _content_file(tmp_path, _schema_obj(name="EDITED IN FILE"))},
        _schema_echo(),
    )
    assert fake.calls[0]["body"] == {"content": SCHEMA_CONTENT}, "name/metadata from the file are NOT sent"
    ci = emitted_payload(emitted)["content_integrity"]
    assert ci["ignored_keys"] == ["id", "name", "queues", "url", "metadata", "modified_by", "modified_at"]


def test_patch_schema_inline_name_travels_alongside_file_content(monkeypatch, tmp_path):
    fake, _ = run_handler(
        monkeypatch, "rossum_patch_schema",
        {"schema_id": 4, "name": "New", "content_file_path": _content_file(tmp_path, SCHEMA_CONTENT)},
        _schema_echo(),
    )
    assert fake.calls[0]["body"] == {"name": "New", "content": SCHEMA_CONTENT}


def test_patch_schema_injected_defaults_verify_with_a_note(monkeypatch, tmp_path):
    _, emitted = run_handler(
        monkeypatch, "rossum_patch_schema",
        {"schema_id": 4, "content_file_path": _content_file(tmp_path, SCHEMA_CONTENT)},
        _schema_echo(landed=_landed_with_defaults(SCHEMA_CONTENT)),
    )
    ci = emitted_payload(emitted)["content_integrity"]
    assert ci["verified"] is True
    assert ci["injected_defaults"] == {"icon": 1, "rir_field_names": 1, "default_value": 1}
    assert "normal" in ci["note"]
    assert emitted[-1]["result"].get("isError") is not True


def test_patch_schema_dropped_key_is_loud_but_not_an_error(monkeypatch, tmp_path):
    sent = copy.deepcopy(SCHEMA_CONTENT)
    sent[0]["children"][0]["hiden"] = True                     # typo the API will discard
    _, emitted = run_handler(
        monkeypatch, "rossum_patch_schema",
        {"schema_id": 4, "content_file_path": _content_file(tmp_path, sent)},
        _schema_echo(landed=_landed_with_defaults(SCHEMA_CONTENT)),
    )
    assert emitted[-1]["result"].get("isError") is not True, "the write landed; a retry would not help"
    ci = emitted_payload(emitted)["content_integrity"]
    assert ci["verified"] is False
    assert ci["dropped"] == ["content[0].children[0].hiden"]
    assert "do NOT retry" in ci["note"]


def test_patch_schema_inline_content_also_gets_the_readback(monkeypatch):
    _, emitted = run_handler(monkeypatch, "rossum_patch_schema",
                             {"schema_id": 4, "content": SCHEMA_CONTENT}, _schema_echo())
    out = emitted_payload(emitted)
    assert out["content_integrity"]["verified"] is True and "content" not in out["schema"]


def test_patch_schema_without_content_keeps_the_bare_response(monkeypatch):
    _, emitted = run_handler(monkeypatch, "rossum_patch_schema",
                             {"schema_id": 4, "name": "Renamed"}, _schema_echo(name="Renamed"))
    out = emitted_payload(emitted)
    assert "content_integrity" not in out and out["name"] == "Renamed"


def test_patch_schema_response_without_content_list_is_unverified(monkeypatch):
    _, emitted = run_handler(monkeypatch, "rossum_patch_schema",
                             {"schema_id": 4, "content": SCHEMA_CONTENT},
                             lambda url, method, body: {"id": 4, "name": "S"})
    ci = emitted_payload(emitted)["content_integrity"]
    assert ci["verified"] is False and ci["landed_sha256"] is None
    assert ci["sent_datapoints"] == 1
    assert ci["landed_datapoints"] is None
    assert emitted[-1]["result"].get("isError") is not True, "write landed; not an error"


# --- final-review fix wave ---

def test_patch_schema_explicit_null_content_is_refused_not_swallowed(monkeypatch):
    """arguments.get('content') returns None both when content is omitted and when it is
    explicitly null. Before content_file_path existed, an explicit null reached the API
    and got its own clear 400. Now it must not be silently treated as 'no content' —
    especially alongside `name`, where a silent drop would let the rename through while
    the caller never learns their content argument was ignored."""
    fake, emitted = run_handler(monkeypatch, "rossum_patch_schema",
                                {"schema_id": 4, "name": "Renamed", "content": None},
                                _schema_echo())
    assert fake.calls == []
    assert emitted[-1]["result"].get("isError") is True
    assert "null" in emitted[-1]["result"]["content"][0]["text"]


def test_patch_schema_failed_write_fabricates_no_success_payload(monkeypatch):
    # The responder returns None: the real _http_request already emitted its own error
    # (e.g. a non-2xx). The handler must not layer a fabricated success/content_integrity
    # payload on top of that.
    fake, emitted = run_handler(monkeypatch, "rossum_patch_schema",
                                {"schema_id": 4, "content": SCHEMA_CONTENT},
                                lambda url, method, body: None)
    assert fake.calls[0]["url"].endswith("/api/v1/schemas/4")
    assert emitted == []


def test_patch_schema_file_id_mismatch_warns_in_content_integrity(monkeypatch, tmp_path):
    # A file pulled from schema A used to patch schema B: the tree that lands is A's, but
    # verified:true reported nothing wrong. file_id surfaces the mismatch.
    _, emitted = run_handler(
        monkeypatch, "rossum_patch_schema",
        {"schema_id": 4, "content_file_path": _content_file(tmp_path, _schema_obj(id=999))},
        _schema_echo(),
    )
    ci = emitted_payload(emitted)["content_integrity"]
    assert ci["file_id"] == 999
    assert "999" in ci["note"] and "4" in ci["note"]
    assert ci["verified"] is True    # the write landed intact; the warning is separate


def test_patch_schema_file_id_matching_schema_id_has_no_warning(monkeypatch, tmp_path):
    _, emitted = run_handler(
        monkeypatch, "rossum_patch_schema",
        {"schema_id": 4, "content_file_path": _content_file(tmp_path, _schema_obj(id=4))},
        _schema_echo(),
    )
    ci = emitted_payload(emitted)["content_integrity"]
    assert "file_id" not in ci
    assert "note" not in ci


# --- rossum_get_hook out_file_path ---

def test_get_hook_without_out_file_is_unchanged(monkeypatch):
    _, emitted = run_handler(monkeypatch, "rossum_get_hook", {"hook_id": 9},
                             lambda url, method, body: _hook_obj())
    assert emitted_payload(emitted) == _hook_obj()


def test_get_hook_out_file_path_writes_whole_hook_and_returns_envelope(monkeypatch, tmp_path):
    path = str(tmp_path / "hooks" / "h.json")          # parent does not exist yet
    fake, emitted = run_handler(monkeypatch, "rossum_get_hook",
                                {"hook_id": 9, "out_file_path": path},
                                lambda url, method, body: _hook_obj())
    assert fake.calls[0]["url"].endswith("/api/v1/hooks/9")
    text = open(path, encoding="utf-8").read()
    assert json.loads(text) == _hook_obj(), "the WHOLE hook is written, settings and code included"
    assert text == json.dumps(_hook_obj(), indent=2, ensure_ascii=False) + "\n"
    out = emitted_payload(emitted)
    assert out == {
        "id": 9, "name": "H", "type": "function", "active": True,
        "events": ["annotation_content.user_update"], "queue_ids": [7],
        "modified_at": "2026-01-01T00:00:00Z",
        "settings_keys": 2, "settings_sha256": server._canonical_sha256(SETTINGS),
        "code_sha256": CODE_SHA, "code_characters": len(CODE),
        "written_to": path, "characters": len(text),
    }


def test_get_hook_out_file_envelope_omits_code_fields_for_a_webhook(monkeypatch, tmp_path):
    hook = _hook_obj(type="webhook", config={"url": "https://example.com/wh"}, settings={})
    _, emitted = run_handler(monkeypatch, "rossum_get_hook",
                             {"hook_id": 9, "out_file_path": str(tmp_path / "h.json")},
                             lambda url, method, body: hook)
    out = emitted_payload(emitted)
    assert "code_sha256" not in out and "code_characters" not in out
    assert out["settings_keys"] == 0 and out["settings_sha256"] == server._canonical_sha256({})


def test_get_hook_out_file_path_refuses_a_differing_existing_file(monkeypatch, tmp_path):
    path = tmp_path / "h.json"
    path.write_text('{"id": 9, "name": "edited locally"}', encoding="utf-8")
    _, emitted = run_handler(monkeypatch, "rossum_get_hook",
                             {"hook_id": 9, "out_file_path": str(path)},
                             lambda url, method, body: _hook_obj())
    assert emitted[-1]["result"].get("isError") is True
    assert "Refusing to overwrite" in emitted[-1]["result"]["content"][0]["text"]
    assert json.loads(path.read_text(encoding="utf-8")) == {"id": 9, "name": "edited locally"}


def test_get_hook_out_file_path_reports_write_failures(monkeypatch, tmp_path):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    _, emitted = run_handler(monkeypatch, "rossum_get_hook",
                             {"hook_id": 9, "out_file_path": str(blocker / "h.json")},
                             lambda url, method, body: _hook_obj())
    assert emitted[-1]["result"].get("isError") is True
    assert "Could not write" in emitted[-1]["result"]["content"][0]["text"]


def test_get_hook_stays_read_only_with_out_file_path():
    tool = server.TOOLS["rossum_get_hook"]
    assert "out_file_path" in tool["inputSchema"]["properties"]
    assert tool["annotations"] == server._READ_ONLY


# --- rossum_move_annotation ---
# Verified live: a plain move PATCHes queue + schema + status (the API does not retarget
# the schema on this path), keeps content and does not re-evaluate formulas; a re-import
# move adds the Re-extract keys (status importing, rir_poll_id null, messages []).

_MOVE_SOURCE = {
    "id": 77, "status": "to_review",
    "queue": f"{BASE}/api/v1/queues/10", "schema": f"{BASE}/api/v1/schemas/100",
}
_MOVE_TARGET_QUEUE = {
    "id": 20, "url": f"{BASE}/api/v1/queues/20", "schema": f"{BASE}/api/v1/schemas/200",
}


def _run_move(monkeypatch, args, *, source=None, queue=(200, _MOVE_TARGET_QUEUE),
              patch=None):
    """Drive rossum_move_annotation: the annotation read and the PATCH go through
    _http_request (FakeHTTP), the status-aware queue read through _http_request_status.
    `patch` overrides the PATCH response; None from it means the call errored."""
    source = dict(_MOVE_SOURCE, **(source or {}))
    queue_calls = []

    def fake_status(url, *, method="GET", body=None):
        queue_calls.append(url)
        return queue

    def responder(url, method, body):
        if not url.endswith("/annotations/77"):
            return None
        if method == "PATCH":
            if patch is not None:
                return patch(body)
            return {"id": 77, "status": body["status"], "queue": body["queue"],
                    "schema": body["schema"], "modifier": f"{BASE}/api/v1/users/9",
                    "modified_at": "2026-12-17T10:00:00Z"}
        return source

    monkeypatch.setattr(server, "_http_request_status", fake_status)
    fake, emitted = run_handler(monkeypatch, "rossum_move_annotation", args, responder)
    patches = [c for c in fake.calls if c["method"] == "PATCH"]
    return fake, emitted, queue_calls, patches


def _error_text(emitted):
    res = emitted[-1]["result"]
    assert res.get("isError"), res
    return res["content"][0]["text"]


def test_move_annotation_is_a_write_tool():
    assert server.TOOLS["rossum_move_annotation"]["annotations"] == server._WRITE


def test_move_annotation_plain_body_resolves_target_schema(monkeypatch):
    _, emitted, status_calls, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 20})
    assert status_calls == [f"{BASE}/api/v1/queues/20"]            # schema resolved first
    assert [(c["url"], c["body"]) for c in patches] == [(
        f"{BASE}/api/v1/annotations/77",
        {"queue": f"{BASE}/api/v1/queues/20",
         "schema": f"{BASE}/api/v1/schemas/200", "status": "to_review"},
    )]
    out = emitted_payload(emitted)
    assert (out["status"], out["queue_id"], out["schema_id"], out["modifier_id"]) == (
        "to_review", 20, 200, 9)
    assert out["previous"] == {"status": "to_review", "queue_id": 10, "schema_id": 100}
    assert out["reimport"] is False
    assert "did NOT re-evaluate" in out["note"]


def test_move_annotation_plain_honours_target_status(monkeypatch):
    _, _, _, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 20, "target_status": "postponed"})
    assert patches[0]["body"]["status"] == "postponed"


def test_move_annotation_reimport_body(monkeypatch):
    _, emitted, _, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 20, "reimport": True})
    assert patches[0]["body"] == {
        "queue": f"{BASE}/api/v1/queues/20", "schema": f"{BASE}/api/v1/schemas/200",
        "status": "importing", "rir_poll_id": None, "messages": [],
    }
    out = emitted_payload(emitted)
    assert out["reimport"] is True and out["status"] == "importing"
    assert "DISCARDED" in out["note"] and "initialize" in out["note"]


def test_move_annotation_reimport_rejects_target_status(monkeypatch):
    fake, emitted, status_calls, _ = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 20, "reimport": True,
                      "target_status": "to_review"})
    assert fake.calls == [] and status_calls == []
    assert "reimport" in _error_text(emitted)


@pytest.mark.parametrize("ref", [20, "20", f"{BASE}/api/v1/queues/20",
                                 f"{BASE}/api/v1/queues/20/"])
def test_move_annotation_accepts_id_or_url(monkeypatch, ref):
    _, _, status_calls, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": ref})
    assert status_calls == [f"{BASE}/api/v1/queues/20"]
    assert patches[0]["body"]["queue"] == f"{BASE}/api/v1/queues/20"


@pytest.mark.parametrize("ref,fragment", [
    ("https://other.rossum.app/api/v1/queues/20", "another environment"),
    (f"{BASE}/api/v1/schemas/20", "not a queue URL"),
    ("inbox", "neither a queue id"),
    (True, "boolean"),
])
def test_move_annotation_rejects_bad_queue_refs(monkeypatch, ref, fragment):
    fake, emitted, status_calls, _ = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": ref})
    assert fake.calls == [] and status_calls == []      # nothing read, nothing written
    assert fragment in _error_text(emitted)


@pytest.mark.parametrize("status", ["reviewing", "importing", "created", "exporting",
                                    "in_workflow", "deleted"])
def test_move_annotation_refuses_busy_statuses(monkeypatch, status):
    _, emitted, status_calls, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 20,
                      "allow_unusual_status": True},   # the override must not unlock these
        source={"status": status})
    assert patches == [] and status_calls == []
    assert f"'{status}'" in _error_text(emitted)


@pytest.mark.parametrize("status", ["postponed", "failed_import"])
def test_move_annotation_allows_safe_statuses(monkeypatch, status):
    _, emitted, _, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 20}, source={"status": status})
    assert len(patches) == 1
    assert emitted_payload(emitted)["previous"]["status"] == status


@pytest.mark.parametrize("status", ["confirmed", "exported", "failed_export", "rejected"])
def test_move_annotation_unusual_statuses_need_override(monkeypatch, status):
    _, emitted, _, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 20}, source={"status": status})
    assert patches == []
    assert "allow_unusual_status" in _error_text(emitted)

    _, emitted, _, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 20, "allow_unusual_status": True},
        source={"status": status})
    assert len(patches) == 1
    assert emitted_payload(emitted)["previous"]["status"] == status


def test_move_annotation_same_queue_same_schema_is_a_noop(monkeypatch):
    queue = (200, {"url": f"{BASE}/api/v1/queues/10", "schema": f"{BASE}/api/v1/schemas/100"})
    _, emitted, _, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 10}, queue=queue)
    assert patches == []
    assert "nothing to move" in _error_text(emitted)

    _, emitted, _, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 10, "reimport": True}, queue=queue)
    assert patches == []
    assert "mode='reextract'" in _error_text(emitted)


def test_move_annotation_same_queue_realigns_foreign_schema(monkeypatch):
    # e.g. a cross-queue copy left the annotation on its source's schema
    queue = (200, {"url": f"{BASE}/api/v1/queues/10", "schema": f"{BASE}/api/v1/schemas/111"})
    _, _, _, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 10}, queue=queue)
    assert patches[0]["body"]["schema"] == f"{BASE}/api/v1/schemas/111"


def test_move_annotation_invisible_queue_gets_scope_hint(monkeypatch):
    # a queue-scoped token sees an out-of-scope queue as nonexistent
    _, emitted, _, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 20}, queue=(404, {"detail": "x"}))
    assert patches == []
    assert "user.queues" in _error_text(emitted)


def test_move_annotation_queue_read_failure_does_not_patch(monkeypatch):
    _, emitted, _, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 20}, queue=(503, "bad gateway"))
    assert patches == []
    assert "HTTP 503" in _error_text(emitted)


def test_move_annotation_patch_error_is_not_reported_as_success(monkeypatch):
    # _http_request emits the API error itself and returns None
    _, emitted, _, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 20}, patch=lambda body: None)
    assert len(patches) == 1
    assert emitted == []          # FakeHTTP stands in for the emitter; no success payload


# --- audit logs: filters, archive_not_loaded, archive retrieval ---

def _run_audit_list(monkeypatch, args, first_page):
    status_urls = []

    def fake_status(url, *, method="GET", body=None):
        status_urls.append(url)
        return first_page

    monkeypatch.setattr(server, "_http_request_status", fake_status)
    fake, emitted = run_handler(monkeypatch, "rossum_list_audit_logs", args,
                                lambda url, method, body: None)
    return fake, emitted, status_urls


def test_list_audit_logs_passes_filters_and_reuses_first_page(monkeypatch):
    page = (200, {"pagination": {"next": None, "total": 1},
                  "results": [{"object_id": 5, "action": "update-status"}]})
    fake, emitted, urls = _run_audit_list(monkeypatch, {
        "object_type": "annotation", "object_id": 5, "action": "update-status",
        "username": "a@b.c", "timestamp_after": "2026-01-01T00:00:00Z",
        "timestamp_before": "2026-01-31T00:00:00Z", "recent_only": True}, page)
    q = urls[0].split("?", 1)[1]
    for part in ("object_type=annotation", "object_id=5", "action=update-status",
                 "username=a%40b.c", "timestamp_after=2026-01-01T00%3A00%3A00Z",
                 "recent_only=true"):
        assert part in q
    assert fake.calls == []                       # page 1 not fetched a second time
    assert emitted_payload(emitted)["results"] == [{"object_id": 5, "action": "update-status"}]


def test_list_audit_logs_reports_archive_not_loaded(monkeypatch):
    retrieve = f"{BASE}/api/v1/audit_logs/retrieve?object_type=annotation&object_id=5"
    fake, emitted, _ = _run_audit_list(monkeypatch, {"object_type": "annotation", "object_id": 5},
                                       (400, {"code": "archive_not_loaded", "detail": "x",
                                              "retrieve": retrieve}))
    text = _error_text(emitted)
    assert "rossum_retrieve_archived_audit_logs" in text and "recent_only=true" in text
    assert retrieve in text
    assert fake.calls == []                       # never paginates past the error


def test_list_audit_logs_other_errors_use_standard_ladder(monkeypatch):
    _, emitted, _ = _run_audit_list(monkeypatch, {"object_type": "user"},
                                    (403, {"detail": "You do not have permission."}))
    assert "HTTP 403" in _error_text(emitted)


def _run_retrieve(monkeypatch, args, *, task_status="succeeded"):
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    task_url = f"{BASE}/api/v1/tasks/31"

    def responder(url, method, body):
        if "/audit_logs/retrieve" in url:
            return {"url": task_url}
        if url.startswith(task_url):
            return {"id": 31, "status": task_status, "detail": "limit reached",
                    "result_url": f"{BASE}/api/v1/audit_logs?object_type=annotation"}
        return None

    return run_handler(monkeypatch, "rossum_retrieve_archived_audit_logs", args, responder)


def test_retrieve_archived_audit_logs_is_a_write_tool():
    assert server.TOOLS["rossum_retrieve_archived_audit_logs"]["annotations"] == server._WRITE


def test_retrieve_archived_audit_logs_posts_scope_and_polls_task(monkeypatch):
    fake, emitted = _run_retrieve(monkeypatch, {"object_type": "annotation", "object_id": 5})
    post = fake.calls[0]
    assert post["method"] == "POST" and post["body"] is None
    assert post["url"] == f"{BASE}/api/v1/audit_logs/retrieve?object_type=annotation&object_id=5"
    assert fake.calls[1]["url"] == f"{BASE}/api/v1/tasks/31?no_redirect=true"
    out = emitted_payload(emitted)
    assert out["status"] == "succeeded" and out["task_id"] == 31
    assert "rossum_list_audit_logs" in out["note"]


@pytest.mark.parametrize("args,fragment", [
    ({"object_type": "annotation"}, "Scope the retrieval"),
    ({"object_type": "user", "timestamp_after": "2026-01-01T00:00:00Z"}, "Scope the retrieval"),
    ({"object_type": "user", "timestamp_after": "2026-01-01T00:00:00Z",
      "timestamp_before": "2026-03-01T00:00:00Z"}, "at most 31"),
    ({"object_type": "user", "timestamp_after": "2026-02-01T00:00:00Z",
      "timestamp_before": "2026-01-01T00:00:00Z"}, "later than"),
    ({"object_type": "user", "timestamp_after": "last week",
      "timestamp_before": "2026-01-01T00:00:00Z"}, "not an ISO 8601"),
])
def test_retrieve_archived_audit_logs_validates_scope(monkeypatch, args, fragment):
    fake, emitted = _run_retrieve(monkeypatch, args)
    assert fake.calls == []                        # nothing loaded on a bad scope
    assert fragment in _error_text(emitted)


def test_retrieve_archived_audit_logs_accepts_31_day_range(monkeypatch):
    fake, emitted = _run_retrieve(monkeypatch, {
        "object_type": "user", "timestamp_after": "2026-01-01T00:00:00Z",
        "timestamp_before": "2026-02-01T00:00:00Z"})
    assert fake.calls[0]["method"] == "POST"
    assert emitted_payload(emitted)["status"] == "succeeded"


def test_retrieve_archived_audit_logs_reports_failed_task(monkeypatch):
    _, emitted = _run_retrieve(monkeypatch, {"object_type": "annotation", "object_id": 5},
                               task_status="failed")
    assert "limit reached" in _error_text(emitted)


def test_retrieve_archived_audit_logs_reports_unfinished_task(monkeypatch):
    _, emitted = _run_retrieve(monkeypatch, {"object_type": "annotation", "object_id": 5,
                                             "poll_timeout": 0}, task_status="running")
    out = emitted_payload(emitted)
    assert out["status"] == "running" and "rossum_get_task" in out["note"]


# --- review follow-ups ---

@pytest.mark.parametrize("ref", ["https://api.elis.rossum.ai/v1/queues/20",
                                 "https://ELIS.rossum.ai:443/api/v1/queues/20"])
def test_move_annotation_accepts_same_org_url_in_other_spellings(monkeypatch, ref):
    # base_url is stored normalised (api. prefix and :443 dropped); a queue URL written
    # the other way, e.g. in a prd2 queue.json, is the same org and must be accepted
    _, _, status_calls, patches = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": ref})
    assert status_calls == [f"{BASE}/api/v1/queues/20"]
    assert len(patches) == 1


@pytest.mark.parametrize("ref", ["0", "²", 0])
def test_move_annotation_rejects_non_positive_or_non_ascii_ids(monkeypatch, ref):
    fake, emitted, status_calls, _ = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": ref})
    assert fake.calls == [] and status_calls == []
    _error_text(emitted)


def test_move_annotation_warns_on_plain_move_from_failed_import(monkeypatch):
    _, emitted, _, _ = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 20},
        source={"status": "failed_import"})
    note = emitted_payload(emitted)["note"]
    assert "never extracted" in note and "reimport=true" in note

    _, emitted, _, _ = _run_move(
        monkeypatch, {"annotation_id": 77, "target_queue": 20, "reimport": True},
        source={"status": "failed_import"})
    assert "never extracted" not in emitted_payload(emitted)["note"]


def test_retrieve_archived_audit_logs_object_id_skips_local_span_cap(monkeypatch):
    fake, emitted = _run_retrieve(monkeypatch, {
        "object_type": "annotation", "object_id": 5,
        "timestamp_after": "2026-01-01T00:00:00Z", "timestamp_before": "2026-06-01T00:00:00Z"})
    assert fake.calls[0]["method"] == "POST"        # the API judges the range, not us
    assert emitted_payload(emitted)["status"] == "succeeded"


@pytest.mark.parametrize("value,expected", [(None, 120), (0, 0), (-5, 0), (30, 30), (10**6, 600)])
def test_bounded_poll_timeout(value, expected):
    assert server._bounded_poll_timeout(value, default=120) == expected
