# Rossum.ai Complete Reference

## Contents

- Platform Overview
- Authentication
- API Conventions
- Organizations
- Workspaces
- Queues
- Schemas
- Documents
- Annotations
- Pages
- Uploads
- Hooks (Extensions)
- Document Splitting Extension
- Connectors
- Inboxes
- Emails
- Email Templates
- Users
- Rules and Triggers
- Approval Workflows
- Extraction Engines
- Dedicated Engines
- Labels
- Automation
- Audit Logs
- Configuration Changelog
- Hook Logs
- TxScript & Formula Fields
- Reasoning Fields
- Master Data Hub
- Business Rules Validation
- Duplicate Detection
- Built-in Extensions (Rossum Store)
- Export Pipeline
- SFTP & S3 Import/Export
- Structured Formats Import
- Embedded Mode
- Sandboxes
- Integrations
- Schema Field Templates
- Memorization Extension Settings
- Export Mapping (Jinja2)
- Document Sorting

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
- `engine` (URL, optional): modern custom extraction engine (`/v1/engines/{id}`) — see [Extraction Engines](#extraction-engines)
- `dedicated_engine` (URL, optional): legacy dedicated ML engine
- `generic_engine` (URL, optional): pretrained generic extraction engine (new queues auto-bind one)
- `locale` (string): Language/region code (e.g., `"en_US"`) affecting UI and extraction
- `automation` (object): Auto-validation behavior settings
- `accepted_mime_types` (array): File types permitted for upload
- `rir_params` (object): Parameters for initializing field values
- `metadata` (object, optional): Custom JSON (max 4 KB)

The three engine properties are mutually exclusive in practice — exactly one is non-null on a healthy queue. A non-null `engine` changes the schema editing rules (see [Extraction Engines](#extraction-engines)).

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

Schemas define what data gets extracted from documents.

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/schemas` | List schemas |
| POST | `/v1/schemas` | Create schema |
| GET | `/v1/schemas/{id}` | Retrieve schema |
| PUT | `/v1/schemas/{id}` | Update schema |
| PATCH | `/v1/schemas/{id}` | Partial update |
| DELETE | `/v1/schemas/{id}` | Delete schema |
| POST | `/v1/schemas/validate` | Validate schema content without saving (dry-run); wrapped by the `rossum_validate_schema` MCP tool — pass the schema `id` in the body to enable engine-binding checks. **Returns HTTP 200 whether the schema is valid or not** — see below |

### `POST /schemas/validate` returns HTTP 200 for an INVALID schema

The endpoint reports rejections **in the response body, not in the status code**. A valid schema
returns `200 {}`; an invalid one *also* returns `200`, with an error tree as the body. A
`resp.raise_for_status()` / `if status == 200: ok` check therefore passes straight over a
rejection and you push the broken schema anyway.

**Assert that the body is empty.** That is the whole validity test:

```python
errors = post(f"{base}/api/v1/schemas/validate", {"content": content, "id": schema_id})
assert not errors, errors        # {} == valid; anything else == rejected
```

The error tree mirrors the submitted content **positionally** — a per-section list, then
per-child index, then per-attribute messages:

```json
{"content": [{}, {}, {"children": {"14": {"prompt": ["This attribute is not allowed for this type of field."]}}}]}
```

Read it as: the **third** entry of `content` (index 2 — i.e. the third section in the tree you
submitted), its child at index **14**, attribute **`prompt`**. The empty `{}` entries are the
sections that passed — placeholders that keep the positions aligned, not findings. So never treat
the list length as an error count, and always resolve an index back to your own submitted
`content` to learn which field it is; the response carries no `schema_id`.

Two leftover-attribute cases that trigger this and are easy to create by editing a field's type
in place:

- **`prompt` / `context` on a non-reasoning field.** These are only legal while
  `ui_configuration.type` is `reasoning`. Change the type away from `reasoning` and the
  attributes must be deleted in the same edit.
- **A leftover `formula` on a non-formula field.** Same shape: convert a `formula` field to
  `data` or `captured` and the `formula` property has to go with it. Prefer `data` for a field
  that a hook or a carried value populates — on an engine-bound queue, `captured` additionally
  requires a matching engine field to exist first (see *Binding rules on engine-bound queues*),
  so switching to `captured` can trade one validation error for another.

The `rossum_validate_schema` MCP tool already normalizes this — it returns
`{"valid": <body is empty>, "errors": <body>}`, so read `valid`, not the transport status. The
trap is only there when you call the endpoint directly.

Two further measured traps of `PATCH /schemas/{id}`: **unknown or misspelled keys are silently
dropped** (HTTP 200) and `validate` returns `{}` for them, so a typo passes the dry-run and
vanishes on write — only a sent-vs-landed comparison catches it (`rossum_patch_schema`'s
`content_integrity`, which also lists the defaults the API injects: `rir_field_names`,
`default_value`, section `icon`); and **`content: []` is accepted and empties the schema**. Real
schemas mostly exceed 1,000 lines of JSON — use `rossum_get_schema` `out_file_path` to pull the
object to a file, edit it there, and pass `content_file_path` to validate and patch.

### Schema Content Structure

Schemas consist of **sections** containing **datapoints** (header fields) and **multivalues** (tables/line items).

**Common attributes** (all schema objects):
- `category`: "section", "datapoint", "multivalue", or "tuple"
- `id`: Unique identifier (max 50 chars)
- `label`: Display name
- `hidden`: Hide from UI (default: false). **This is the schema-level default, not the effective state** — show/hide extensions and `show_hide_field` rule actions change a field's visibility per document at validation time. A field's effective visibility matters beyond the UI: a rule's `show_message` anchored on a field that is hidden *at validation time* does not surface at all — not in the UI and not in the validate response (see `business-rules-reference` → *Verifying a rule actually fired*)
- `disable_prediction`: Disable AI extraction (default: false)

### Datapoint (Field) Types with Examples

**String field**:
```json
{
  "category": "datapoint",
  "id": "document_id",
  "label": "Invoice ID",
  "type": "string",
  "rir_field_names": ["document_id"],
  "constraints": {
    "length": {"max": 16, "min": null},
    "regexp": {"pattern": "^INV[0-9]+$"},
    "required": false
  },
  "default_value": null
}
```

**Number field**:
```json
{
  "category": "datapoint",
  "id": "item_quantity",
  "type": "number",
  "label": "Quantity",
  "format": "#,##0.#"
}
```

**Date field**:
```json
{
  "category": "datapoint",
  "id": "item_delivered",
  "type": "date",
  "label": "Delivered",
  "format": "MM/DD/YYYY"
}
```

**Enum field**:
```json
{
  "category": "datapoint",
  "id": "document_type",
  "type": "enum",
  "label": "Document Type",
  "options": [
    {"label": "Invoice Received", "value": "21"},
    {"label": "Receipt", "value": "23"}
  ],
  "enum_value_type": "number",
  "default_value": "21"
}
```

**Button** (`popup_url`, `can_obtain_token`), **Formula** (calculated from other fields), **Reasoning** (AI-generated from prompt and context) are also supported.

### Datapoint Configuration

- `rir_field_names` (array): Sources for field values (AI extraction, upload, email). Supports prefixes:
  - `"document_id"` — AI-extracted field
  - `"upload:my_field_id"` — User-provided value during upload
  - `"edit:my_field_id"` — User-provided value via edit endpoint
  - `"email_header:subject"` — Email header (from, to, reply-to, subject, message-id, date)
  - `"email_body:text_html"` — HTML email body
- `default_value`: Fallback if extraction unavailable
- `constraints`: `length` (min/max), `regexp` (pattern), `required`
- `score_threshold` (float 0-1): AI confidence threshold for auto-validation
- `can_export` (boolean): Whether included in export
- `can_collapse` (boolean): For tabular fields in UI
- `ui_configuration.type`: `captured`, `data`, `manual`, `formula`, `reasoning`
- `ui_configuration.edit`: `enabled`, `enabled_without_warning`, `disabled`

### Common `rir_field_names` (AI Extraction Sources)

**Identifiers**: `document_id`, `customer_id`, `order_id`, `account_num`, `iban`, `bic`, `bank_num`

**Dates**: `date_issue`, `date_due`, `date_delivery`, `date_performance`

**Parties**: `sender_name`, `sender_address`, `sender_ic`, `sender_dic`, `recipient_name`, `recipient_address`, `recipient_ic`, `recipient_dic`

**Amounts**: `amount_total`, `amount_due`, `amount_paid`, `amount_total_tax`, `amount_total_base`, `amount_rounding`

**Document attributes**: `currency`, `document_type`, `language`, `payment_method_type`

**Line item columns**: `item_description`, `item_quantity`, `item_amount_total`, `item_amount_base`, `item_amount_tax`, `item_tax_rate`, `item_uom`, `item_code`, `item_other`

**Tax details**: `tax_detail_rate`, `tax_detail_base`, `tax_detail_tax`, `tax_detail_total`, `tax_detail_code`

### Multivalue (Table Container)

- `children`: Nested datapoint or tuple
- `min_occurrences` / `max_occurrences`: Row count limits
- `grid.row_types`: Classify rows (header, data, footer)
- `grid.default_row_type`: Default classification
- `grid.row_types_to_extract`: Which rows to include in export

### Tuple (Table Row)

- `children`: Array of datapoints in the row
- `rir_field_names`: AI field sources for the row

### Complete Schema Example

```json
[
  {
    "category": "section",
    "id": "invoice_info_section",
    "label": "Basic Information",
    "children": [
      {
        "category": "datapoint",
        "id": "document_id",
        "label": "Invoice Number",
        "type": "string",
        "rir_field_names": ["document_id"]
      },
      {
        "category": "datapoint",
        "id": "date_issue",
        "label": "Issue Date",
        "type": "date",
        "format": "YYYY-MM-DD",
        "rir_field_names": ["date_issue"]
      }
    ]
  },
  {
    "category": "section",
    "id": "amounts_section",
    "label": "Amounts",
    "children": [
      {
        "category": "datapoint",
        "id": "amount_total",
        "label": "Total Amount",
        "type": "number",
        "format": "#,##0.00",
        "rir_field_names": ["amount_total"]
      },
      {
        "category": "multivalue",
        "id": "line_items",
        "label": "Line Items",
        "rir_field_names": ["line_items"],
        "min_occurrences": 0,
        "max_occurrences": 1000,
        "children": {
          "category": "tuple",
          "id": "line_item",
          "rir_field_names": ["line_items"],
          "children": [
            {
              "category": "datapoint",
              "id": "item_description",
              "label": "Description",
              "type": "string",
              "rir_field_names": ["item_description"]
            },
            {
              "category": "datapoint",
              "id": "item_quantity",
              "label": "Quantity",
              "type": "number",
              "rir_field_names": ["item_quantity"]
            },
            {
              "category": "datapoint",
              "id": "item_amount_total",
              "label": "Amount",
              "type": "number",
              "format": "#,##0.00",
              "rir_field_names": ["item_amount_total"]
            }
          ]
        }
      },
      {
        "category": "multivalue",
        "id": "vat_details",
        "label": "VAT Details",
        "rir_field_names": ["tax_details"],
        "children": {
          "category": "tuple",
          "id": "vat_detail",
          "children": [
            {
              "category": "datapoint",
              "id": "vat_detail_rate",
              "label": "VAT Rate",
              "type": "number",
              "rir_field_names": ["tax_detail_rate"],
              "format": "# ##0.#"
            }
          ]
        }
      }
    ]
  }
]
```

### Schema Update Behavior

Data values are preserved when: adding/removing fields, reordering fields, moving fields between sections, converting single fields to multivalues, changing tuple membership, updating labels/formats/constraints/enum options. The `category` and `schema_id` must remain unchanged for data preservation.

---

## Documents

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/documents` | List documents |
| POST | `/v1/documents` | Create document |
| GET | `/v1/documents/{id}` | Retrieve document |
| PATCH | `/v1/documents/{id}` | Partial update |
| GET | `/v1/documents/{id}/content` | Get file content |
| DELETE | `/v1/documents/{id}` | Delete document |

**Attributes**: `id`, `url`, `s3_name`, `mime_type`, `arrived_at`, `original_file_name`, `content` (file URL), `metadata`, `annotations` (array of URLs)

**Supported formats**: PDF, PNG, JPEG, TIFF, XLSX, XLS, DOCX, DOC, HTML (max 40 MB)

### `original_file_name` filtering only matches exact filenames

`GET /v1/documents` accepts `original_file_name__startswith` and `original_file_name__contains`
but silently ignores both — the endpoint returns HTTP 200 with every document in the
organization, not a filtered subset, rather than erroring or narrowing the result. **Measured:**
a `original_file_name__contains` query returned all 4,694,856 documents in the organization.
Only the exact-match form (`original_file_name=<name>`) actually filters.

---

## Annotations

Annotations represent extracted data from documents and track the full processing lifecycle.

### Annotation Lifecycle

```
                                ┌──────────┐
                         ┌─────│ importing │
                         │     └──────────┘
                         │           │
                         │     ┌─────▼──────┐
              ┌──────────┤     │ to_review   │◄─────────────────────┐
              │          │     └─────┬───────┘                      │
              │          │           │                               │
         ┌────▼─────┐   │     ┌─────▼──────┐    ┌────────────┐     │
         │ failed_   │   │     │ reviewing  │───►│ confirmed  │     │
         │ import    │   │     └────────────┘    └─────┬──────┘     │
         └──────────┘   │                              │            │
                         │     ┌────────────┐    ┌─────▼──────┐     │
                         │     │ rejected   │    │in_workflow  │     │
                         │     └────────────┘    └─────┬──────┘     │
                         │                              │            │
                         │                        ┌─────▼──────┐     │
                         │                        │ exporting  │─────┘
                         │                        └─────┬──────┘  (on failure)
                         │                              │
                         │                        ┌─────▼──────┐
                         │                        │ exported   │
                         │                        └────────────┘
                         │
                    ┌────▼─────┐    ┌──────────┐
                    │postponed │    │ deleted   │──► purged
                    └──────────┘    └──────────┘
```

**Status descriptions**:

| Status | Description |
|--------|-------------|
| `created` | Manually created, awaiting import |
| `importing` | AI engine actively extracting data |
| `failed_import` | Processing error (malformed file, etc.) |
| `split` | Divided into multiple documents |
| `to_review` | Extraction complete, awaiting validation |
| `reviewing` | User actively validating |
| `confirmed` | User validated and confirmed |
| `rejected` | User declined annotation |
| `in_workflow` | Processing through automated workflows (content locked) |
| `exporting` | Awaiting connector completion |
| `exported` | Successfully exported (terminal state) |
| `failed_export` | Connector returned error |
| `postponed` | User deferred processing |
| `deleted` | Marked for deletion |
| `purged` | Metadata-only retention (irreversible) |

### Annotation Endpoints

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/annotations` | List annotations |
| POST | `/v1/annotations` | Create annotation |
| GET | `/v1/annotations/{id}` | Retrieve annotation |
| PUT | `/v1/annotations/{id}` | Update annotation |
| PATCH | `/v1/annotations/{id}` | Partial update |
| DELETE | `/v1/annotations/{id}` | Delete annotation |
| POST | `/v1/annotations/{id}/copy` | Copy annotation |
| POST | `/v1/annotations/{id}/start` | Start annotation |
| POST | `/v1/annotations/{id}/confirm` | Confirm annotation |
| POST | `/v1/annotations/{id}/cancel` | Cancel annotation |
| POST | `/v1/annotations/{id}/approve` | Approve annotation |
| POST | `/v1/annotations/{id}/reject` | Reject annotation |
| POST | `/v1/annotations/{id}/assign` | Assign to user |
| POST | `/v1/annotations/{id}/postpone` | Switch to postponed |
| POST | `/v1/annotations/{id}/switch_to_deleted` | Switch to deleted |
| POST | `/v1/annotations/{id}/rotate` | Rotate pages |
| POST | `/v1/annotations/{id}/edit` | Edit annotation |
| POST | `/v1/annotations/{id}/split` | Split annotation |
| POST | `/v1/annotations/{id}/validate` | Validate content |
| POST | `/v1/annotations/{id}/purge` | Purge deleted |
| GET | `/v1/annotations/{id}/time_spent` | Get time spent |
| GET | `/v1/annotations/{id}/page_data` | OCR text / spatial data — `granularity` required; see [Page data](#page-data-ocr-text-and-spatial-data) |
| POST | `/v1/annotations/{id}/page_data/translate` | Translate spatial data |
| POST | `/v1/annotations/search` | Search annotations |

#### Annotation comments (`/v1/notes`) — not in the API docs

The comments users add on the annotation screen are served by `GET /v1/notes?annotation={id}&ordering=-created_at&include_total=true`. **This endpoint is not in the public API docs / OpenAPI spec** — it was captured only from the web app's own request in Chrome DevTools → Network, so Rossum may change it without notice. Reading works with `rossum_get` (verified live). Each result: `id`, `url`, `type` (`"comment"`), `content`, `metadata`, `annotation`, `creator`, `created_at`, `modifier`/`modified_by`, `modified_at`. Writes (create/edit/delete) were not tested.

### Annotation Content (Extracted Data)

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/annotations/{id}/content` | Get extracted data |
| PATCH | `/v1/annotations/{id}/content` | Update data |
| POST | `/v1/annotations/{id}/content/bulk_update` | Bulk update |
| POST | `/v1/annotations/{id}/content/replace_by_ocr` | Re-OCR |
| POST | `/v1/annotations/{id}/content/validate` | Validate against schema |

#### Sanity-check any count you derive from an ad-hoc content walk

Counting by walking the content tree by hand is easy to get wrong, and the failure is silent. One
observed ad-hoc walker reported a line-item table as having twice its real number of rows, which led
to the false conclusion that a validation check "fires on only half the rows" — and a correct
migration was abandoned on the strength of it. The root cause was in the walker, not the
platform: each node appears once in the tree, so a walk that dispatches on `category` and descends
`children` once cannot see a node twice. `_walk_compact_content` in the plugin's MCP server and the
`test-behavioral-equivalence` content walker are both built that way and do not double-count.

What the tree does have is **two multivalue shapes**, and conflating them is the other way a count
goes wrong: a table multivalue's `children` are `tuple` rows whose own children are the cells, while
a **simple multivalue**'s `children` are datapoints directly (see *Multivalue (Table Container)*
above). `_walk_compact_content` skips children that are not `tuple`s, so a simple multivalue reports
`count: 0` rather than its real length — a case to handle yourself rather than read off the compact
projection.

Practical rules when you do need a hand-rolled count:

- **Count the right node kind.** Rows are `tuple` nodes; cells and header fields are `datapoint`
  nodes. A count that mixes levels is the usual source of a too-large number.
- **Dispatch on `category` and recurse `children` only.** Appending a node at both container and
  leaf level is what produces duplicates.
- **Validate the counter against a table whose size you know** before you let a count carry an
  argument — especially one about whether an extension fires on every row.
- Where the compact projection suffices, prefer it: `rossum_get_annotation` already returns
  `tables[<schema_id>].count` per table.

### Annotation Object Fields

- `id` (integer): Unique identifier
- `url` (string): API endpoint URL
- `status` (string): Current lifecycle state
- `document` (string): Associated document URL
- `queue` (string): Parent queue URL
- `schema` (string): Extraction schema URL
- `modifier` (string): User URL who last modified
- `created_at`, `updated_at`, `confirmed_at`, `started_at` (string): ISO 8601 timestamps
- `content` (object): Extracted data structure
- `messages` (array): Validation messages and errors. **Empty for Rule output** — a native Rule's `show_message` action never lands here; read it from the `POST /content/validate` response body instead (see `business-rules-reference` → *Verifying a rule actually fired*)
- `metadata` (object): Custom JSON (up to 4 KB)

### Annotation Response Example

```json
{
  "id": 319668,
  "url": "https://<domain>.rossum.app/api/v1/annotations/319668",
  "queue": "https://<domain>.rossum.app/api/v1/queues/8199",
  "document": "https://<domain>.rossum.app/api/v1/documents/319768",
  "status": "to_review",
  "created_at": "2019-02-11T19:22:33.993427Z",
  "updated_at": "2019-02-11T19:25:15.123456Z",
  "modifier": "https://<domain>.rossum.app/api/v1/users/42",
  "metadata": {"batch_id": "12345"}
}
```

### Filtering & Sideloading

**Query parameters**: `status`, `queue` (integer), `workspace` (integer), `modifier` (integer), `ordering`

**Sideloading**: `sideload=content` (include extracted data), `sideload=document` (include document metadata). When `sideload=content` is not used, search max page size is 500.

#### `created_at` / `updated_at` do not filter — silently ignored

`GET /v1/annotations` accepts `created_at__gte`/`created_at__lte` (and the `updated_at`
equivalents) but they are **not honoured** — the endpoint returns **HTTP 200 with the full,
unfiltered result set**, not an error and not a partial match. **Measured:** a queue holding
90,851 annotations returned all 90,851 with a `created_at__gte`/`__lte` window applied. `status`,
`queue`, and the other parameters listed above still filter correctly; only the date-range
params are the trap. For an actual time window, use `POST /v1/annotations/search` with a
`created_at` clause instead (see *Annotation Operations Detail* below) — that endpoint does
filter. The danger is that the failure is silent: a 200 with the complete, unwindowed result set
looks identical to "no filter was requested," so a date-windowed query that quietly stopped
filtering gives no signal that anything went wrong.

### Annotation Operations Detail

**Copy**: `POST /v1/annotations/{id}/copy` — Body: `{"target_queue": "URL", "target_status": "to_review"}`. Wrapped by `rossum_copy_annotation` (use the tool rather than a raw request). Carries metadata, the full content tree (values, `validation_sources` human marks, datapoint positions), the page image, and `confirmed_at`/`confirmed_by` — so a copy *looks* confirmed although it never was. Does **not** carry relations (including the `edit` relation from document splitting), `document_relations`, or labels. `target_queue` is **required** (the API 400s without it — pass the source's own queue to park a copy alongside it), and `target_status` defaults to `to_review`. Only `target_status: "importing"` retargets the copy to the target queue's schema; at any other status it keeps the **source** schema, which is a broken hybrid when copying across queues — and that is the default. But `importing` re-runs the import chain, re-extracting the document and discarding human corrections, so cross-queue you get the target schema **or** the original content, never both. The call also mints a `duplicate` relation listing source and copy, so the *source* gains a relation it did not have (its `modified_at` does not move); purging the copy removes it again.

**Search**: `POST /v1/annotations/search` — Max page size 500 (1000 for CSV export)

#### Annotation search — measured gotchas

- **Pagination is a cursor, not a page number.** Passing `?page=N` is ignored and always returns
  the first page again. Advance by following the response's `next` link and RE-POSTing the same
  query body against it.
- **`query` must carry a top-level `$and` list — clause *count* is irrelevant.** A bare clause
  object (`{"query": {"field.document_id.string": {"$eq": "…"}}}`) 400s with
  `{"query": {"$and": ["This regex field is required."]}}`, and **two** bare clauses 400 exactly
  the same way. Wrap them and a *single* clause is fine: `{"query": {"$and": [{…}]}}` returns 200.
  Measured both directions. An earlier note here recorded this as "a single-clause query is
  rejected" — that read the right 400 off the wrong variable, because the failing example happened
  to have one clause *and* no wrapper. If you are hand-building the body, the wrapper is the thing
  to check; `rossum_search_annotations_advanced` adds it for you.
- **A `status` clause cuts both ways.** Supplying an explicit `status.$in` returns rows the
  default search omits — measured 17,897 rows with the clause versus 17,891 without on the same
  queue — but it also makes any status *not* named in the list invisible rather than flagged. A
  complete index therefore has to run the query twice, once with the `status` clause and once
  without, and union the results by annotation id; otherwise a status you failed to anticipate
  silently disappears instead of showing up as unknown.
- **The search index is eventually consistent.** A just-imported annotation can lag behind by a
  few seconds, so a search run immediately after import may not see it yet.

**Validate**: `POST /v1/annotations/{id}/content/validate` — Returns validation messages, constraint violations, table aggregations, AI confidence scores, and `matched_trigger_rules` (the rules whose `trigger_condition` fired — see `business-rules-reference` → *Verifying a rule actually fired*)

**Move**: `PATCH /v1/annotations/{id}` with `{"queue": "<target queue URL>", "schema": "<target schema URL>", "status": "to_review"}` — relocates the annotation without re-importing it. Send `schema` alongside `queue`: the annotation must point at the *target* queue's schema. Content is carried across as-is, which also means the target schema's **formulas do not re-evaluate** (see `txscript-reference` → *A queue move does NOT recompute formulas*). To re-extract instead, move with `status: "importing"` and accept the data loss (see *Document Sorting*). **No MCP tool wraps the move** — `rossum_patch_annotation` accepts only `status`, `metadata` and `training_enabled`.

#### Move permissions — a queue-scoped user can move, but only into their own queues

Moving an annotation between queues is **not** an admin-only operation. A queue-scoped user (an
annotator, say) can move a document via the `PATCH` above — but **only into a queue they are
assigned to**. The target queue has to be in their own `user.queues` list.

Attempting to move into a queue outside that list fails with:

```
HTTP 400 {"queue": ["Invalid hyperlink - Object does not exist."]}
```

**That is a permission failure wearing a validation error's clothes.** The queue is simply
invisible to that token, so the serializer cannot resolve the hyperlink and reports it as a bad
URL — **not** `403 permission_denied`. Reading it literally sends you off checking the URL for
typos, the queue for deletion, or the org for a wrong hostname, when the actual answer is "this
user is not assigned to that queue".

- **First establish whether the token is scoped at all.** `queues: []` on an *admin* user means
  **unscoped**, not zero-scoped — such a token sees and can target every queue in the
  organization. So an empty `queues` list is not evidence of a scoping problem; the user's role
  is what tells you how to read it. (This is also why the failure mode is invisible in testing:
  the same PATCH that 400s for an annotator succeeds unchanged for an admin, and only surfaces
  once a real end user tries it. Test moves with a token whose scope matches the intended
  operator.)
- **Then, for a genuinely scoped token**, list the queues it can actually see — `GET /v1/queues`
  as that token, or `GET /v1/users/{id}` → `queues`. If the target is missing from what that
  token can see, the 400 is explained.
- Fix it by assigning the user to the target queue (`PATCH /v1/users/{id}` with the full
  `queues` list — it replaces, it is not additive), or by performing the move with a token that
  can see both queues.
- Expect the same shape — by construction, though only the move was measured — from any other
  endpoint that takes a queue URL from a scoped token (upload, `POST /annotations/{id}/copy`,
  rule/hook queue lists): an out-of-scope queue URL reads as nonexistent, not as forbidden. If
  you get an unexplained `Invalid hyperlink` on a queue reference, check token scope before
  anything else.

---

## Pages

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/pages` | List pages |
| GET | `/v1/pages/{id}` | Retrieve page |

**Attributes**: `id`, `url`, `annotation`, `page_number` (1-indexed), `image` (URL), `width`, `height`

> `GET /v1/pages?annotation=<id>` returns pages in **arbitrary order** (observed `1,4,6,13,12,…`).
> Sort by `number` yourself; never trust list position.

### Page data (OCR text and spatial data)

```
GET /v1/annotations/{id}/page_data?granularity=<g>[&page_numbers=1,25]
```

The way to get **OCR text** out of a document — including a clean whole-page text blob for
feeding an LLM or a reasoning field's parked context field.

**`granularity` is required.** Omitting it is `HTTP 400 {"granularity":["This field is required."]}`;
an unknown value gives `"\"x\" is not a valid choice."` without listing the valid ones.

| `granularity` | Items per page | Item shape |
|---|---|---|
| `texts` | exactly **one** | `{"text": "<the whole page>"}` — **no `position` key** |
| `lines` | one per line | `{"position": [x1,y1,x2,y2], "text": …}` |
| `words` | one per word | `{"position": […], "text": …}` |
| `chars` | one per character | `{"position": […], "text": …}` |
| `barcodes` | one per barcode | `[]` when the page has none |

**Use `texts` for a page-text blob.** It returns the full page as a single string, so there is no
line joining and no reading-order reconstruction to get wrong. The other granularities exist for
spatial work and hand back dozens-to-thousands of fragments per page.

**Response**

```json
{"results": [{"page_number": 1, "granularity": "texts", "items": [{"text": "…"}]}]}
```

#### `page_numbers` defaults to the first 20 pages — and every limit fails silently

Verified live against a 25-page document:

| Request | Returns |
|---|---|
| *(no `page_numbers`)* | 20 results, pages **1–20** — so `results[-1]` is page 20, **not** the last page |
| `page_numbers=6,7,…,26` (21 entries) | pages **6–25** — truncated to the first 20 **of your list**, no error |
| `page_numbers=25,24,23` | `[23,24,25]` — **always ascending**, request order ignored |
| `page_numbers=1,1,1,25` | `[1,25]` — duplicates collapsed |
| `page_numbers=99` / `0` / `-1` | `results: []`, HTTP 200 — out-of-range silently dropped |
| `page_numbers=` (empty) | treated as absent → the 20-page default |
| `page_numbers=abc` | HTTP 400 `Invalid value, expected to be a comma separated list of integers.` |

Only a non-numeric value errors. Everything else — the 20-page cap, an over-long list, a page that
does not exist — returns HTTP 200 with quietly wrong or missing data.

**Therefore:**
1. **Always pass `page_numbers` explicitly** when you care about specific pages. For first+last of
   an `n`-page document that is `page_numbers=1,{n}` — get `n` from `GET /v1/pages?annotation=<id>`.
2. **Match results by `page_number`, never by array index.** `results[-1]` is the highest page
   number returned, which on a 21+ page document defaults to page 20.

> The community-documented caveat that the **Full Page Search** extension "only reads the first 20
> pages" is this API default surfacing, not a limitation of that extension.

---

## Uploads

| Method | Endpoint | Purpose |
|--------|----------|---------|
| POST | `/v1/uploads` | Upload document |
| GET | `/v1/uploads/{id}` | Check upload status |

**Upload states**: `created` → `processing` → `succeeded` / `failed`

**Format**: `multipart/form-data`

**Parameters**: `queue` (required, as URL parameter), `content` (file, required), `metadata` (optional JSON, max 4 KB)

**Pre-filling fields on import**: Use `rir_field_names: ["upload:my_id"]` in the schema, then pass values during upload.

**Recommended**: A4 format, minimum 150 DPI for scans/photos

```bash
# Upload a document
curl -H 'Authorization: Bearer TOKEN' \
  -F content=@document.pdf \
  'https://<domain>.rossum.app/api/v1/uploads?queue=8199'
```

Response returns a task URL for monitoring processing status.

---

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
| POST | `/v1/hooks/{id}/manual_trigger` | Manual trigger |
| POST | `/v1/hooks/{id}/invoke` | Run a hook with `invocation.manual` (how scheduled imports are started by hand). An inactive hook answers 400 `Cannot invoke inactive hook` |
| GET | `/v1/hooks/runs?hook={id}` | Runs of a job hook, newest first, each with a `uuid` and `status` |
| GET | `/v1/hooks/runs/{uuid}/logs` | The run's detail log lines (status changes, progress, the failure reason). `rossum_list_hook_logs` with `include_run_log=true` attaches them to job rows — see [Job Extension](#job-extension) |
| GET | `/v1/hooks/{id}/logs` | List call logs — **may return 404 depending on deployment and token**. When it does, `POST /test` is the only reliable evidence a hook executed, since it returns the hook's `log` inline |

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
    "type": "webhook",
    "events": ["annotation.confirmed"],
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
    "type": "function",
    "events": ["annotation.to_review"],
    "config": {
      "runtime": "python3.9",
      "code": "def handler(event, context): return {}"
    },
    "active": true
  }' \
  'https://<domain>.rossum.app/api/v1/hooks'
```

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

| Event | Trigger |
|-------|---------|
| `upload.created` | Document uploaded |
| `annotation.started` | Annotation begins |
| `annotation.confirmed` | User confirms data |
| `annotation.in_workflow` | Workflow processing started |
| `annotation.exported` | Export succeeds |
| `annotation.rejected` | Annotation rejected |
| `annotation.failed_export` | Export failed |
| `email.received` | Email arrives at inbox |

### Hook event triggers — decision table

Pick the right event when you create a hook, otherwise it silently won't fire.

| Event | Fires when | Use for |
|-------|------------|---------|
| `annotation_status.changed` | Annotation enters a new status (`to_review`, `reviewing`, `confirmed`, `rejected`, `exporting`, `exported`, `failed_export`, `purged`, `deleted`) | Anything keyed on workflow / status transitions: rejection notifications, per-level approval emails, single-line generator on `to_review`, post-export side effects |
| `annotation_content.initialize` | Right after OCR, before user sees the doc | Pre-fill / seed fields, default values, suggest line items |
| `annotation_content.user_update` | User edits a field in the UI | Live recalculation, formula-style cross-field updates, real-time validation messages |
| `annotation_content.updated` | Any content change incl. API/import | Same as above when you also want to react to programmatic edits |
| `annotation_content.started` | User opens an annotation for review | Show one-time info messages, lazy lookups |
| `annotation_content.export` | Just before export payload is built | Last-mile transformations on the export representation |
| `email.received` | Inbound email arrives in the inbox | Email parsing / routing hooks |
| `invocation.manual` | Operator clicks "Run" on a function hook | One-off batch / cron-style tasks (combined with a queue list) |

Common confusion: a **rejection notification belongs on `annotation_status.changed`** filtered to `to.status == "rejected"`, *not* on `annotation.rejected` (which is a Rule/Trigger event, not a hook event).

### Hook Operations Examples

```bash
# Test a hook
curl -X POST -H 'Authorization: Bearer TOKEN' \
  'https://<domain>.rossum.app/api/v1/hooks/123/test'

# Manual trigger
curl -X POST -H 'Authorization: Bearer TOKEN' \
  -d '{"annotation_id": 12345}' \
  'https://<domain>.rossum.app/api/v1/hooks/123/manual_trigger'

# View hook logs
curl -H 'Authorization: Bearer TOKEN' \
  'https://<domain>.rossum.app/api/v1/hooks/123/logs?page_size=50'
```

---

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

How a queue gets its AI extraction. Exactly one of three queue properties is non-null:

| Queue property | Model | Field binding mechanism |
|---|---|---|
| `generic_engine` | Pretrained generic extraction — the default; new queues auto-bind one (e.g. `/v1/generic_engines/5`) | `rir_field_names` on schema datapoints |
| `dedicated_engine` | Legacy dedicated models (see [Dedicated Engines](#dedicated-engines)) | `rir_field_names` |
| `engine` | Custom engine (`/v1/engines`) — the newer engine model; pretrained-seeded, learning-enabled | **Name match**: engine field `name` == schema datapoint `id`; `rir_field_names` must be empty |

All facts in this section were verified against a live org (2026-06-12; the `reasoning` ui-type exemption re-confirmed 2026-06-15 — an engine-bound queue carrying a `reasoning` datapoint flips successfully with no engine field for it).

### Engine entity

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/engines` | List engines |
| POST | `/v1/engines` | Create engine |
| GET/PUT/PATCH/DELETE | `/v1/engines/{id}` | Retrieve / update / delete |
| POST | `/v1/engines/{id}/duplicate` | Duplicate (requires `name` in body) |
| POST | `/v1/engines/{id}/check_template_compatibility` | Requires `name` in body (semantics unverified) |
| GET | `/v1/engines/{id}/queue_stats` | Per-queue `number_of_used_engine_fields`, `training_queue`, `prediction_queue` |

```json
{
  "id": 51877,
  "url": ".../api/v1/engines/51877",
  "organization": ".../api/v1/organizations/313278",
  "name": "Sales Orders",
  "type": "extractor",
  "learning_enabled": true,
  "training_queues": [".../api/v1/queues/2812478"],
  "description": "",
  "agenda_id": "egar_0e8c55db",
  "settings": {"use_case": "generic_ap"}
}
```

- `agenda_id` (ML-side identity) is auto-provisioned on POST — org admins can create engines via API with no extra setup.
- `settings.use_case` defaults to `"generic_ap"`.
- `learning_enabled` engines learn from confirmed annotations in `training_queues` (a list — one engine can serve and learn from multiple queues).
- Only `type: "extractor"` has been verified; other types exist but are undocumented here.

### Engine fields

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/engine_fields?engine={id}` | List (cursor-paginated) |
| POST | `/v1/engine_fields` | Create; wrapped by the `rossum_create_engine_field` MCP tool |
| GET/PUT/PATCH/DELETE | `/v1/engine_fields/{id}` | Retrieve / update / delete; PATCH/DELETE wrapped by the `rossum_patch_engine_field` / `rossum_delete_engine_field` MCP tools. `name` is immutable after creation (PATCH rejects it); DELETE 409s (`conflict_referenced`) while any schema datapoint still uses the name |
| GET | `/v1/engine_fields/pre_trained_fields` | Catalog of 75 pretrained fields: `name`, `label`, `section`, `type`, `subtype`, `tabular`, `multiline`, `description`. Header fields use plain names (`document_id`, `sender_name`, …); line-item columns use `table_column_*` names. |

```json
{
  "id": 2662411,
  "url": ".../api/v1/engine_fields/2662411",
  "engine": ".../api/v1/engines/51877",
  "name": "document_id",
  "label": "Document ID",
  "type": "string",
  "subtype": "alphanumeric",
  "pre_trained_field_id": "document_id",
  "tabular": false,
  "multiline": "false"
}
```

- `pre_trained_field_id` non-null → the field is seeded from the pretrained catalog and extracts at catalog quality from day zero. `null` → custom field; starts cold and learns from confirmed annotations.
- `tabular: true` → line-item column (datapoint inside a multivalue/tuple).
- `name` is the binding key: it must equal the schema datapoint `id` it extracts into.

### Binding rules on engine-bound queues

The API enforces these on every schema write and on the queue flip. Exact error texts (HTTP 400):

1. `Engine (id: N) restriction: extracted field 'X' must have empty rir_field_names` — applies to every engine-extracted datapoint; even `upload:`-prefixed sources are rejected.
2. `Engine (id: N) restriction: extracted field 'X' must not have disable_prediction=true`.
3. `Engine (id: N) restriction: extracted field 'X' is not present among names of engine fields` — every captured-looking datapoint must have a matching engine field. `disable_prediction: true` does NOT exempt a datapoint; only a `ui_configuration.type` of `formula`, `data`, `manual`, or `reasoning` does.
4. The multivalue container's own `rir_field_names` (e.g. `["line_items"]`) is exempt — restrictions apply to datapoints only.

Consequences:

- **Adding a captured field to an engine-bound queue: create the engine field FIRST** (`rossum_create_engine_field`), then add the schema datapoint (`rossum_patch_schema`; dry-run the edit with `rossum_validate_schema`, passing the schema id) — adding the datapoint first fails the schema write with error 3. Removing one is the mirror image: remove the datapoint first, then `rossum_delete_engine_field` — deleting the engine field first fails with HTTP 409 `conflict_referenced`.
- Validation timing: `PATCH /queues/{id}` with `engine` enumerates ALL violations at once in `non_field_errors` (wording "should"); schema writes while bound return per-field errors under `content` (wording "must").

### Converting a queue from the generic engine

Verified order of operations:

1. If the schema is shared by other queues, copy it and point this queue at the copy first.
2. `POST /v1/engines` — name it (queue name is the convention), `type: "extractor"`, `learning_enabled: true`, `training_queues: [<queue url>]`.
3. `POST /v1/engine_fields` — one per captured datapoint (header and table):
   - `name` = schema datapoint `id`, `label` = schema `label`,
   - `pre_trained_field_id` = the first `rir_field_names` entry that matches a pretrained catalog name (else `null`); additional `rir_field_names` sources have no equivalent and are dropped (tabular datapoints' `rir_field_names` already use `table_column_*` catalog names, so the lookup works directly),
   - `type`/`subtype`/`multiline` copied from the catalog entry when seeded (e.g. `date_issue`→`period_begin`, `date_due`→`period_end`, amounts→`amount`, `sender_vat_id`→`vat_number`); for custom fields use the schema datapoint type, `subtype: null`, `multiline: "false"`,
   - `tabular` = whether the datapoint sits inside a multivalue.
4. Clean the schema: every engine-extracted datapoint gets `rir_field_names: []` and explicit `ui_configuration: {"type": "captured", "edit": "enabled"}` (note: this normalizes a captured-but-read-only field from `edit: "disabled"` to `"enabled"`); remove `disable_prediction` from ALL datapoints (captured or not); keep the multivalue's own `rir_field_names`; leave `formula`/`data`/`manual`/`reasoning` fields otherwise untouched.
5. `PATCH /v1/queues/{id}` with `{"engine": "<engine url>"}` — on success the platform auto-nulls `generic_engine`.

For a brand-new queue, `POST /v1/queues` accepts `engine` directly in the creation body (live-verified 2026-06-12) — the queue is born engine-bound with `generic_engine: null`, no create-then-PATCH step needed.

### Reverting to the generic engine

Live-verified 2026-06-12: `PATCH /v1/queues/{id}` with `{"engine": null, "generic_engine": "<generic url>"}` rebinds the queue to the generic engine in one call; then restore `rir_field_names` from a pre-conversion snapshot, or map back from each engine field's `pre_trained_field_id` (tabular fields restore to their `table_column_*` catalog names). The reverted queue can be converted again afterwards without errors (round-trip verified).

### Deletion semantics

- `DELETE /v1/engines/{id}` with active queues → 400 `engine_attached_to_active_queues`.
- Queue deletion is async (202; can take up to 24 hours). Until it completes, engine deletion 400s with `engine_attached_to_queues_waiting_for_deletion` and dependent schema/engine-field deletes return 409.
- Deletion order that works: detach or delete queues → wait for async deletion → delete engine fields → engine → schema.

### Choosing an engine

Decision guide for new queues and conversion candidates.

- **Structural branch (a fact, not a quality judgment):** if any field you need extracted is missing from the pretrained catalog, the generic engine cannot emit it at all. The real choice is "custom engine vs. no extraction (formula/hook/MDH)", not "generic vs. custom". Standard doctype, full catalog coverage → generic engine, done.
- **Standard doctype + a few custom fields:** a custom engine seeded with `pre_trained_field_id` mappings keeps catalog-grade extraction on the standard fields from day zero; only the custom fields start cold and learn from confirmed annotations. The main cost is the binding discipline above, not extraction quality.
- **Existing queue:** convert when you need fields outside the catalog, or when captured-field quality has stalled despite threshold calibration (a custom engine learns from operator corrections; the generic engine does not learn org-specifically). Otherwise leave it on generic.
- **Volume heuristic (heuristic, not verified):** custom fields need a steady stream of confirmed annotations to learn; on very low-volume queues prefer generic + formulas/hooks.

---

## Dedicated Engines

Legacy custom AI models trained for specific document types or use cases. For the current custom-engine model (`/v1/engines`, name-match binding), see [Extraction Engines](#extraction-engines).

| Method | Endpoint | Purpose |
|--------|----------|---------|
| POST | `/v1/dedicated_engines` | Create engine |
| GET | `/v1/dedicated_engines` | List engines |
| GET | `/v1/dedicated_engines/{id}` | Retrieve engine |
| PUT | `/v1/dedicated_engines/{id}` | Update engine |
| PATCH | `/v1/dedicated_engines/{id}` | Partial update |
| DELETE | `/v1/dedicated_engines/{id}` | Delete engine |

### Dedicated Engine Schemas

| Method | Endpoint | Purpose |
|--------|----------|---------|
| POST | `/v1/dedicated_engine_schemas/validate` | Validate schema |
| POST | `/v1/dedicated_engine_schemas/predict` | Test extraction |
| GET | `/v1/dedicated_engine_schemas` | List schemas |
| POST | `/v1/dedicated_engine_schemas` | Create schema |
| GET | `/v1/dedicated_engine_schemas/{id}` | Retrieve schema |
| PUT | `/v1/dedicated_engine_schemas/{id}` | Update schema |
| DELETE | `/v1/dedicated_engine_schemas/{id}` | Delete schema |

### Generic Engines

Pre-built extraction engines for common document types.

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/generic_engines` | List engines |
| GET | `/v1/generic_engines/{id}` | Retrieve engine |
| GET | `/v1/generic_engine_schemas` | List schemas |
| GET | `/v1/generic_engine_schemas/{id}` | Retrieve schema |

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
| GET | `/v1/audit_logs` | List audit logs |

Records include: user, action type (create/update/delete/export), timestamp, affected object, previous/updated values, IP address, session info.

**Filtering**: date range, user, action type, object type, queue, workspace.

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

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/v1/hook_logs` | List hook execution logs |

Records include: request sent, response received, timestamp, duration, success/failure, error messages.

---

## TxScript & Formula Fields

TxScript is Rossum's Python-flavored expression language, used in schema-field formulas (datapoints of type `formula`), serverless function hooks, and native Rule `trigger_condition`s. Formula fields compute derived values automatically; serverless functions run custom logic on hook events.

> **Editing rule:** edit `formulas/<field_id>.py` (formulas) or the `.py` next to a hook's JSON (serverless) — never the `formula`/`code` field in JSON; `prd2` does the round-trip.

For the full reference — field/annotation access, helpers (`is_set`/`is_empty`/`default_to`), messaging, line-item `all_values`, the serverless `rossum_hook_request_handler` payload and `TxScript` API, formula constraints, and best practices — see the `txscript-reference` skill.

> **A plain queue move does not recompute formulas.** A `PATCH` of `queue` + `schema` carries the values computed by the *source* schema across untouched; the target schema's formula for the same `schema_id` does not evaluate until something validates the annotation. This is exploitable (formula on the source, plain `data` field on the target = a value that survives the hop with no hook) and it is a trap (a formula field on a moved document is not necessarily current). See `txscript-reference` → *A queue move does NOT recompute formulas*.

---

## Reasoning Fields

Reasoning fields are "inline LLM fields" that generate predictions based on configured prompts.

**They are not a schema `type`.** A reasoning field is an ordinary datapoint — usually
`"type": "string"` — marked by **`ui_configuration.type: "reasoning"`** and carrying `prompt` and
`context` properties. Sending `"type": "reasoning"` is rejected
(`reasoning not among date,number,enum,string,button`), which reads like a typo but is really the
wrong axis.

**Key characteristics**:
- Best for single-value, single-task extraction (e.g., extract country code from address)
- Not suitable for tasks requiring high accuracy or reproducibility (use formula fields for math)
- Can be overridden from UI unless edit option is disabled
- Always validate outputs with business rules when possible

### Availability — feature-gated and separately billed

Reasoning fields require **Rossum-side organization enablement** and are **billed separately**.

**The gate is not enforced by the schema API.** A schema PATCH adding a correctly-shaped reasoning
field is accepted on an organization that cannot run one — verified on a non-enabled sandbox. So a
misconfiguration presents as a field that simply never produces a value, with no error anywhere.
Confirm entitlement before designing around reasoning fields; do not treat "the PATCH worked" as
evidence the feature is available.

### The two properties that matter

`prompt` and `context` are properties of the schema **datapoint** itself. A real production field:

```jsonc
{
  "category": "datapoint",
  "id": "recipient_country_code",
  "label": "Bill to Country Code",
  "type": "string",                              // the DATA type — not "reasoning"
  "ui_configuration": {
    "type": "reasoning",                         // <- this is what makes it a reasoning field
    "edit": "disabled"
  },
  "prompt": "Extract the 2-letter ISO 3166-1 alpha-2 country code from the bill-to address. Examples: Danmark→DK, Deutschland→DE… If no country is found, output empty string.",
  "context": ["field.recipient_address"],
  "disable_prediction": true,                    // conventional: no engine prediction competing
  "rir_field_names": [],
  "hidden": true
}
```

`disable_prediction: true` with empty `rir_field_names` is the conventional companion shape — the
value comes from the prompt, not from extraction.

| Property | Type | Meaning |
|---|---|---|
| `prompt` | string | The instruction. Structure it: guidelines, field logic, fallback, examples. |
| `context` | array | What the model is allowed to see. **Field references only.** |

### `context` takes field references only — there is no document context

`context` accepts TxScript-style references: **`field.<schema_id>`**, plus **`self.attr.label`**
and **`self.attr.description`**. That is the whole vocabulary. (A production queue's seven
reasoning fields used exactly two forms between them: `field.<id>` and `self.attr.label`.)

There is **no whole-document, page-text, or attachment context.** A reasoning field cannot read
the document. This is the single most important thing to know when designing one, because it
inverts the natural approach.

> **`context` entries are not validated.** The schema API accepts `["document"]`, `["ocr"]`,
> `["field.does_not_exist"]` and `["self.attr.bogus"]` without complaint — only a non-list value
> is rejected (`Expected a list of items but got type "str"`). An unsupported entry is stored and
> then silently contributes nothing. So a plausible-looking `"context": ["document"]` will pass
> review, pass the API, and quietly starve the model. Treat the vocabulary above as closed.

**Consequence — the "park it in a field" pattern.** Any document content a reasoning field needs
must first be written into a schema field, by a hook or a formula, and that field then named in
`context`:

```
hook / formula  ──writes──>  schema field  ──named in──>  reasoning field's context
```

To park raw page text, fetch it with `GET /annotations/{id}/page_data?granularity=texts`
(see [Page data](#page-data-ocr-text-and-spatial-data)) and write it to a plain `string` field
carrying `"ui_configuration": {"type": "data"}`.

### Prefer several narrow context fields over one blob

Context entries are presented to the model **labelled by the source field's `label`**. So field
labels are prompt surface, not decoration — and splitting content across a few well-labelled
fields beats concatenating everything into one field with hand-rolled `### SECTION` markers. The
platform already provides the delimiting; hand-rolled markers just add tokens the model has to
re-parse. Name the parked fields for what they contain (`Page text — first page`), not for their
mechanism (`hook_output_1`).

### Iterating on a prompt

Folklore holds that caching is aggressive enough that *identical inputs produce identical outputs
even after the prompt changes*, making prompt edits invisible until you switch documents. **That
did not reproduce.** Measured on the same annotation with byte-identical context content:

| Change | Re-fire used | Result |
|---|---|---|
| context content changed | re-extract | recomputed against the new content |
| prompt changed, input identical | re-extract | new prompt took effect |
| prompt changed, input identical | **soft re-fire** (`start → content/validate → cancel`) | new prompt took effect |

So a reasoning field **recomputes on an ordinary soft re-fire**, and prompt edits are picked up on
identical input. Prompt iteration is therefore cheap: edit the prompt, soft re-fire the same
document, read the value — no need to re-extract or find a fresh document.

Caching may still deduplicate a genuinely unchanged prompt+input pair, which is harmless. Do not
plan around prompt edits being swallowed.

### `edit` and `no_recalculation`

- `ui_configuration.edit` — `"enabled"` (default) lets a reviewer overwrite the generated value;
  set it to `"disabled"` to make the field read-only in the UI.
- `no_recalculation` — when set, the field is generated once and not recomputed on subsequent
  events, which pins a value a reviewer has accepted.

### A hook writing the context field works — same event chain

**Yes, a reasoning field recalculates from content a hook wrote to its context field within the
same event chain.** The ordering resolves correctly; you do not need a second pass, and you do not
need the context source to be a formula field.

Verified directly: a hook on `annotation_content.initialize` wrote a unique sentinel into a plain
string field, and a reasoning field whose `context` named that field returned the sentinel on the
same run. Repeated with a second, different sentinel to rule out a stale value.

```
hook (initialize) writes  zz_parked_text = "SENTINEL=ZEBRA-7734-QUARTZ"
reasoning field, context: ["field.zz_parked_text"]
                  output: "ZEBRA-7734-QUARTZ"          ← same run
```

This is what makes the *park it in a field* pattern above viable end to end: a hook can fetch page
text, park it, and have a reasoning field consume it in one pass.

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

Common JSON templates for adding fields to Rossum schemas.

### Captured String Field

```json
{
  "rir_field_names": [],
  "constraints": {"required": false},
  "default_value": null,
  "category": "datapoint",
  "id": "FIELD_ID",
  "label": "Label",
  "hidden": false,
  "disable_prediction": false,
  "type": "string",
  "can_export": true,
  "ui_configuration": {"type": "captured", "edit": "enabled"}
}
```

### Enum Field (MDH-Matched)

```json
{
  "rir_field_names": [],
  "constraints": {"required": false},
  "score_threshold": 0.0,
  "default_value": null,
  "category": "datapoint",
  "id": "FIELD_ID",
  "label": "Label",
  "hidden": false,
  "disable_prediction": true,
  "type": "enum",
  "can_export": true,
  "ui_configuration": {"type": "data", "edit": "enabled"},
  "options": [],
  "enum_value_type": "string"
}
```

### CRITICAL: All MDH-Populated Fields Must Be Enum

**Every field populated by MDH — both `mapping.target_schema_id` and all `additional_mappings[].target_schema_id` targets — MUST use `"type": "enum"`, never `"type": "string"`.** MDH writes option lists and selected values into enum fields; a string field silently drops the value.

This includes read-only derived fields (e.g., supplier number, site code, commodity name from additional mappings). Use `"edit": "enabled"` for the primary matched field and `"edit": "disabled"` for derived fields:

```json
{
  "type": "enum",
  "options": [],
  "enum_value_type": "string",
  "score_threshold": 0,
  "disable_prediction": true,
  "ui_configuration": {"type": "data", "edit": "disabled"}
}
```

See the `mdh-reference` skill for why MDH writes enum option lists, how `mapping`/`additional_mappings` targets bind, and the `enum_value_type` choice for numeric matches.

### Formula Field

```json
{
  "rir_field_names": [],
  "constraints": {"required": false},
  "score_threshold": 0.0,
  "default_value": null,
  "category": "datapoint",
  "id": "FIELD_ID",
  "label": "Label",
  "hidden": false,
  "disable_prediction": true,
  "type": "string",
  "can_export": true,
  "ui_configuration": {"type": "formula", "edit": "disabled"},
  "formula": "field.source_field"
}
```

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
