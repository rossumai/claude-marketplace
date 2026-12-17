# Rossum.ai Complete Reference

## Contents

Topics marked "in <file>" live in a sibling file; this file keeps a short summary under the same heading.

- [Platform Overview](#platform-overview)
- [Authentication](#authentication)
- [API Conventions](#api-conventions)
- [Organizations](#organizations)
- [Workspaces](#workspaces)
- [Queues](#queues)
- [Schemas](schemas.md#schemas) — in schemas.md
- [Documents](annotations.md#documents) — in annotations.md
- [Annotations](annotations.md#annotations) — in annotations.md
- [Pages](annotations.md#pages) — in annotations.md
- [Uploads](annotations.md#uploads) — in annotations.md
- [Hooks (Extensions)](hooks.md#hooks-extensions) — in hooks.md
- [Document Splitting Extension](hooks.md#document-splitting-extension) — in hooks.md
- [Connectors](#connectors)
- [Inboxes](#inboxes)
- [Emails](#emails)
- [Email Templates](#email-templates)
- [Users](#users)
- [Rules and Triggers](#rules-and-triggers)
- [Approval Workflows](#approval-workflows)
- [Extraction Engines](engines.md#extraction-engines) — in engines.md
- [Dedicated Engines](engines.md#dedicated-engines) — in engines.md
- [Labels](#labels)
- [Automation](#automation)
- [Audit Logs](#audit-logs)
- [Configuration Changelog](#configuration-changelog)
- [Hook Logs](hooks.md#hook-logs) — in hooks.md
- [TxScript & Formula Fields](#txscript--formula-fields)
- [Reasoning Fields](reasoning-fields.md) — in reasoning-fields.md
- [Master Data Hub](#master-data-hub)
- [Business Rules Validation](#business-rules-validation)
- [Duplicate Detection](#duplicate-detection)
- [Built-in Extensions (Rossum Store)](hooks.md#built-in-extensions-rossum-store) — in hooks.md
- [Export Pipeline](#export-pipeline)
- [SFTP & S3 Import/Export](#sftp--s3-importexport)
- [Structured Formats Import](#structured-formats-import)
- [Embedded Mode](#embedded-mode)
- [Sandboxes](#sandboxes)
- [Integrations](#integrations)
- [Schema Field Templates](schemas.md#schema-field-templates) — in schemas.md
- [Memorization Extension Settings](#memorization-extension-settings)
- [Export Mapping (Jinja2)](#export-mapping-jinja2)
- [Document Sorting](#document-sorting)

## Platform Overview

Rossum.ai is a cloud-based enterprise automation platform for processing transactional documents (invoices, purchase orders, bills of lading, receipts, etc.). The platform provides:

- **Aurora AI Engine**: Proprietary Transactional Large Language Model (T-LLM) supporting 276 languages and handwriting (30 languages), with zero hallucinations via discriminative decoder
- **Cloud-based UI** for verification and correction of extracted data
- **Extension environment** for custom logic (webhooks, serverless functions, formula fields, TxScript)
- **Master Data Hub** for matching extracted data against system records
- **Built-in extensions**: Business Rules Validation, Duplicate Detection, Copy & Paste, Find & Replace, Value Mapping, Line Items Grouping
- **Export pipeline** for structured data delivery (REST API, SFTP, S3)
- **Embedded mode** for integrating Rossum's validation UI into third-party apps
- **Sandboxes** for isolated development and deployment workflows
- **Reasoning fields** (inline LLM fields) for AI-generated values based on prompts
- Reporting database and audit logs
- API for programmatic access

### Five-Stage Processing Pipeline

1. **Document Receipt**: Ingestion via email, API upload, SFTP/S3, EDI, shared drives (PDF, XML, JSON, UBL, images)
2. **Document Understanding**: Aurora AI extracts data with confidence scores, filters spam/duplicates, classifies documents
3. **Data Validation & Enrichment**: Business rules, master data matching, computed fields (GL codes, tax codes), cross-validation
4. **Automated Actions**: Approval workflows, notifications, integration with downstream systems
5. **Insights & Compliance**: Audit trails, document archiving, performance reporting

### Aurora AI Engine

Aurora is Rossum's proprietary T-LLM trained on hundreds of millions of transactional documents:

- **Pre-trained fields** for immediate extraction (focused on AP/AR scenarios)
- **Continuous learning** from user-confirmed documents (no manual retraining needed)
- **10x fewer training examples** needed vs. traditional models
- **Discriminative decoder** prevents hallucinations and prompt injection
- **Confidence scores** on every extracted field for threshold-based automation
- Documents must be **confirmed/exported by a human** (not automated) to trigger learning
- **Value Source must be "Captured"** for AI-driven extraction learning
- Does **not** currently support: handwritten data extraction (except 30 languages), watermark recognition

**Queue strategy**: Separate queues when different field sets apply, or for documents in different scripts/regions

### Architecture Hierarchy

```
Organization
└── Workspace
    └── Queue (linked to a Schema)
        ├── Inbox (email import)
        ├── Hooks (extensions: webhooks, serverless functions, connectors)
        └── Documents
            └── Annotations (extracted data + lifecycle)
                └── Pages
```

### Key Concepts

- **Organization**: Top-level account containing users, workspaces, and billing
- **Workspace**: Groups queues for logical project separation
- **Queue**: Document processing pipeline with a linked schema; each queue processes documents according to its configured schema
- **Schema**: Defines the structure and fields to extract from documents (sections, datapoints, multivalues/tables)
- **Document**: An uploaded file (PDF, PNG, JPEG, TIFF, XLSX, XLS, DOCX, DOC, HTML)
- **Annotation**: Extracted data from a document, tracking the full processing lifecycle
- **Page**: Individual page within a document
- **Hook/Extension**: Webhook, serverless function, or connector that extends platform behavior
- **Inbox**: Email endpoint that auto-imports documents into a queue
- **Dedicated Engine**: Custom AI model trained for specific document types or use cases
- **Label**: Tags for organizing and filtering annotations

---

## Authentication

### Token-Based Auth

**Login**: `POST /v1/auth/login`
- Parameters: `username` (string, required), `password` (string, required), `max_token_lifetime_s` (integer, optional, default: 162 hours)
- Response: `{"key": "token_string", "domain": "domain_name"}`
- Usage: `Authorization: Bearer {token}` or `Authorization: Token {token}`

**Logout**: `POST /v1/auth/logout`

**Token Exchange**: `POST /v1/auth/token`
- Parameters: `scope` ("default" or "approval"), `max_token_lifetime_s` (max 583200s)
- Response: `{"key": "token", "domain": "domain", "scope": "default"}`

### JWT Authentication

Short-lived JWT tokens can be exchanged for access tokens. Supports EdDSA (Ed25519, Ed448) and RS512 signatures only, max token validity 60 seconds.

**JWT Header**: `alg` (required: "EdDSA" or "RS512"), `kid` (required, ends with `:{Rossum org ID}`), `typ` (optional)

**JWT Payload**: `ver` ("1.0"), `iss` (issuer name), `aud` (target domain URL), `sub` (user email), `exp` (UNIX timestamp, max 60s from now), `email`, `name`, `rossum_org` (org ID), `roles` (optional, for auto-provisioning)

### Single Sign-On (SSO)

OAuth2 OpenID Connect protocol. Redirect URI: `https://<domain>.rossum.app/api/v1/oauth/code`. Email claims use case-insensitive matching.

### Basic Auth

Supported for upload/export endpoints: `Authorization: Basic {base64(username:password)}`

---

## API Conventions

**Base URL**: `https://<domain>.rossum.app/api/v1`

**Clusters and shared extension URLs**: Rossum runs on multiple regional clusters (e.g. `eu2`, `us2`). Shared (built-in) extensions use cluster-specific URL prefixes: `https://shared-{cluster}.{extension-name}.rossum-ext.app/`. For example, on US2: `https://shared-us2.custom-format-templating.rossum-ext.app/`. The SFTP/file-storage export URL follows a different pattern: `https://shared-{cluster}.rossum.app/svc/file-storage-export/api/v1/export`. Always match the cluster prefix to the organization's deployment cluster — using the wrong prefix will fail silently or route to the wrong environment.

**Pagination**: All list endpoints use `page_size` (default: 20, max: 100) and `page` (default: 1)

**Ordering**: `ordering` parameter, prefix with `-` for descending

**Date Format**: ISO 8601 in UTC (e.g., `2018-06-01T21:36:42.223415Z`)

**Rate Limits**: 10 requests/second (general), 10 requests/minute (translate endpoint)

**Metadata**: Most objects support custom `metadata` JSON (up to 4 KB per object)

**File Size Limit**: 40 MB per document, 50 MB for email imports

**Supported Import Formats**: PDF, PNG, JPEG, TIFF, XLSX, XLS, DOCX, DOC, HTML

**Export Formats**: CSV, XML, JSON, XLSX

### Common Response Codes

| Code | Meaning |
|------|---------|
| 200 | Success |
| 201 | Created |
| 400 | Bad request |
| 401 | Unauthorized |
| 403 | Forbidden |
| 404 | Not found |
| 409 | Conflict |
| 429 | Too many requests (check `Retry-After` header) |
| 500 | Server error |

---

## Organizations

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/organizations` | List organizations |
| POST | `/v1/organizations` | Create organization |
| GET | `/v1/organizations/{id}` | Retrieve organization |
| POST | `/v1/organizations/{id}/token` | Generate access token |
| GET | `/v1/organizations/{id}/limits` | Get usage limits |
| GET | `/v1/organizations/{id}/billing` | Get billing info |

---

## Workspaces

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/workspaces` | List workspaces |
| POST | `/v1/workspaces` | Create workspace |
| GET | `/v1/workspaces/{id}` | Retrieve workspace |
| PUT | `/v1/workspaces/{id}` | Update workspace |
| PATCH | `/v1/workspaces/{id}` | Partial update |
| DELETE | `/v1/workspaces/{id}` | Delete workspace |

**Create/Update fields**: `name` (required), `organization` (URL, required), `metadata` (optional, up to 4 KB)

**Filtering**: `organization` (integer)

---

## Queues

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/queues` | List queues |
| POST | `/v1/queues` | Create queue |
| POST | `/v1/queues/from_template` | Create self-contained queue (+ fresh schema/inbox; fresh engine in next-gen mode, shared generic engine with `?legacy=true`) from a queue template; wrapped by the `rossum_create_queue_from_template` MCP tool |
| GET | `/v1/queues/{id}` | Retrieve queue |
| PUT | `/v1/queues/{id}` | Update queue |
| PATCH | `/v1/queues/{id}` | Partial update; wrapped by the `rossum_patch_queue` MCP tool |
| DELETE | `/v1/queues/{id}` | Delete queue — async with a 24h grace window (`?delete_after=0` skips it); wrapped by the `rossum_delete_queue` MCP tool, which also cascade-deletes the queue's sole-referenced schema/inbox/engine |
| POST | `/v1/queues/{id}/duplicate` | Duplicate queue (deep-copies the schema, fresh inbox, shares the engine); wrapped by the `rossum_duplicate_queue` MCP tool |
| POST | `/v1/queues/{id}/import` | Import document |
| GET | `/v1/queues/{id}/export` | Export annotations |
| GET | `/v1/queues/{id}/counts` | Get counts |

### Queue Fields

**Core attributes**: `id`, `url`, `name` (string, required), `workspace` (URL, required), `schema` (URL, required)

**Processing settings**:
- `default_score_threshold` (float 0-1): AI confidence cutoff for automatic field validation; overridable per datapoint
- `engine` (URL, optional): modern custom extraction engine (`/v1/engines/{id}`) — see [Extraction Engines](engines.md#extraction-engines)
- `dedicated_engine` (URL, optional): legacy dedicated ML engine
- `generic_engine` (URL, optional): pretrained generic extraction engine (new queues auto-bind one)
- `locale` (string): Language/region code (e.g., `"en_US"`) affecting UI and extraction
- `automation` (object): Auto-validation behavior settings
- `accepted_mime_types` (array): File types permitted for upload
- `rir_params` (object): Parameters for initializing field values
- `metadata` (object, optional): Custom JSON (max 4 KB)

The three engine properties are mutually exclusive in practice — exactly one is non-null on a healthy queue. A non-null `engine` changes the schema editing rules (see [Extraction Engines](engines.md#extraction-engines)).

**Workflow settings**:
- `confirmation` (object): Criteria for requiring manual confirmation
- `rejection` (object): Rejection workflow settings (enable/disable rejection status)

**Filtering**: `workspace` (integer), `locale` (string)

### Queue Examples

```bash
# List queues in a workspace
curl -H 'Authorization: Bearer TOKEN' \
  'https://<domain>.rossum.app/api/v1/queues?workspace=7540&locale=en_US&ordering=name'

# Create queue
curl -X POST -H 'Authorization: Bearer TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "Invoice Processing",
    "workspace": "https://<domain>.rossum.app/api/v1/workspaces/123",
    "schema": "https://<domain>.rossum.app/api/v1/schemas/456"
  }' \
  'https://<domain>.rossum.app/api/v1/queues'
```

### Export

`GET /v1/queues/{id}/export`

**Parameters**: `status` (filter by annotation status), `format` (`csv`/`xml`/`json`/`xlsx`), `id` (specific annotation IDs, comma-separated), `page_size` (up to 1000 for CSV)

Only fields with `can_export: true` are included.

```bash
curl -H 'Authorization: Bearer TOKEN' \
  'https://<domain>.rossum.app/api/v1/queues/8199/export?status=exported&format=csv&id=319668'
```

---

## Schemas

Schema entity and endpoints, content structure (sections, datapoints, multivalue, tuple), datapoint types and configuration, common `rir_field_names`, a complete example, update behaviour, and the trap that `POST /schemas/validate` returns HTTP 200 for an invalid schema. → **[schemas.md](schemas.md#schemas)**

---

## Documents

The document entity; `original_file_name` filtering matches exact filenames only. → **[annotations.md](annotations.md#documents)**

---

## Annotations

Lifecycle and statuses, endpoints, annotation content (extracted data), object fields, filtering and sideloading (`created_at` / `updated_at` filters are silently ignored), search gotchas, move permissions. → **[annotations.md](annotations.md#annotations)**

---

## Pages

Page objects and `page_data` OCR text / spatial data (`page_numbers` defaults to the first 20 pages, and every limit fails silently). → **[annotations.md](annotations.md#pages)**

---

## Uploads

Uploading documents. → **[annotations.md](annotations.md#uploads)**

---

## Hooks (Extensions)

Hook object fields; webhook, serverless function, connector and job extensions; Store templates and visibility; timeouts and retries; webhook events and the hook-event decision table; operation examples. → **[hooks.md](hooks.md#hooks-extensions)**

---

## Document Splitting Extension

Settings and pitfalls: the queue must be `suggested_edit: "disable"`, `unmatched_pages` defaults to permanent deletion, prefer `text_condition` on batch files. → **[hooks.md](hooks.md#document-splitting-extension)**

---

## Connectors

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/connectors` | List connectors |
| POST | `/v1/connectors` | Create connector |
| GET | `/v1/connectors/{id}` | Retrieve connector |
| PUT | `/v1/connectors/{id}` | Update connector |
| PATCH | `/v1/connectors/{id}` | Partial update |
| DELETE | `/v1/connectors/{id}` | Delete connector |

---

## Inboxes

Email endpoints that auto-import documents into queues.

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/inboxes` | List inboxes |
| POST | `/v1/inboxes` | Create inbox |
| GET | `/v1/inboxes/{id}` | Retrieve inbox |
| PUT | `/v1/inboxes/{id}` | Update inbox |
| PATCH | `/v1/inboxes/{id}` | Partial update |
| DELETE | `/v1/inboxes/{id}` | Delete inbox |

### Inbox Fields

- `name` (string): Display name
- `queue` (string): Associated queue URL
- `email` (string): Inbox email address for receiving documents
- `accepted_mime_types` (array): File format filters
- `bounce_settings` (object): Email bounce handling configuration

**Email field initialization**: Use `rir_field_names` with `"email_header:<id>"` (supported: from, to, reply-to, subject, message-id, date) to populate fields from email metadata.

**Processing**: Incoming emails are scanned for PDF, images, and ZIP archives. Small images (≤100x100 pixels) are auto-ignored.

**Email limits**: 50 MB (raw message with base64 encoding). ZIP archives: 40 MB uncompressed, max 1000 files. Only root-level or first-level directory contents extracted.

```bash
# Create inbox
curl -X POST -H 'Authorization: Bearer TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "Invoice Inbox",
    "queue": "https://<domain>.rossum.app/api/v1/queues/8199",
    "accepted_mime_types": ["application/pdf", "image/*"]
  }' \
  'https://<domain>.rossum.app/api/v1/inboxes'
```

---

## Emails

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/emails` | List emails |
| GET | `/v1/emails/{id}` | Retrieve email |
| PUT | `/v1/emails/{id}` | Update email |
| PATCH | `/v1/emails/{id}` | Partial update |
| POST | `/v1/emails/import` | Import (simulate an inbound) email — async, fires the `email.received` pipeline; wrapped by the `rossum_import_email` MCP tool |
| POST | `/v1/emails/{id}/send` | Send email |
| GET | `/v1/emails/counts` | Get counts |

---

## Email Templates

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/email_templates` | List templates |
| POST | `/v1/email_templates` | Create template |
| GET | `/v1/email_templates/{id}` | Retrieve template |
| PUT | `/v1/email_templates/{id}` | Update template |
| PATCH | `/v1/email_templates/{id}` | Partial update |
| DELETE | `/v1/email_templates/{id}` | Delete template |
| POST | `/v1/email_templates/{id}/render` | Render with annotation data |

---

## Users

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/users` | List users |
| POST | `/v1/users` | Create user |
| GET | `/v1/users/{id}` | Retrieve user |
| GET | `/v1/users/me` | Current user |
| PUT | `/v1/users/{id}` | Update user |
| PATCH | `/v1/users/{id}` | Partial update (assign queues, change role via `groups`, deactivate); wrapped by the `rossum_patch_user` MCP tool — `queues`/`groups` replace the full list, not additive |
| DELETE | `/v1/users/{id}` | Delete user — **works** (204 + tombstone, see below); deliberately not wrapped as an MCP tool, so from Claude Code deactivate with `is_active=false` instead |
| POST | `/v1/users/{id}/set_password` | Set password |

### User Fields

- `id` (integer): Unique identifier
- `username` (string): Login email
- `email` (string): User email address
- `first_name`, `last_name` (string): Display name
- `role` (string): User role assignment
- `groups` (array): Group memberships (organization groups)
- `is_active` (boolean): Account enabled/disabled
- `metadata` (object): Custom JSON (max 4 KB)
- `max_token_lifetime_s` (integer): Token expiration duration

Users can be auto-provisioned through SSO with roles specified in the JWT `roles` array.

**Deleting vs. deactivating.** `DELETE /v1/users/{id}` is a real, working endpoint: it returns
**HTTP 204** and leaves a tombstone — the user object remains readable with `deleted: true`
rather than vanishing. It is simply **not wrapped by the `rossum-api` MCP server** (`not_planned`
in `api-coverage.md` describes *tool coverage*, never API availability — see that file's legend).
Deactivation (`PATCH {"is_active": false}`) remains the recommended retirement path because it is
reversible and preserves the user's audit trail and annotation attribution intact; reach for the
raw DELETE only when a hard delete is actually required.

### Memberships

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/memberships` | List memberships |
| POST | `/v1/memberships` | Create membership |
| GET | `/v1/memberships/{id}` | Retrieve membership |
| PUT | `/v1/memberships/{id}` | Update membership |
| PATCH | `/v1/memberships/{id}` | Partial update |
| DELETE | `/v1/memberships/{id}` | Delete membership |

Memberships control user access to workspaces and organizations.

```bash
# Create user
curl -X POST -H 'Authorization: Bearer TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{
    "username": "user@example.com",
    "email": "user@example.com",
    "first_name": "John",
    "last_name": "Doe"
  }' \
  'https://<domain>.rossum.app/api/v1/users'
```

---

## Rules and Triggers

### Rules

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/rules` | List rules |
| POST | `/v1/rules` | Create rule |
| GET | `/v1/rules/{id}` | Retrieve rule |
| PUT | `/v1/rules/{id}` | Update rule |
| PATCH | `/v1/rules/{id}` | Partial update |
| DELETE | `/v1/rules/{id}` | Delete rule |

**Rule actions** (`type`): `show_message`, `add_automation_blocker`, `show_hide_field`, `show_field`, `hide_field`, `add_validation_source` (all `validation`-only), plus `send_email`, `change_queue`, `change_status`, `add_label`, `remove_label`, `add_remove_label`, `exclude_from_training` and `custom`. Each action names an `event`: `validation`, `annotation_imported`, `annotation_confirmed`, `annotation_exported`, or the rule-only outcome events `annotation_import_succeeded`, `annotation_import_failed`, `annotation_export_succeeded`, `annotation_export_failed`. Which type accepts which event: `business-rules-reference` → *Rule events*.

**Queue attachment**: the create/update field is `queues` — a list of queue **URLs**. `queue_ids` is a parameter of the MCP wrappers (`rossum_create_rule` / `rossum_patch_rule`), which expand it into `queues` URLs before sending; it is not an API field. A raw `POST /v1/rules` carrying `queue_ids` was observed being accepted with the unknown key ignored, creating a rule with `queues: []` — attached to nothing. Read `queues` back after any raw create.

**Rule conditions**: Field value matches/contains, numerical comparisons, date ranges, AND/OR logic.

For the Rule *feature* in depth — `trigger_condition` + `actions[]`, FIRE-vs-PASS polarity, lifecycle, and the legacy Business Rules Validation extension — see the `business-rules-reference` skill. The `trigger_condition` expression language itself lives in `txscript-reference`.

### Triggers

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/triggers` | List triggers |
| POST | `/v1/triggers` | Create trigger |
| GET | `/v1/triggers/{id}` | Retrieve trigger |
| PUT | `/v1/triggers/{id}` | Update trigger |
| PATCH | `/v1/triggers/{id}` | Partial update |
| DELETE | `/v1/triggers/{id}` | Delete trigger |

**Trigger events**: `annotation.started`, `annotation.confirmed`, `annotation.rejected`, `annotation.exported`, `field.changed`, `status.changed`

---

## Approval Workflows

Approval workflows route documents through an ordered chain of decision steps before export (model: workflow → ordered `workflow_steps` → `workflow_runs`). Each step has its own approvers, condition, type, and mode.

For the verified read-only API vs. the unverified write endpoints, the real `workflow_step` fields, and the safe `prd2`-based procedure for changing a workflow, see the `approval-workflows-reference` skill.

---

## Extraction Engines

Engine entity and engine fields, binding rules on engine-bound queues, converting a queue to / reverting from a custom engine, deletion semantics, choosing an engine. → **[engines.md](engines.md#extraction-engines)**

---

## Dedicated Engines

Legacy dedicated engines and generic engines. → **[engines.md](engines.md#dedicated-engines)**

---

## Labels

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/labels` | List labels |
| POST | `/v1/labels` | Create label |
| POST | `/v1/labels/apply` | Bulk add/remove labels on annotations; wrapped by the `rossum_apply_labels` MCP tool |
| GET | `/v1/labels/{id}` | Retrieve label |
| PUT | `/v1/labels/{id}` | Update label |
| PATCH | `/v1/labels/{id}` | Partial update |
| DELETE | `/v1/labels/{id}` | Delete label |

Labels can be added/removed on annotations for tagging and filtering. Bulk-tagging from a Claude session goes through `rossum_apply_labels` (add + remove in one call, many annotations at once); applying labels from inside a hook uses a raw POST to `/v1/labels/apply` (see the txscript-reference pattern). Either way the label definition must already exist — `apply` attaches, it never creates.

---

## Automation

### AI Confidence & Auto-validation

`score_threshold` on datapoints controls automatic validation. If AI confidence exceeds the threshold, the field is auto-validated. Falls back to queue's `default_score_threshold` if not set on the datapoint.

### Automation Blockers

Track reasons preventing full automation:

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/automation_blockers` | List blockers |
| GET | `/v1/automation_blockers/{id}` | Retrieve blocker |

**A blocker is not in the `content/validate` response body.** That response carries `messages[]`
and `matched_trigger_rules`; the blocker lives on the annotation. So a validate response with no
message is not evidence that nothing is blocking automation — hidden-field errors, among others,
show up only on the blocker.

From Claude Code, the one-call route is `rossum_get_annotation` (or `rossum_refire_annotation`),
which resolves the blocker and projects its entries as `blocker.items`. Over raw HTTP the route is
`GET /v1/annotations/{id}` → follow the annotation's `automation_blocker` URL → read the entries
under **`content`**. Note the key: the blocker resource nests its entries under `content`, not under
the `results` key that collection endpoints use and not under `items`, which is the MCP projection's
own name for them.

The per-entry `detail` envelope differs from the one in a validate response's `messages[]` — see
`business-rules-reference` → *Verifying a rule actually fired*.

---

## Audit Logs

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/audit_logs` | List audit logs — `rossum_list_audit_logs` |
| POST | `/v1/audit_logs/retrieve` | Load archived records so the list can return them — `rossum_retrieve_archived_audit_logs` |

Admin or organization group admin only, and the feature must be enabled on the org — an admin
getting `403 permission_denied` on every query means it is off. A non-admin can still read one
annotation's history (`object_type=annotation` plus that `object_id`).

Each record carries `timestamp`, `username`, `object_type`, `object_id`, `action`, and a
`content` block with the request's `path`, `method`, `request_id` and `status_code` — **not** the
values that changed. Live records also carry `source_type` / `source_details`. Records come
oldest-first.

**Filtering**: `object_type` (required: `document`, `annotation`, `user`), `object_id`, `action`
(comma-separated), `username`, `timestamp_after` / `timestamp_before`, `recent_only`. The
documented annotation action is `update-status`, but live records also show `annotation-start`,
`annotation-cancel` and `update` (a plain `PATCH`) — list unfiltered first when unsure what an
org records.

**Archived records.** Older records are archived and are not listable until loaded. A query that
touches unloaded archived records fails with `400` code `archive_not_loaded` (the body carries a
`retrieve` link); `recent_only=true` skips archived records instead. Loading is
`POST /audit_logs/retrieve` with the same filters, scoped to an `object_id` or to both timestamps
at most 31 days apart: it starts a `retrieve_audit_log` task, and once that succeeds the list
query works. Loaded records stay for 7 days, and each org can hold only a limited volume at
once — scope retrievals narrowly.

Audit logs cover **runtime** objects only — `document`, `annotation`, `user`. For changes to
**configuration** objects, use the configuration changelog below.

---

## Configuration Changelog

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/configuration_changelog` | Version history of configuration objects |

The config-side complement to audit logs: one entry per version of a `hook`, `schema`, `queue`,
`rule`, `email_template`, `trigger`, or `workspace`. Each entry carries `version_id`,
`version_event` (create/update/delete), `changed_fields`, `modifier_id`, `version_created_at`,
and optionally the full object `snapshot`. Newest-first by `version_id`. Admin or organization
group admin only — 403 otherwise.

Use it to answer "who changed this schema", "when did this hook last change", and "what changed
just before this queue broke" — the questions that used to require diffing a prd2 pull against
git history.

**Filtering**: `object_type`, `object_id`, `version_event`, `changed_fields` and `modifier_id`
accept a comma-separated list for multiple values (`changed_fields` matches entries where ANY of
the named fields changed), and so does `version_id`. Single-valued: `version_id_range_min` /
`version_id_range_max` (integers), `version_created_at_after` / `_before` (one instant each), and
`q` (one free-text term, searched across the entry including the snapshot).

> **`include_snapshot` is expensive.** Snapshots are excluded by default for a reason: one
> real schema snapshot measured **~108 kB** — all but ~180 bytes of the entry. Always list entries
> first, then request the snapshot for a single `version_id`. The
> `rossum_list_configuration_changelog` tool enforces this — it refuses `include_snapshot`
> without a `version_id` and caps snapshot mode at 3 entries.

---

## Hook Logs

Reading hook logs. → **[hooks.md](hooks.md#hook-logs)**

---

## TxScript & Formula Fields

TxScript is Rossum's Python-flavored expression language, used in schema-field formulas (datapoints of type `formula`), serverless function hooks, and native Rule `trigger_condition`s. Formula fields compute derived values automatically; serverless functions run custom logic on hook events.

> **Editing rule:** edit `formulas/<field_id>.py` (formulas) or the `.py` next to a hook's JSON (serverless) — never the `formula`/`code` field in JSON; `prd2` does the round-trip.

For the full reference — field/annotation access, helpers (`is_set`/`is_empty`/`default_to`), messaging, line-item `all_values`, the serverless `rossum_hook_request_handler` payload and `TxScript` API, formula constraints, and best practices — see the `txscript-reference` skill.

> **A plain queue move does not recompute formulas.** A `PATCH` of `queue` + `schema` carries the values computed by the *source* schema across untouched; the target schema's formula for the same `schema_id` does not evaluate until something validates the annotation. This is exploitable (formula on the source, plain `data` field on the target = a value that survives the hop with no hook) and it is a trap (a formula field on a moved document is not necessarily current). See `txscript-reference` → *A queue move does NOT recompute formulas*.

---

## Reasoning Fields

A reasoning field is an ordinary datapoint (`type` `string` / `number` / `date` / `enum`) marked by
**`ui_configuration.type: "reasoning"`**, carrying `prompt` and `context`; an AI model computes its
value from the fields named in `context` — never from the document itself. Feature-gated (formula +
reasoning fields; the `memory` block also needs *memory fields*) and billed separately; the schema
API does **not** enforce the reasoning gate.

Read **[reasoning-fields.md](reasoning-fields.md)** before designing, debugging or testing one. The
traps it covers:

- Earlier answers are reused by three mechanisms; **confirmed-value reuse is always on and ignores
  the prompt**, so a prompt edit can look ineffective on a queue with history — test on unseen
  inputs (a queue copy).
- `number` / `date` values must be a plain decimal / `YYYY-MM-DD` and are stored in
  `normalized_value`.
- The prompt is read as an f-string: `{field.<id>}` inserts values; any other brace (e.g. example
  JSON) sends the text verbatim with no values and no error.
- ~16,000-character total input limit (`invalid_input`), ~1,000-token response cap
  (`max_tokens_reached`); all inputs empty → no AI call.

---

## Master Data Hub

The Master Data Hub (Rossum Store: "Data matching v2") matches extracted data against uploaded reference datasets (vendors, GL codes, POs, customers) using MongoDB-style queries run in sequence, writing results into **enum** schema fields. Supports `.json`/`.xml`/`.csv`/`.xlsx`, exact and fuzzy matching, result actions for zero/one/multiple matches, and cascaded configs that reference earlier matches.

For dataset CRUD and the API, the hook configuration model (MatchConfig, mapping, result actions, query cascades), query-design rules, score normalization, and worked examples, see the `mdh-reference` skill.

## Business Rules Validation

Rossum validates extracted data and blocks automation two ways: **native Rossum Rules** (the `/v1/rules` entity — `trigger_condition` + `actions[]`) and the **legacy Business Rules Validation Store extension** (a `checks[]` config with its own curly-brace expression engine). Both run at validation time to surface messages and block confirmation/automation of invalid documents.

For both implementations — the native Rule entity, actions, and FIRE-vs-PASS polarity; the legacy extension's `checks[]` config and its expression engine; and how to choose — see the `business-rules-reference` skill. (The native Rule `trigger_condition` is written in TxScript — see `txscript-reference`.)

## Duplicate Detection

Detects duplicate documents based on configurable rules. Available in Rossum Store.

**Three rule types**:
1. **Field**: Compares specific datapoint schema IDs (e.g., `document_id`)
2. **Filename**: Matches based on document filenames
3. **Relation**: Identifies duplicates through file hash

**Scope levels**: Queue, Workspace, or Organization

**Status filtering**: Rules can target documents in specific states (`to_review`, `confirmed`, `exported`, etc.)

**Matching logic**: Rules can be combined with AND/OR: `["1and2", "3"]` means "(rule 1 AND rule 2) OR rule 3"

**Actions**: When duplicates detected, can fill fields (e.g., set `is_rossum_duplicate` to true)

**Trigger events**: `annotation_content` with actions `initialize`, `started`, `user_update`, `updated`

---

## Built-in Extensions (Rossum Store)

Copy & Paste and Find & Replace (deprecated), Value Mapping, Line Items Grouping, Automation Unblocker. → **[hooks.md](hooks.md#built-in-extensions-rossum-store)**

---

## Export Pipeline

Rossum delivers structured output two ways. The **legacy export pipeline** chains separate extensions via run-after (Custom Format Templating Purge → Custom Format Templating → REST API Export → Data Value Extractor → Export Evaluator → SFTP/S3 Export). The modern **Request Processor** consolidates these into a single JSON-configured hook and is preferred for new builds.

For the Request Processor (stages, templating, auth, response handlers, SFTP export, migration from Pipeline v1), see the `export-pipeline-reference` skill. To author the legacy Custom Format Templating (Jinja2) templates, see the `render-export-template` skill.

## SFTP & S3 Import/Export

Rossum integrates with file storage via Store extensions: **imports** ("Import Master Data From SFTP/S3", "Import Documents From SFTP/S3"; scheduled trigger) and **export** ("Export To SFTP/S3"). Configuration is JSON — credentials (host, port, auth type), import rules (dataset names, formats, regex patterns), and result actions (archive/failed directories). Endpoints are region-specific (EU1/EU2/US/JP).

For the **export** side via the Request Processor's `file-storage-export` service (credentials, export rules, filename templates), see the `export-pipeline-reference` skill. The **import** extensions are not yet covered by a dedicated pack — configure them per the overview above.

## Structured Formats Import

Structured Formats Import (SFI) processes non-visual documents (XML, JSON, e-invoices) by extracting data with XPath/JMESPath selectors and rendering a PDF for review. It runs as a webhook extension on `upload.created` and requires the relevant structured MIME types to be enabled.

For end-to-end setup, field mapping, value transformations, PDF rendering, and production e-invoicing examples (ZUGFeRD, X-Rechnung), see the `sfi-reference` skill — including SFI's own `split_selectors` document splitting, which splits one structured file by selector. For page-based splitting of a scanned batch, see the `Document Splitting Extension` section above; the two are unrelated mechanisms.

## Embedded Mode

Rossum's validation interface can be embedded in third-party applications via:
- `POST /v1/annotations/{id}/start_embedded` — Launch embedded annotation
- `POST /v1/annotations/{id}/create_embedded_url` — Generate temporary URL

Useful when out-of-the-box Rossum dashboards don't fit the use case.

---

## Sandboxes

Sandboxes enable isolated development and deployment workflows. Paid feature requiring Rossum Sales involvement.

**Tooling**: `deployment-manager` CLI (`prd2` command) from GitHub.

**Key commands**: `deploy` (source → target), `pull` (download objects locally), `push` (update local → Rossum), `init` (create project), `purge` (delete objects)

**Configuration**: `credentials.yaml` with API token, region-specific API URLs.

**Workflow**: Develop in sandbox organization → test → deploy to production via `prd2 deploy`.

---

## Integrations

Pre-built integrations available for: **SAP**, **Coupa**, **NetSuite**, **Workday**, **Microsoft Dynamics**, **Oracle**, **Xero**, **QuickBooks**.

Integration architecture supports low-code extensions, editable code, and turnkey integrations via microservices.

---

## Schema Field Templates

Copy-ready datapoint templates: captured string, MDH-matched enum (every MDH-populated field must be an enum), formula field. → **[schemas.md](schemas.md#schema-field-templates)**

---

## Memorization Extension Settings

The memorization extension saves user corrections to a Data Storage collection for future automatic matching. Configuration stored in `hook.settings`:

```json
{
  "collection_name": "_collection_memorization_test",
  "datapoints_to_save": [
    {"schema_id": "natural_key_field", "is_natural_key": true},
    {"schema_id": "primary_key_field", "is_primary_key": true},
    {"schema_id": "line_item.nested_field", "alias": "flat_alias"}
  ],
  "unwind": "line_item",
  "skip_record_insert": [
    [{"schema_id": "field_id", "operator": "$eq", "value": ""}]
  ],
  "skip_automated_annotations": true
}
```

**Key fields:**
- `is_natural_key`: dedup key — the combination of all natural keys determines uniqueness
- `is_primary_key`: if this value changes for the same natural key, the record is replaced
- `unwind`: splits line items into individual records (one memorization record per line)
- `skip_record_insert`: OR of AND condition groups — skip when any group fully matches
- `skip_automated_annotations`: do not memorize corrections from fully automated annotations
- Operators: `$eq`, `$ne`, `$gt`, `$gte`, `$lt`, `$lte`, `$in`, `$nin`

---

## Export Mapping (Jinja2)

The legacy Custom Format Templating export step renders a Jinja2 template into the file a downstream system ingests (CSV, XML, EDI, custom JSON). Header fields are `{{ field.schema_id }}`; line items iterate with `{% for item in field.line_items %}`; standard Jinja2 conditionals and filters (`| default(0, true)`, `| tojson`, `| upper`, `| lower`) apply.

To author, render, and debug these templates against a real annotation, see the `render-export-template` skill. For the modern JSON-stage alternative, see `export-pipeline-reference`.

## Document Sorting

The document sorting extension routes documents to different queues based on field values. It watches a formula field (`document_sorting_target_queue`) and applies rules that map values to target queues:

```json
{
  "value": "17",
  "target_queue": 2582637,
  "target_status": "importing",
  "trigger_status": "to_review"
}
```

- `value`: the formula field value that triggers this rule
- `target_queue`: queue ID to move the document to
- `target_status`: status in the target queue after move (`"importing"` to re-extract, `"to_review"` to keep existing data — and *keeping* the data means the target schema's **formulas do not run**; see `txscript-reference` → *A queue move does NOT recompute formulas*)
- `trigger_status`: the document must be in this status for the rule to fire

**Reimport gotcha:** When `target_status` is `"importing"`, the document is re-extracted by the AI engine in the destination queue, which **resets all annotation data points** (field values, messages, etc.). To preserve field values across a reimport move, implement a Store/Restore data points hook pair: (1) a hook on the source queue saves critical field values to `annotation.metadata` before the move, and (2) a hook on the destination queue reads them back from metadata after reimport completes. Without this, any values set by formulas, matching, or manual corrections in the source queue will be lost.
