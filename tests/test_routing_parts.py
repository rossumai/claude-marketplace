"""Behaviour of the routing parts' hook fragments on the real TxScript runtime.

Each fragment is filled with its part.json defaults, loaded as a module, and run with
`rossum_api` stubbed (the stub records calls and serves stored metadata). This is the
evidence behind the parts' `standard` maturity, so it runs the shipped defaults.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
import types
from pathlib import Path

import pytest

ROUTING = Path(__file__).resolve().parent.parent / "plugins" / "rossum-sa" / "parts" / "routing"
INBOX, DESTINATION, FIXED_OTHER = 101, 202, 303
SETTINGS = {
    "intake_queue_ids": [INBOX],
    "fixed_document_types": [{"queue_id": FIXED_OTHER, "document_type": "other"}],
}
SCHEMA = [{"category": "section", "id": "basic", "children": [
    {"category": "datapoint", "id": "document_type", "type": "enum", "options": [
        {"value": v, "label": v} for v in ("tax_invoice", "credit_note", "other")]},
    {"category": "datapoint", "id": "document_id", "type": "string"},
]}]
TYPE_DATAPOINT_ID = 2
KEY = "intake_document_type"


class FakeClient:
    calls: list = []
    stored: dict = {}

    def __init__(self, **_):
        pass

    def request_json(self, method, path, json=None):
        FakeClient.calls.append((method, path, json))
        return {"metadata": dict(FakeClient.stored)} if method == "GET" else {}


def _load(part: str, tmp_path: Path, monkeypatch) -> types.ModuleType:
    """Fill every «seam» with its part.json default and import the result."""
    d = ROUTING / part
    params = json.loads((d / "part.json").read_text("utf-8"))["params"]
    filled = re.sub(r"«([^»]+)»", lambda m: str(params[m.group(1)]["default"]),
                    (d / "fragment.py").read_text("utf-8"))
    path = tmp_path / f"{part.replace('-', '_')}.py"
    path.write_text(filled, "utf-8")
    stub = types.ModuleType("rossum_api")
    stub.ElisAPIClientSync = FakeClient
    monkeypatch.setitem(sys.modules, "rossum_api", stub)
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def record(tmp_path, monkeypatch):
    FakeClient.calls = []
    return _load("document-type-record-in-metadata", tmp_path, monkeypatch)


@pytest.fixture
def restore(tmp_path, monkeypatch):
    FakeClient.calls = []
    return _load("document-type-restore-from-metadata", tmp_path, monkeypatch)


def _payload(queue_id, doc_type, metadata, action="initialize", stored=None):
    content = [{"id": 1, "schema_id": "basic", "category": "section", "children": [
        {"id": TYPE_DATAPOINT_ID, "schema_id": "document_type", "category": "datapoint",
         "content": {"value": doc_type, "normalized_value": None}},
        {"id": 3, "schema_id": "document_id", "category": "datapoint",
         "content": {"value": "", "normalized_value": None}},
    ]}]
    timestamps = ("created_at", "modified_at", "exported_at", "confirmed_at", "assigned_at",
                  "export_failed_at", "deleted_at", "rejected_at", "purged_at")
    FakeClient.stored = dict(metadata if stored is None else stored)
    return {
        "event": "annotation_content",
        "action": action,
        "schemas": [{"content": SCHEMA}],
        "settings": SETTINGS,
        "base_url": "https://example.test",
        "rossum_authorization_token": "token",
        "annotation": {
            "id": 1, "url": "https://example.test/api/v1/annotations/1", "status": "importing",
            "queue": f"https://example.test/api/v1/queues/{queue_id}",
            "content": content, "metadata": metadata, "automated": False,
            "automatically_rejected": False, "einvoice": False,
            **{key: None for key in timestamps},
        },
        "document": {"id": 1, "url": "https://example.test/api/v1/documents/1", "arrived_at": None,
                     "created_at": None, "original_file_name": "x.pdf", "metadata": {},
                     "mime_type": "application/pdf"},
    }


def _type_dp(payload):
    return payload["annotation"]["content"][0]["children"][0]


def _written(response):
    return [op["value"]["content"]["value"] for op in response.get("operations", [])
            if op.get("op") == "replace"]


def _errors(response):
    return [m for m in response.get("messages", []) if m["type"] == "error"]


def _patches():
    return [call[2]["metadata"] for call in FakeClient.calls if call[0] == "PATCH"]


# --- Restore -------------------------------------------------------------------------------

def test_restore_fixed_type_beats_older_metadata_and_keeps_other_keys(restore):
    r = restore.rossum_hook_request_handler(
        _payload(FIXED_OTHER, "tax_invoice", {KEY: "tax_invoice", "other_hook": {"x": 1}}))
    assert _written(r) == ["other"]
    assert _patches() == [{KEY: "other", "other_hook": {"x": 1}}]


def test_restore_fixed_type_without_metadata(restore):
    r = restore.rossum_hook_request_handler(_payload(FIXED_OTHER, "tax_invoice", {}))
    assert _written(r) == ["other"]
    assert _patches() == [{KEY: "other"}]


def test_restore_fixed_type_with_matching_metadata_writes_no_metadata(restore):
    r = restore.rossum_hook_request_handler(_payload(FIXED_OTHER, "tax_invoice", {KEY: "other"}))
    assert _written(r) == ["other"]
    assert FakeClient.calls == []


def test_restore_destination_takes_type_from_metadata(restore):
    r = restore.rossum_hook_request_handler(_payload(DESTINATION, "other", {KEY: "credit_note"}))
    assert _written(r) == ["credit_note"]
    assert FakeClient.calls == []


def test_restore_without_metadata_keeps_current_value(restore):
    r = restore.rossum_hook_request_handler(_payload(DESTINATION, "tax_invoice", {}))
    assert _written(r) == [] and _errors(r) == []


def test_restore_without_metadata_and_empty_field_shows_error(restore):
    r = restore.rossum_hook_request_handler(_payload(DESTINATION, "", {}))
    assert _written(r) == [] and _errors(r)


# --- Record --------------------------------------------------------------------------------

def test_record_intake_initialize_reads_fresh_and_keeps_other_keys(record):
    record.rossum_hook_request_handler(
        _payload(INBOX, "credit_note", {}, stored={"other_hook": 1}))
    assert [c[0] for c in FakeClient.calls] == ["GET", "PATCH"]
    assert _patches() == [{"other_hook": 1, KEY: "credit_note"}]


def test_record_destination_initialize_records_nothing(record):
    record.rossum_hook_request_handler(_payload(DESTINATION, "credit_note", {}))
    assert FakeClient.calls == []


@pytest.mark.parametrize("updated", [[TYPE_DATAPOINT_ID], ["document_type"]],
                         ids=["datapoint-id", "schema-id"])
def test_record_human_correction(record, updated):
    p = _payload(DESTINATION, "other", {KEY: "tax_invoice"}, action="updated")
    _type_dp(p)["validation_sources"] = ["human"]
    p["updated_datapoints"] = updated
    record.rossum_hook_request_handler(p)
    assert _patches() == [{KEY: "other"}]


def test_record_ignores_a_change_without_human_source(record):
    p = _payload(DESTINATION, "other", {}, action="updated")
    _type_dp(p)["validation_sources"] = ["score"]
    p["updated_datapoints"] = [TYPE_DATAPOINT_ID]
    record.rossum_hook_request_handler(p)
    assert FakeClient.calls == []


def test_record_ignores_a_human_edit_of_another_field(record):
    p = _payload(DESTINATION, "other", {}, action="updated")
    _type_dp(p)["validation_sources"] = ["human"]
    p["updated_datapoints"] = [3]
    record.rossum_hook_request_handler(p)
    assert FakeClient.calls == []
