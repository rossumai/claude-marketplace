# Hooks and extensions reference

Part of the `rossum-reference` pack — the index and the smaller topics are in [reference.md](reference.md).

## Contents

- [Hooks (Extensions)](#hooks-extensions)
  - [Hook Object Fields](#hook-object-fields)
  - [Webhook Extension](#webhook-extension)
  - [Serverless Function Extension](#serverless-function-extension)
  - [Connector Extension](#connector-extension)
  - [Job Extension](#job-extension)
  - [Store templates and visibility](#store-templates-and-visibility)
  - [Timeouts and retries](#timeouts-and-retries)
  - [Webhook Events](#webhook-events)
  - [Hook event triggers — decision table](#hook-event-triggers--decision-table)
  - [Hook Operations Examples](#hook-operations-examples)
- [Hook Logs](#hook-logs)
- [Document Splitting Extension](#document-splitting-extension)
  - [Settings](#settings)
  - [The queue must be `suggested_edit: "disable"`](#the-queue-must-be-suggested_edit-disable)
  - [`field_value_comparison` cannot be set up as documented on an `engines`-based org](#field_value_comparison-cannot-be-set-up-as-documented-on-an-engines-based-org)
  - [Choose the phrase by measuring](#choose-the-phrase-by-measuring)
  - [Prefer `text_condition` over `condition` on batch files](#prefer-text_condition-over-condition-on-batch-files)
  - [Do not reach for `number_of_pages: 1`](#do-not-reach-for-number_of_pages-1)
  - [`unmatched_pages` defaults to permanent deletion](#unmatched_pages-defaults-to-permanent-deletion)
  - [Reading the result](#reading-the-result)
- [Built-in Extensions (Rossum Store)](#built-in-extensions-rossum-store)
  - [Copy & Paste Values *(deprecated)*](#copy--paste-values-deprecated)
  - [Find & Replace Values *(deprecated)*](#find--replace-values-deprecated)
  - [Value Mapping](#value-mapping)
  - [Line Items Grouping](#line-items-grouping)
  - [Automation Unblocker](#automation-unblocker)

## Hooks (Extensions)

Hooks extend Rossum with custom logic. Types: **webhooks**, **serverless functions**, **connectors**, and **jobs** (long-running background work such as master-data imports — see [Job Extension](#job-extension)).

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/hooks` | List hooks |
| POST | `/v1/hooks` | Create hook |
| GET | `/v1/hooks/{id}` | Retrieve hook |
| PUT | `/v1/hooks/{id}` | Update hook |
| PATCH | `/v1/hooks/{id}` | Partial update |
| DELETE | `/v1/hooks/{id}` | Delete hook |
| POST | `/v1/hooks/{id}/test` | Dry-run the hook against a payload; returns `{log, response, stacktrace}`. Wrapped by `rossum_test_hook`, which generates the payload for you and returns it alongside the result |
| POST | `/v1/hooks/{id}/generate_payload` | Build the payload the platform would send for an `event`/`action` against a real annotation, **without executing the hook**. Wrapped by `rossum_generate_hook_payload` (any event/action, credentials redacted) and `rossum_generate_export_payload` (export action, raw token for local template rendering) |
| POST | `/v1/hooks/create` | Create a hook **from a Store template**: `hook_template` (URL) plus `name`, `events`, `token_owner`, …; the template supplies the rest. Wrapped by `rossum_create_hook_from_template` |
| POST | `/v1/hooks/{id}/invoke` | Run a hook with `invocation.manual` (how scheduled imports are started by hand). An inactive hook answers 400 `Cannot invoke inactive hook` |
| GET | `/v1/hooks/runs?hook={id}` | Runs of a job hook, newest first, each with a `uuid` and `status` |
| GET | `/v1/hooks/runs/{uuid}/logs` | The run's detail log lines (status changes, progress, the failure reason). `rossum_list_hook_logs` with `include_run_log=true` attaches them to job rows — see [Job Extension](#job-extension) |
| GET | `/v1/hooks/logs?hook={id}` | List call logs; also filters by `queue`, `annotation`, `request_id`, `log_level`, `status`, `status_code`, `timestamp_before` / `timestamp_after`, `search`. Wrapped by `rossum_list_hook_logs`. **May return 404 depending on deployment and token**. When it does, `POST /test` is the only reliable evidence a hook executed, since it returns the hook's `log` inline |

### Hook Object Fields

- `id` (integer): Unique identifier
- `url` (string): API endpoint
- `type` (string): `"webhook"`, `"function"`, `"job"`, or connector type
- `name` (string): Display name
- `events` (array): Trigger event types
- `config` (object): Extension-specific configuration
- `queues` (array): Queue URLs this hook applies to
- `active` (boolean): Enable/disable — check this (together with `queues`) before treating anything in the hook's settings as live behavior; inactive hooks are common leftovers in real implementations
- `sideload` (array): Extra objects to embed in the payload as top-level arrays — **opt-in per hook**. Accepted values mirror the annotation hook serializer's sideload fields: `queues`, `schemas`, `modifiers`, `modified_bys`, `created_bys`, `relations`, `child_relation`, `emails`, `related_emails`, `labels`, `notes`, `automation_blockers`, `pages`, `assignees`, `suggested_edits`. Without `queues` listed here the payload still carries `annotation.queue` (a URL), just no queue *object* — a hook needing the queue's `name` must sideload it or fetch the URL
- `token_owner` (string): User identity for API access. **Required for job hooks** — a job run without one fails at once with `Error in configuration: Set the token owner of the extension.` Must be a user of the organization (not an external or support account)
- `hook_template` (string | null): The Store template the hook was created from (see [Store templates and visibility](#store-templates-and-visibility))
- `run_after` (array): Hook URLs that must run before this one
- `description` (string): Human-readable description of what the hook does — always fill this in and keep it up to date when creating or modifying hooks
- `metadata` (object): Custom JSON (up to 4 KB)
- `settings` (object): Hook-specific settings, passed to the hook in its payload and validated against `settings_schema`. Timeout and retry knobs are **not** here — they are in `config` (see [Timeouts and retries](#timeouts-and-retries))
- `secrets` (object): Sensitive credential storage — write-only (never returned by GET; declared key names are listed by `GET /hooks/{id}/secrets_keys` once values are saved). Values are entered by a human (UI Secrets editor or a direct API PATCH) or written by the hook's own code at runtime (e.g. Request Processor OAuth token caching) — always outside model context, never through MCP tools
- `secrets_schema` (object): JSON Schema declaring the hook's expected secret key names — **standard on every hook that carries secrets: never leave the platform default when creating one**. Set it via the `rossum_create_hook` / `rossum_patch_hook` MCP tools (or raw API/prd2; the UI cannot edit the schema itself). The API validates the shape (HTTP 400 otherwise): only `type`/`properties`/`additionalProperties` are accepted at the top level (no `$schema`, no `required`), every declared property must be `{"type": "string", …}` (add `minLength: 1` + a `description` by convention), and `additionalProperties` is required — either `false` (fixed credential keys; the default) or `{"type": "string"}` (open string map — required for hooks whose code writes its own secrets at runtime, e.g. Request Processor OAuth token caching). With `false`, secret writes are validated against the declared keys (undeclared keys and, with `minLength`, empty values are rejected). Under both shapes, the UI Secrets editor prefills `{"<key>": "__change_me__"}` for each declared property instead of an empty `{}` — the open map just also accepts extra keys written at runtime. Hooks created before this validation may carry other shapes — normalize before re-submitting one

### Webhook Extension

Webhooks send HTTP POST payloads to a configured URL when events occur.

**Payload validation**: HMAC-SHA256 signature via `X-Rossum-Signature` header. Verify by computing `HMAC-SHA256(secret_key, request_body)` and comparing.

**Payload includes a temporary API token** for making callbacks to the Rossum API.

```bash
# Create a webhook
curl -X POST -H 'Authorization: Bearer TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "Example webhook",
    "type": "webhook",
    "queues": ["https://<domain>.rossum.app/api/v1/queues/<queue_id>"],
    "events": ["annotation_content.confirm"],
    "config": {
      "url": "https://example.com/webhook",
      "timeout_s": 30
    },
    "active": true
  }' \
  'https://<domain>.rossum.app/api/v1/hooks'
```

**Example payload** (`annotation_content` / `user_update`; serverless functions receive the same shape):
```json
{
  "event": "annotation_content",
  "action": "user_update",
  "request_id": "3f8c1e...",
  "timestamp": "2024-01-15T10:30:00Z",
  "hook": "https://<domain>.rossum.app/api/v1/hooks/456",
  "base_url": "https://<domain>.rossum.app",
  "rossum_authorization_token": "<temporary token for API callbacks>",
  "settings": {},
  "secrets": {},
  "updated_datapoints": [98765],
  "annotation": {
    "id": 12345,
    "url": "https://<domain>.rossum.app/api/v1/annotations/12345",
    "queue": "https://<domain>.rossum.app/api/v1/queues/8199",
    "document": "https://<domain>.rossum.app/api/v1/documents/9876",
    "schema": "https://<domain>.rossum.app/api/v1/schemas/321",
    "status": "to_review",
    "content": ["<the expanded content tree — sections → datapoints>"]
  },
  "document": {"id": 9876, "file_name": "invoice.pdf", "mime_type": "application/pdf"}
}
```

The `annotation` object is the **full annotation serialization** — every field `GET /v1/annotations/{id}` returns, with related objects as URLs — differing by event in one respect:

- **`annotation_content` events**: `content` is the expanded content tree (a list of sections).
- **`annotation_status` events**: `content` is a **URL** to the datapoint list rather than the tree, and an extra `previous_status` field is present.

Don't reason about payload shape from memory or from a hand-built example. `POST /hooks/{id}/generate_payload` returns the real payload for a given event/action and annotation — MCP: `rossum_generate_hook_payload`.

#### Getting the queue ID inside a hook

`annotation.queue` is a **required** field on the annotation serializer, so every annotation payload carries it — but it is a **URL string**, never an int:

```python
def get_id_from_url(url: str) -> int:
    _, id_ = url.rsplit("/", 1)
    return int(id_)

queue_id = get_id_from_url(payload["annotation"]["queue"])   # 8199
```

That is the idiom used throughout Rossum's own generic extensions. Consequences worth internalising:

- `payload["annotation"]["queue"] == 8199` is **always false**. A queue gate written that way never matches — and from the outside it is indistinguishable from a hook that never ran at all.
- For the queue's `name` or settings you need the object, not the URL: add `queues` to the hook's `sideload` and read `payload["queues"][0]`, or `GET` the URL.
- Starting from a document rather than an annotation: `GET /v1/annotations/{id}` → `queue`, or `GET /v1/documents/{id}` → `annotations[]` → then the annotation.
- **In formula fields and Rule `trigger_condition` expressions the queue is not available at all** — queue identity is not exposed to the formula language. Gate those on a field value instead (see `txscript-reference`).

### Serverless Function Extension

Custom code executed in response to events without maintaining infrastructure. Functions receive event payloads identical to webhooks and can modify annotation data.

> **Editing rule:** When working with serverless function code locally, always edit the `.py` file next to the hook JSON. Never edit the `code` field inside the hook's `.json` file. `prd2` extracts code into `.py` files on pull and merges it back on push.

```bash
# Create a serverless function
curl -X POST -H 'Authorization: Bearer TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "Example function",
    "type": "function",
    "queues": ["https://<domain>.rossum.app/api/v1/queues/<queue_id>"],
    "events": ["annotation_content.initialize"],
    "config": {
      "runtime": "python3.12",
      "code": "def rossum_hook_request_handler(payload):\n    return {\"messages\": [], \"operations\": []}"
    },
    "active": true
  }' \
  'https://<domain>.rossum.app/api/v1/hooks'
```

- **Runtimes:** `config.runtime` accepts `python3.12`, `nodejs22.x` or `nodejs24.x` (API spec, Dec 2026). A hook still on an older Python runtime is a migration — see the `upgrade` skill.
- **Entry point:** the code must define `rossum_hook_request_handler(payload)` (Node.js: `exports.rossum_hook_request_handler`) and return `{"messages": [...], "operations": [...]}`; see `coding-best-practices` for the full pattern.
- **Libraries:** `config.third_party_library_pack` — `"default"` (Python: rossum, requests, jmespath, xmltodict, pydantic, pandas, httpx, boto3, botocore) or `null` (standard library only).

### Connector Extension

Connectors push validated data to external systems via two endpoints:
- **Validate endpoint** (`POST /validate`): Called before export; can reject invalid data
- **Save endpoint** (`POST /save`): Called after validation; HTTP 200 marks annotation as exported

Both endpoints receive POST requests with JSON annotation data matching the queue schema. The validate endpoint returns status and optional error messages.

### Job Extension

A `job` hook runs long background work — master-data imports such as the Coupa (CIB 2.0 and later) and
NetSuite REST imports — instead of answering an event synchronously.

- **Created from a Store template**, which sets (and, being private, hides) how the job runs.
  The organization must be able to see that template ([Store templates and visibility](#store-templates-and-visibility)).
- **Events:** `invocation.scheduled` (cron in `config.schedule.cron`) and `invocation.manual`
  (`POST /hooks/{id}/invoke`). No queues.
- **`token_owner` is required.**
- **`settings.job_run_settings`:** `retries` (1–10), `max_run_time_s` (60–36,000), `valid_for_s`
  (300–172,800; a queued run older than this never starts). A run stopped at `max_run_time_s`
  counts as failed.
- **Settings are validated when the job runs, not when the hook is saved** — a mistake shows up
  as a failed run.
- **Lifecycle:** `waiting` → `running` → `completed` / `failed`. A run can sit in `waiting` for
  minutes before a worker takes it (3 min 20 s observed for a 234-record import that then ran in
  6 s), so small imports spend most of their time queued.

**Where the logs are.** The row in `GET /hooks/logs` carries only the status; its `message` is
empty even for a failure. The detail is in the run log — `rossum_list_hook_logs` with
`include_run_log=true` attaches it to each job row (head and tail of a long log); by hand:

```
GET /api/v1/hooks/runs?hook=<id>          → [{uuid, status, start, end, …}]
GET /api/v1/hooks/runs/<uuid>/logs        → Job run triggered
                                            Status changed to waiting
                                            Status changed to running
                                            Imported 50 records …
                                            Status changed to completed
                                            (or: Status changed to failed (reason: …))
```

### Store templates and visibility

Store extensions are created from **hook templates** (`GET /hook_templates`,
`POST /hooks/create`).

- **Visibility is per organization group.** Some templates are shown only to groups that Rossum
  has given a visibility tag — `integrations_team` (Coupa master-data import job, template 55;
  NetSuite REST import, template 56), `ps_eng_export_pipeline` (Request Processor, template 50),
  `ps_eng_write_data_to_mongo` (Write Data to Mongo, template 48). Delayed Document Confirmation and its Runner (templates 51 and 52, see
  `delayed-confirmation-reference`) are gated by `ps_eng_delayed_document_confirm`. An organization without the tag does not see the template at all: it is missing from
  `GET /hook_templates` and `GET /hook_templates/{id}` returns 404. Customers cannot set the tag;
  ask Rossum. The organization-group response does not show it.
- **`config.private: true`** on a template (and on hooks created from it) is a separate thing: the
  fields the template sets are hidden in API responses and **read-only** afterwards
  (`A read_only private field, cannot update`). To change one, create a new hook. Template 50 is
  gated by a tag but not private; templates 28, 39, 55 and 56 are private.
- **`install_action`:** `copy` installs a working hook; `request_access` (e.g. the SOAP NetSuite
  tile) only asks Rossum to set the integration up.
- Deploying private hooks with prd2 needs the template visible in the target organization —
  see `prd-reference` → Hooks created from Store templates.

### Timeouts and retries

Timeout and retry knobs live in the hook's **`config`**, not in `settings`. Both webhooks and
serverless functions accept them:

| `config` attribute | Default | Range | Notes |
|---|---|---|---|
| `timeout_s` | 30 | 0–60 by default | Non-interactive calls only; an interactive call is always forced to 30 s. The 60 s cap is the organization group's `maximum_hook_timeout`. Only Rossum can raise it, up to **360 s** — the standard maximum (CIB 2.0 and later need exactly that; see `coupa-baseline-reference`). Rossum product can grant more as an exception, but it is discouraged: design for ≤ 360 s, and use an asynchronous webhook or a job for longer work. Above the cap the API returns `400 Ensure this value is less than or equal to 60` |
| `retry_count` | 4 | 0–4 | Retries **after** the first attempt, so the default is 5 attempts in total. Non-interactive calls only |
| `retry_on_any_non_2xx` | `false` | bool | Webhooks only. With `false`, only `408, 429, 500, 502, 503, 504` are retried |
| `retry_after_polling_failure` | `true` | bool | Asynchronous webhooks only: retry the original call when polling fails |

```json
{
  "config": {
    "url": "https://example.com/webhook",
    "timeout_s": 30,
    "retry_count": 4
  }
}
```

**Retry timing (changed November 2026, announced by Rossum product).** The API docs still
describe the old timing at the time of writing ("retried within 30 seconds"):

- **Old:** a fixed wait of about 30 s between attempts, so 5 attempts gave up after about 2 min.
  Under infrastructure problems the platform could also run **more** attempts than
  `retry_count` allowed, which made hook runs very long.
- **New:** a failed call is put aside and picked up again later, so it no longer holds up the
  calls of other, healthy hooks. The wait grows with every attempt, with random jitter. 5
  attempts now give up after about **8–9 min**. The number of attempts is exactly
  `retry_count + 1`.
- Applies to non-interactive calls of webhooks and functions. Interactive calls are not affected.

What this means in practice:

- A hook that keeps failing now settles its final error several minutes later than before.
  When you debug, wait for the last attempt in the hook logs before you conclude anything.
- In hook logs, attempts of one call are no longer about 30 s apart. Do not read uneven gaps
  as a sign of a platform problem.
- A non-idempotent call (an export that creates a record) still repeats on every retry. Set
  `retry_count: 0` on it, or make the call safe to repeat.

### Webhook Events

The values a hook's `events` list accepts (API spec, Dec 2026). Names like `annotation.confirmed` or
`annotation.exported` are **not** hook events — see the decision table below.

| Event | Fires when | Hook may return | Retried on failure |
|-------|------------|-----------------|--------------------|
| `annotation_status.changed` | Annotation `status` changed | — | yes |
| `annotation_content.initialize` | Annotation initialized (data extracted) | operations, messages | yes |
| `annotation_content.started` | User entered the validation screen | operations, messages | no (interactive) |
| `annotation_content.updated` | Annotation data updated | operations, messages | no (interactive) |
| `annotation_content.user_update` | *Deprecated* in favour of `annotation_content.updated` | operations, messages | no (interactive) |
| `annotation_content.confirm` | User confirmed the validation screen | operations, messages | no (interactive) |
| `annotation_content.export` | Annotation is being moved to exported | operations, messages | yes |
| `upload.created` | Upload object created | files | yes |
| `email.received` | Email with attachments received | files | yes |
| `invocation.scheduled` | Scheduled time reached (job / scheduled hooks) | — | yes |
| `invocation.manual` | `POST /hooks/{id}/invoke` | forwarded hook response | no |

### Hook event triggers — decision table

Pick the right event when you create a hook, otherwise it silently won't fire.

| Event | Fires when | Use for |
|-------|------------|---------|
| `annotation_status.changed` | Annotation enters a new status (`to_review`, `reviewing`, `confirmed`, `rejected`, `exporting`, `exported`, `failed_export`, `purged`, `deleted`) | Anything keyed on workflow / status transitions: rejection notifications, per-level approval emails, single-line generator on `to_review`, post-export side effects |
| `annotation_content.initialize` | Right after OCR, before user sees the doc | Pre-fill / seed fields, default values, suggest line items |
| `annotation_content.user_update` | User edits a field in the UI (*deprecated* in favour of `annotation_content.updated`) | Live recalculation, formula-style cross-field updates, real-time validation messages |
| `annotation_content.updated` | Any content change incl. API/import | Same as above when you also want to react to programmatic edits |
| `annotation_content.started` | User opens an annotation for review | Show one-time info messages, lazy lookups |
| `annotation_content.export` | Just before export payload is built | Last-mile transformations on the export representation |
| `email.received` | Inbound email arrives in the inbox | Email parsing / routing hooks |
| `invocation.manual` | Operator clicks "Run" on a function hook | One-off batch / cron-style tasks (combined with a queue list) |

Common confusion: a **rejection notification belongs on `annotation_status.changed`** filtered to `to.status == "rejected"`, *not* on `annotation.rejected` (which is a Rule/Trigger event, not a hook event).

### Hook Operations Examples

```bash
# Test a hook — the body carries the payload to send (use generate_payload / rossum_test_hook to build it)
curl -X POST -H 'Authorization: Bearer TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{"payload": {...}}' \
  'https://<domain>.rossum.app/api/v1/hooks/123/test'

# Manual trigger (invocation.manual) — body properties are merged into the invocation payload
curl -X POST -H 'Authorization: Bearer TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{"SAP_ID": "1234"}' \
  'https://<domain>.rossum.app/api/v1/hooks/123/invoke'

# View hook logs
curl -H 'Authorization: Bearer TOKEN' \
  'https://<domain>.rossum.app/api/v1/hooks/logs?hook=123&page_size=50'
```

## Hook Logs

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/hooks/logs` | List hook call logs (filter with `hook`, `queue`, `annotation`, …) |

Records include: request sent, response received, timestamp, duration, success/failure, error messages.

## Document Splitting Extension

Splits a multi-document file (typically a scanned batch) into separate annotations. Rossum Store hook template **20**, `Document Splitting` — a webhook on `annotation_content.initialize` with `config.private: true` and `sideload: ["schemas"]`. Like Master Data Hub, it must be created **from the store template** (`hook_template` on create), not hand-rolled as a custom webhook.

This is page-based splitting driven by the document's text and extracted fields. It is **not** SFI's `split_selectors`, which splits one *structured* XML/JSON file by selector — see the `sfi-reference` skill for that. Official reference: https://knowledge-base.rossum.ai/docs/document-splitting-extension/

### Settings

```json
{"configurations": [{"rule": "...", "suggest": true, "condition": "...",
                     "text_condition": {"phrases": ["..."], "logic": "any"},
                     "max_splits": null, "rule_params": {}}]}
```

Rules: `number_of_pages`, `field_occurrence`, `text_search`, `field_value_comparison`.

`rule_params` by rule: `number_of_pages` takes `number_of_pages`; `field_occurrence` takes `schema_id` + `skip_empty`; `text_search` takes `phrase` + `tolerance`. `split_before` and `unmatched_pages` appear where applicable (`unmatched_pages` on `field_occurrence`, `text_search` and `field_value_comparison`).

### The queue must be `suggested_edit: "disable"`

**There is one suggested-edit slot per annotation, and Rossum's native suggestion engine competes for it.** With the queue on `settings.suggested_edit: "suggest"` the extension fails:

```
Error occurred when splitting the document: Suggesting splits failed: HTTP 400,
content: {"detail":"Suggested edit for annotation N already exists.","code":"bad_request"}
```

Whoever writes first wins, so **the symptom is per-document and looks like a config bug**. **Measured** on one organization: a 22-page batch got the extension's correct 22-part split, while a 51-page batch in the same queue got a *native* 2-part suggestion that silently covered only 32 of its 51 pages. Deleting the stale suggestion does not help — the native producer recreates it on every `initialize`.

Fix: set the queue to `suggested_edit: "disable"`. Extension suggestions still render in the UI. Only `"suggest"` and `"disable"` are valid; `"disabled"`, `"none"`, `"off"` and `null` are all rejected, and the error does **not** list the choices. Read them from `OPTIONS /queues/{id}` at `actions.PUT.settings.children.suggested_edit.choices`.

### `field_value_comparison` cannot be set up as documented on an `engines`-based org

The KB setup requires a hidden multivalue whose child carries `rir_field_names: ["document_id"]`. That schema PATCH is rejected:

```
Engine (id: N) restriction: extracted field 'split_document_id' must have empty rir_field_names
```

The KB article predates the `engines` framework. Schema datapoints now bind to **engine fields** (schema field `id` == engine field `name`, see `GET /engine_fields?engine=N`) and `rir_field_names` must be empty. Using `field_value_comparison` there would mean creating a new engine field on a shared engine — and whether a non-tabular engine field yields per-page occurrences at all is unverified. Prefer `text_search`: no schema change, deterministic. **Measured** on one organization running the engines framework; not proven for every tenant.

### Choose the phrase by measuring

`GET /annotations/{id}/search?phrase=<text>&tolerance=<n>` returns per-page hits and is the **same endpoint the extension uses**, so candidates can be verified before configuring anything. It is a GET with a required `phrase` query param — POST returns 405.

**Measured** on a 51-page batch whose page 1 is a cover sheet listing the invoices:

| Phrase | Hits | Pages |
|---|---|---|
| `Ship To` | 49 | 3–51 — invoice pages only ✅ |
| `Invoice No.` | 50 | **1**, 3–51 — also matches the cover's summary-table header ❌ |

### Prefer `text_condition` over `condition` on batch files

`condition` evaluates extracted fields. On a batch file the extracted `sender_name` comes from whichever page the engine picked — on a batch with a cover sheet that is the cover, not an invoice. `text_condition` searches the file's text directly and does not depend on extraction landing on the right page.

### Do not reach for `number_of_pages: 1`

It is the KB's first example and fits any batch that happens to be one invoice per page — and it shreds genuinely multi-page invoices (a telco bill can run 20+ pages for a single invoice). Scope each rule to a vendor layout via `text_condition` so a document matching no rule is left untouched.

### `unmatched_pages` defaults to permanent deletion

`unmatched_pages` (`field_occurrence`, `text_search`, `field_value_comparison`) governs pages before the first trigger (`split_before: true`) or after the last (`false`). The default `"delete"` is **permanent and unrecoverable**; `"keep"` makes them a standalone document. It only takes effect when `suggest: false`, so set `"keep"` explicitly *before* anyone flips `suggest` — otherwise cover sheets and separator pages vanish the moment automation is enabled.

### Reading the result

A suggestion lands at `GET /suggested_edits/{annotation_id}` → `{documents: [{pages: [{page, rotation_deg}], target_queue, values}]}`.

`pages` entries are **URLs**, so map them through `GET /pages?annotation={id}&page_size=100` (paginated — walk `pagination.next`) to read the split as page ranges. **Always verify total coverage**: an incomplete suggestion is the tell-tale of the suggested-edit slot conflict above. Read the suggestion with `rossum_get`; `DELETE /suggested_edits/{id}` clears it and returns 204, but has no MCP tool — issue it as a direct API call. The annotation also gains a `suggested_edit_present` automation-blocker item.

A multi-invoice batch parent produces one matching warning per extracted line (e.g. ~85 "no PO line matches" messages on a 51-page file) because the whole batch is one annotation. That is expected on the parent and disappears once split — not a matching defect.

## Built-in Extensions (Rossum Store)

### Copy & Paste Values *(deprecated)*
Copies values from one field to another based on conditions. Configuration uses source-to-target field mapping with conditional expressions.

### Find & Replace Values *(deprecated)*
Finds and replaces extracted values using Python `re.sub()`. Used for cleaning/normalizing data (e.g., removing non-alphanumeric characters from IBAN fields).

### Value Mapping
Maps values from one field to specific predefined values in another field.

### Line Items Grouping
Groups line items based on SQL criteria. Useful when downstream systems require one unique line item per invoice. Available as webhook extension with region-specific endpoints.

### Automation Unblocker
Unblocks specified datapoints when conditions are met. Evaluates fields and updates `validation_sources` to enable automation. Conditions: `value_existence` (non-empty value) or `single_option` (exactly one enum option + non-empty).
