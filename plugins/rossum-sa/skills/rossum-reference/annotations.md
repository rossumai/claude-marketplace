# Annotations, pages, documents and uploads

Part of the `rossum-reference` pack — the index and the smaller topics are in [reference.md](reference.md).

## Contents

- [Documents](#documents)
  - [`original_file_name` filtering only matches exact filenames](#original_file_name-filtering-only-matches-exact-filenames)
- [Annotations](#annotations)
  - [Annotation Lifecycle](#annotation-lifecycle)
  - [Annotation Endpoints](#annotation-endpoints)
  - [Annotation Content (Extracted Data)](#annotation-content-extracted-data)
  - [Annotation Object Fields](#annotation-object-fields)
  - [Annotation Response Example](#annotation-response-example)
  - [Filtering & Sideloading](#filtering--sideloading)
  - [Annotation Operations Detail](#annotation-operations-detail)
- [Pages](#pages)
  - [Page data (OCR text and spatial data)](#page-data-ocr-text-and-spatial-data)
- [Uploads](#uploads)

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

**Move**: `PATCH /v1/annotations/{id}` with `{"queue": "<target queue URL>", "schema": "<target schema URL>", "status": "to_review"}` — relocates the annotation without re-importing it. Send `schema` alongside `queue`: the annotation must point at the *target* queue's schema. Content is carried across as-is, which also means the target schema's **formulas do not re-evaluate** (see `txscript-reference` → *A queue move does NOT recompute formulas*). **Use `rossum_move_annotation`** rather than a raw request: it takes the target queue as an id or URL, reads that queue's schema and sends it with the move (the API does not retarget `schema` on this path), and refuses `reviewing`/`importing` documents. Don't rely on `modifier` to tell you who moved it: in a measured run it stayed `null` through both a plain and a re-import move. **Move with re-import** — the UI's *Reset data* — is the same `PATCH` plus the Re-extract keys, `{"status": "importing", "rir_poll_id": null, "messages": []}` (`rossum_move_annotation reimport=true`): content is rebuilt in the target queue and `annotation_content.initialize` fires there; the annotation keeps its id, metadata and `document_relations`, and e-invoices get their values from the XML again. Every extracted value and human edit from before the move is gone.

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
