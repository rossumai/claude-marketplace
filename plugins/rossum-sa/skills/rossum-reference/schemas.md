# Schema reference

Part of the `rossum-reference` pack — the index and the smaller topics are in [reference.md](reference.md).

## Contents

- [Schemas](#schemas)
  - [`POST /schemas/validate` returns HTTP 200 for an INVALID schema](#post-schemasvalidate-returns-http-200-for-an-invalid-schema)
  - [Schema Content Structure](#schema-content-structure)
  - [Datapoint (Field) Types with Examples](#datapoint-field-types-with-examples)
  - [Datapoint Configuration](#datapoint-configuration)
  - [Common `rir_field_names` (AI Extraction Sources)](#common-rir_field_names-ai-extraction-sources)
  - [Multivalue (Table Container)](#multivalue-table-container)
  - [Tuple (Table Row)](#tuple-table-row)
  - [Complete Schema Example](#complete-schema-example)
  - [Schema Update Behavior](#schema-update-behavior)
- [Schema Field Templates](#schema-field-templates)
  - [Captured String Field](#captured-string-field)
  - [Enum Field (MDH-Matched)](#enum-field-mdh-matched)
  - [CRITICAL: All MDH-Populated Fields Must Be Enum](#critical-all-mdh-populated-fields-must-be-enum)
  - [Formula Field](#formula-field)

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
