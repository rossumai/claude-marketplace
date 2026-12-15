# Reasoning Fields

A reasoning field is an ordinary schema datapoint whose value an AI model computes from other
fields' values. It is a sibling of formula fields: no hook or code, the definition lives in the
schema. With a list of options it **classifies** (returns one option); without options it
**transforms** (returns a new text, number or date).

**Provenance.** Facts marked *(guide)* come from Rossum's partner guide *Reasoning Fields*
(December 2026, reviewed by Rossum's development team; product behaviour during Limited
Availability — details can change). Treat them as authoritative product behaviour. Facts marked
*(verified)* were measured on a live org or seen in exported configuration. Unmarked statements are
design guidance.

## Contents

- [When to use it — and when not](#when-to-use-it--and-when-not)
- [Requirements and the enablement gate](#requirements-and-the-enablement-gate)
- [Schema shape](#schema-shape)
- [Output types and where the value is stored](#output-types-and-where-the-value-is-stored)
- [`context` — the model sees only what you select](#context--the-model-sees-only-what-you-select)
- [Writing the prompt](#writing-the-prompt)
- [Line items](#line-items)
- [Earlier answers are reused — three mechanisms](#earlier-answers-are-reused--three-mechanisms)
- [Correction memory (`memory` block)](#correction-memory-memory-block)
- [When it recomputes](#when-it-recomputes)
- [Testing a reasoning field](#testing-a-reasoning-field)
- [Limits](#limits)
- [Errors and troubleshooting](#errors-and-troubleshooting)
- [Design patterns](#design-patterns)
- [Go-live checklist](#go-live-checklist)

## When to use it — and when not

| Good fit | Use a formula field (or MDH) instead |
|---|---|
| Early-payment discount from payment terms written in many notations (`2/10 net 30`, `3% 15 días`) | Arithmetic, totals, rounding, tax checks |
| Classifying line items into spend categories | Exact checks: length, format, counting digits or characters |
| Normalising messy text: street line out of a full address, country code from an address | Date arithmetic, due dates, calendar weeks |
| Tone or intent of an email body (after copying it into a field) | Fixed mappings and lookups (formula, Value Mapping, MDH matching) |

Counting and calendar maths are exactly where an AI answer can be wrong; a formula gives an exact,
repeatable result with no AI call *(guide)*. Keep each reasoning field to one value and one task,
and validate its output with a rule where possible.

## Requirements and the enablement gate

- **Formula fields and reasoning fields** must both be enabled for the organization. Reasoning
  fields are Limited Availability and billed separately — ask Rossum support *(guide)*.
- **The reasoning gate is not enforced by the schema API.** A schema PATCH adding a correctly-shaped
  reasoning field is accepted on an org that cannot run it; the field then never produces a value,
  with no error anywhere *(verified, non-enabled sandbox)*. Confirm entitlement before designing
  around reasoning fields — "the PATCH worked" is not evidence.
- **The `memory` block needs a separate feature, *memory fields*, which is behind a feature flag —
  not generally released** *(status as of 2026-12-15, confirmed by Rossum product — re-check, this
  will change)*. While flagged, Rossum has to switch it on per org; do not promise it in a SOW
  without that confirmation. Here the gate *is* enforced: without
  it the schema cannot be saved *(guide)*.
- The model runs on AWS Bedrock in the region of the Rossum environment *(guide)* — relevant when a
  customer asks about data residency.

## Schema shape

**Reasoning is not a schema `type`.** The field is a normal datapoint marked by
**`ui_configuration.type: "reasoning"`**. Sending `"type": "reasoning"` is rejected
(`reasoning not among date,number,enum,string,button`) — the wrong axis, not a typo *(verified)*.

```jsonc
{
  "category": "datapoint",
  "id": "epd_percent",
  "label": "EPD %",
  "type": "number",                          // string | number | date | enum
  "ui_configuration": { "type": "reasoning", "edit": "disabled" },
  "prompt": "Read payment_terms and notes. Return the early payment discount percentage as a plain number, e.g. 2 or 1.5, without the % sign. If no discount is offered, return an empty value.",
  "context": ["field.payment_terms", "field.notes"],
  "disable_prediction": true,
  "rir_field_names": [],
  "hidden": true
}
```

| Key | Meaning |
|---|---|
| `ui_configuration.type` | `"reasoning"` makes it a reasoning field |
| `prompt` | The instructions. **Required key** — may be `""`, max **5,000 characters** (longer: the schema cannot be saved) *(guide)* |
| `context` | **Required list** of inputs — see [`context`](#context--the-model-sees-only-what-you-select) |
| `type` | `string`, `number`, `date` or `enum` |
| `options` | For `enum`: list of `{"value", "label"}` — switches the field to classification |
| `memory` | Optional — see [Correction memory](#correction-memory-memory-block) |
| `ui_configuration.edit` | `"enabled"` (default) lets a reviewer overwrite the value; `"disabled"` makes it read-only |
| `no_recalculation` | When set, the value is generated once and not recomputed on later events |

- A reasoning field must not carry engine field names: keep `rir_field_names` empty
  (`[]` is the production shape) *(guide)*. `disable_prediction: true` is the conventional
  companion — no engine prediction competing.
- `prompt` / `context` are rejected on any other `ui_configuration.type`. Changing a field away from
  `reasoning` means removing both keys in the same PATCH (see the schema pitfalls in
  [schemas.md](schemas.md#post-schemasvalidate-returns-http-200-for-an-invalid-schema)).

## Output types and where the value is stored

| `type` | What the model must return | Stored in (API / export / formulas) |
|---|---|---|
| `string` | Any text. JSON-shaped text is allowed but stored as plain text | `value` |
| `number` | Plain decimal only: `-12`, `1.5`. No currency, `%`, spaces or thousands separators — anything else is an error | **`normalized_value`** |
| `date` | `YYYY-MM-DD` only — anything else is an error | **`normalized_value`** |
| `enum` | Exactly one option `value`; it cannot return anything outside the list | `value` |

An **empty answer is always allowed** for every type — including `enum` *(guide)*. Read
`normalized_value` for number and date fields downstream, otherwise the value looks missing. If
you need another format (`2%`, `13.12.2026`), use a `string` field.

## `context` — the model sees only what you select

The model receives the values of the fields in `context`, plus this field's own label and
description if selected — **nothing else**: no document image, no OCR text, no email, no other
field *(guide)*. The whole vocabulary is:

- `field.<schema_id>`
- `self.attr.label`, `self.attr.description`

> **`context` entries are not validated** *(verified)*. The schema API accepts `["document"]`,
> `["ocr"]`, `["field.does_not_exist"]` and `["self.attr.bogus"]` — only a non-list value is
> rejected (`Expected a list of items but got type "str"`). An unsupported entry is stored and
> silently contributes nothing, so `"context": ["document"]` passes review and the API and quietly
> starves the model. Treat the vocabulary as closed.

**Inputs reach the model keyed by schema ID** *(guide)*, so refer to them by ID in the prompt
("Read `payment_terms` and `notes` …") and give parked fields IDs that say what they hold
(`page_text_first`, not `hook_output_1`). Several narrow, well-named input fields beat one blob
with hand-rolled `### SECTION` markers.

**Park document content in a field first.** Anything the model needs from the document must be
written to a schema field — by a formula or a hook — and that field named in `context`:

```
hook / formula  ──writes──>  schema field  ──named in──>  reasoning field's context
```

For raw page text, fetch `GET /annotations/{id}/page_data?granularity=texts` (see
[Page data](annotations.md#page-data-ocr-text-and-spatial-data)) and write it to a `string` field with `ui_configuration.type: "data"`
— the `capture-page-text-to-field` part does this. A hook on `annotation_content.initialize`
writing the context field is picked up **in the same run**; no second pass is needed and the
source need not be a formula *(verified with a unique sentinel, repeated with a second one)*.

**Self-describing fields.** With `self.attr.label` / `self.attr.description` selected, a good label
and description carry much of the task, and the prompt can be short or `""`:

```jsonc
"type": "string",
"label": "Invoice country (ISO alpha-3)",
"description": "ISO 3166-1 alpha-3 code of the sender's country. If unclear, UNK.",
"prompt": "",
"context": ["field.sender_address", "self.attr.label", "self.attr.description"]
```

## Writing the prompt

Rossum wraps the prompt in a fixed template that states the field's type and options (plus label
and description when selected), adds the format rules for numbers and dates, and tells the model to
treat all inputs — your prompt included — as data, so text inside a document is not meant to change
its role. Your text is appended as "additional instructions". The model writes a short
justification for itself that is neither stored nor shown; only the value is kept *(guide)*.

- **Define the exact output** — format, unit, decimals, case: "ISO 3166-1 alpha-2 code in upper
  case, e.g. `DE`."
- **Define the empty case** — "If no discount is offered, return an empty value." Without it the
  model tends to guess.
- **Give 2–3 input → output examples** for tricky notations: `2/10 net 30 -> 2`,
  `1.5% 20, NET 45 -> 1.5`, `Net 30 -> empty`.
- **Say which input wins** when two disagree.
- **Keep the answer short.** The whole response (justification + value) is capped at ~1,000 tokens;
  ask for a value, not lists or explanations.
- **Prefer `enum` options** to free text when the possible answers are known.
- **Curly braces are f-string syntax.** The prompt is read like a Python f-string: `{field.schema_id}`
  inserts that field's value. **Any other brace** — e.g. an example JSON output `{"rate": 2}` —
  makes the text unreadable as an f-string; it is then **sent as written, no values are inserted,
  and no error is shown** *(guide)*. Describe JSON shapes in words, or drop all braces.

## Line items

- A reasoning field **inside** the line-items table whose `context` names columns of the same
  table runs **once per row** on that row's values *(guide)* — billed per row.
- A reasoning field **outside** the table that names a table column receives **all rows of that
  column as a list**.

## Earlier answers are reused — three mechanisms

Three separate mechanisms can return a value **without asking the model**. Two are always on and
cannot be switched off; removing the `memory` block does not stop them *(guide)*.

| | 1 · Result cache | 2 · Confirmed-value reuse | 3 · Correction memory |
|---|---|---|---|
| On | Always | Always; not switchable per field | Only with a `memory` block + *memory fields* feature |
| Matches when | Same input values **and** same prompt and field settings as an earlier call | Same queue, same field, exactly the same input values | The `index_formula` key is exactly the same text |
| Learns from | Every AI answer, including empty ones | Every **human** confirmation (not automated) — for every reasoning field, so values the user merely kept count, not only corrections | Only values a user **edited**, on confirm (or via a rule) |
| Returns | The earlier AI answer | The value confirmed **most often** for those inputs; never an empty value (a blank confirmation is not reused) | The last stored correction for that key |
| After a prompt change | Not reused — the model is asked again | **Still reused** — the prompt is not part of the match | **Still reused** |

What follows from this:

- **A prompt edit refreshes mechanism 1 only.** On a queue with confirmed history, known inputs keep
  returning their confirmed values — the queue can look correct while the prompt is wrong, or a
  fixed prompt can look ineffective. Judge prompt changes on inputs the queue has never seen.
- **One correction does not guarantee the next document gets it:** if another value was confirmed
  more often for the same inputs, that value wins.
- **Nothing is generalised.** An input differing by one character, a space or a date is a new input.
  Volatile inputs (dates, document numbers) in `context` defeat reuse — and add cost.
- **Confirming a document teaches mechanism 2**, including for hidden reasoning fields AP never
  looked at. Users need to know that what they confirm affects later documents with the same
  inputs.
- The model runs with no randomness: the same input and prompt normally give the same answer.

## Correction memory (`memory` block)

Use it when one correction should apply beyond the exact same inputs — e.g. to every document of a
vendor:

```jsonc
"memory": {
  "type": "master_data_hub",
  "index_formula": "f\"{field.vendor_id}|{field.currency}\"",
  "configuration": { "dataset": "epd_percent_memory" }
}
```

- Needs the *memory fields* org feature — **behind a feature flag, not generally released**
  *(as of 2026-12-15 — re-check)*; enforced — the schema will not save without it.
- Exactly one provider: `"type": "master_data_hub"` or a custom memory hook (`hook_interface`).
- `index_formula` is a formula (max 2,000 characters) that builds the match key. **Empty key →
  nothing is matched or learned.**
- Corrections are stored in the MDH dataset named in `configuration.dataset`, created on the first
  learn. Memory is **shared by every queue using the same dataset**.
- **Add the block before documents are processed** — a value can only be learned on a document that
  was evaluated with it.
- Queue setting **`settings.memory_learning_mode`** (in the queue's `settings` object — seen as
  `"automatic"` in an exported production-like config *(verified)*): `automatic` (default) learns on
  confirm; `manual` stops that, and a rule with a *learn memory* action can learn on confirm or
  after export instead *(guide)*. **That rule action is not in the public API spec** (Dec 2026: the
  rule action types are `show_message`, `add_automation_blocker`, `change_status`, `change_queue`,
  `add_label`, `remove_label`, `show_field`, `hide_field`, `add_validation_source`, `send_email`,
  `custom`, `exclude_from_training`) — confirm with Rossum before designing around it.
- `memory`, `index_formula` and `memory_learning_mode` are **not in the public API spec** either —
  consistent with the feature being flagged (as of 2026-12-15); they do appear in exported org configurations.
- **The `memory` block is not reasoning-only.** The same shape sits on `enum` fields with
  `ui_configuration.type: "lookup"` (a datapoint type the API spec lists alongside `reasoning`,
  configured with a `matching` block) *(verified in an exported config)*. Observed keys are built
  with a field-name prefix per part and `default_to`, e.g.
  `f"vendor;item_code:{default_to(field.item_code, "")};currency:{default_to(field.currency, "")}"`
  — note such a key is never empty, so it always matches and learns.

Unless marked otherwise, the above is *(guide)*.

## When it recomputes

- Changed `context` content, re-extract, and **soft re-fire** (`start → content/validate → cancel`)
  all re-evaluate the field — evaluation runs the reuse lookups first, so it does not guarantee a
  fresh model call. On a sandbox document with no confirmed history, a prompt edit took
  effect on a soft re-fire with byte-identical input *(verified)* — consistent with mechanism 1
  being keyed on the prompt. On a queue with confirmed history, mechanism 2 can still return the
  old value; see above.
- **All context fields empty → empty value, no AI call** *(guide)* — a cost lever, see
  [Design patterns](#design-patterns).
- `no_recalculation` pins the first generated value.

## Testing a reasoning field

1. Collect **20–50 documents with known correct answers**, including ones whose answer should be
   empty and the hardest notations you know.
2. **Test in a new queue** (e.g. a copy of production): confirmed values are kept per queue, so the
   copy starts without them. If the field uses memory, point the copy at its **own**
   `configuration.dataset`. Inputs the model already answered with the same prompt return the
   cached answer — that is still the model's own answer.
3. Compare every value to the expected one, fix the prompt, repeat on the same set.
4. After go-live, check a weekly sample of documents with **new** input values, not the whole
   queue history.

*(guide)*

## Limits

| Limit | Value | What happens |
|---|---|---|
| Prompt (stored text, before values are inserted) | 5,000 characters | Schema cannot be saved |
| Full text sent to the model (template + prompt with values inserted + all input values + `enum` options) | ~16,000 characters | `invalid_input`, model not called — possible with a short prompt when an input is a long text field or a table column |
| Response (value + justification) | ~1,000 tokens | `max_tokens_reached`; the next evaluation tries again |
| Wait for the answer | 120 seconds | `timeout` |
| `index_formula` | 2,000 characters | — |
| All context fields empty | — | Empty value, model not called |

*(guide)*. `enum` options travel in the template: ~300 options of typical label length take about
10,000 characters — most of the input budget before any input value is added. Trim the list to the
options the customer actually uses.

## Errors and troubleshooting

| You see | Likely cause | What to do |
|---|---|---|
| Empty value, no error | All context fields empty; the model found no answer; or the org is not enabled | Check inputs have values; define what counts as an answer; confirm enablement |
| Correct on old documents, wrong on new | Old inputs return confirmed values (mechanism 2) | Tune on new inputs |
| Prompt edit "does nothing" | Same as above | Test on unseen inputs / a queue copy |
| Values not inserted into the prompt | Non-f-string braces in the prompt — sent verbatim, no error | Remove the other braces |
| `Error computing reasoning fields: max_tokens_reached` | Answer too long | Ask for a shorter output |
| `…: invalid_input` | Prompt + inputs too long | Fewer or shorter inputs; trim `enum` options |
| `…: invalid_llm_output` | Non-empty number/date in the wrong format | State the format, or use `string` |
| `…: timeout` | No answer in 120 s | Retry; report to Rossum support with the annotation URL if it repeats |
| `…: unspecified` | Service error, or the response could not be read (raw text is never used as the value) | Retry; if it repeats for the same inputs, simplify the prompt and report |
| `Failure encountered while computing reasoning fields.` | All reasoning fields of the document failed together (connection problem) | Retry; report with the annotation URL if it repeats |
| Number or date "missing" in the export | Export reads `value` | Read `normalized_value` |
| Corrections never remembered by memory | Feature not enabled, `memory_learning_mode` is `manual`, or the key is empty | Check enablement, queue setting, `index_formula` |

*(guide)*

## Design patterns

**Gate the model with an input formula.** Since all-empty context means no call, feed the
reasoning field a hidden formula that is empty whenever no AI answer is needed — e.g. a line's
description + item code only when the line has no matched PO line *and* the target field is still
empty; otherwise `""`. PO-backed lines, remembered values and human picks then cost nothing.

**AI as one step in a chain (suggest → write → flag).**

1. A formula parks the inputs (and, for a choice among candidates, the candidate list) in hidden
   fields.
2. The reasoning field (`enum` where possible) proposes a value.
3. A small function hook copies the proposal into the real target field and sets a hidden *source*
   field (`ai`).
4. A rule warns ("chosen by AI — check it") and blocks automation while the source is `ai`; the
   user confirms or changes, and that confirmation feeds mechanism 2.

If the gating formula reads the target field the hook writes, the reasoning value goes blank after
the write. The writer hook must treat **blank as "nothing new", never as "clear"** — keep the
written value and its source field.

## Go-live checklist

- [ ] Formula and reasoning fields (and *memory fields*, if used) enabled for the org
- [ ] `context` holds every value the answer needs — and those fields are extracted on real documents
- [ ] Prompt defines format, empty case and 2–3 examples; no stray curly braces
- [ ] Number/date consumers read `normalized_value`
- [ ] Tested on documents the queue has never seen, against expected values
- [ ] Exact logic (maths, dates, counting) moved to formula fields
- [ ] Memory decided: yes/no, match key, dataset name (separate dataset for test copies) — and, while memory is flagged (it was on 2026-12-15), the flag confirmed by Rossum for this org
- [ ] Users told that what they confirm affects later documents with the same inputs
