# Coupa Integration Baseline (CIB) — Detailed Reference

## Contents

- 0. Which CIB am I looking at?
- 1. Architecture Overview
- 2. Scoping the Deployment [2.0]
- 3. Schema Structure
- 4. Data Import — Coupa to Rossum
- 5. Master Data Hub — Matching & Enrichment
- 6. Business Rules Validation
- 7. Export Pipeline — Rossum to Coupa
- 8. E-invoicing [2.0]
- 9. Serverless Functions
- 10. Duplicate Detection
- 11. Tagging System
- 12. UOM & Line Type Logic
- 13. Credit Note Handling
- 14. Customization Guide
- 15. Hook Execution Order
- 16. Required OAuth Scopes
- 17. Troubleshooting Guide
- 18. Quick Reference — All Datasets
- 19. Quick Reference — All Hooks

## 0. Which CIB am I looking at?

**Naming.** CIB is now also called **AP Base**; the two names are interchangeable. Object names keep the CIB form (` (CIB)` suffixes), so search for `CIB`. **[3.0.0]** renamed the `Coupa Integration Baseline` workspace to `Queue Templates` and its two queues (with their schemas and inboxes) to `Line level taxation template` and `Header level taxation template`; up to v2.3.0 they were `AP Documents - line level taxation` and `AP Documents - header level taxation`. The two extraction engines kept the old names. **[3.1.0]** dropped the order numbers from every workspace name — `Inbox`, `Belgium`, `Poland`, `France`, `Germany`, `Italy`, `Mexico`, `Romania`, `United States` (up to v3.0.0 `1. Inbox`, `2. Belgium` … `9. United States`), plus the new `Serbia`, `Norway`, `Denmark` and `United Arab Emirates`. Rossum lists workspaces by name, so `10. Serbia` would have sorted before `2. Belgium`. Queue names did not change; search for a workspace by its country name, never by a numbered one.

Two baselines are in production. **CIB 2.0 is a fresh install only — there is no in-place upgrade path from 1.x**, so an organisation runs one or the other, never a mixture. Establish which one before answering anything about a live org: the queue topology, the export chain and the hook names all differ.

| Signal | CIB 1.x | CIB 2.0 |
|---|---|---|
| Workspaces / queues | 1 / 2 | 6 / 7 (v2.0.x); 8 / 9 from v2.1.0; 9 / 10 from v2.2.0; 10 / 11 from v3.0.0; 14 / 15 from v3.1.0 |
| Country queues, e-invoicing inbox | absent | present — BE / PL / FR / DE; + IT / MX from v2.1.0; + RO from v2.2.0; + US (header-level taxation, no e-invoicing) from v3.0.0; + RS / NO / DK / AE from v3.1.0 |
| Baseline workspace / queue names | `Coupa Integration Baseline` / `AP Documents - line level taxation`, `… - header level taxation` | the same up to v2.3.0; `Queue Templates` / `Line level taxation template`, `Header level taxation template` from v3.0.0. Country workspaces numbered (`2. Belgium`) up to v3.0.0, plain country names (`Belgium`) from v3.1.0 |
| Rule names | prefixed `TEST - ` | no prefix |
| Rule count | 48 | 53 (v2.0.x); 55 from v2.1.0; 56 from v2.2.0; 58 from v2.3.0; 77 from v3.0.0; 81 from v3.1.0 |
| Master-data import hooks | `Coupa Webhook Import - X (CIB)`, `type: webhook` | `Coupa Master Data Import - X (CIB)`, `type: job` |
| Export chain | 8 webhooks, four of them `… - parse response` | 5 `Export Pipeline - N.` serverless functions |
| Coupa API responses stored in | schema fields (`api1_response_body`, …) | `document_relations` |
| Baseline queue IDs (source org) | 1260377 line, 1260388 header | 2766927 line, 2766928 header |
| Line-level engine fields | 43 | 63 (v2.0.x); 72 from v2.1.0 (unchanged through v3.0.0); 75 from v3.1.0 |
| Email templates | 10 | 35 (v2.0.x); 45 from v2.1.0; 50 from v2.2.0; 55 from v3.0.0; 75 from v3.1.0 (five per queue) |
| `_cib_deploy_manifest` collection (optional) | `cib_version: v1.x.y` | `cib_version: v2.x.y` or `v3.x.y` |

**In a live org** — the queue count is the fastest signal:

```
rossum_list_queues    # 2 queues -> 1.x;  7, 9, 10, 11 or 15 queues incl. "E-invoicing Inbox" -> 2.0 (9 = v2.1.0 with IT and MX; 10 = v2.2.x/v2.3.0 with RO; 11 = v3.0.0 with US and the "… taxation template" queues; 15 = v3.1.0+ with RS, NO, DK and AE)
rossum_list_hooks     # "Coupa Webhook Import - …" -> 1.x;  "Coupa Master Data Import - …" -> 2.0
```

**The `_cib_deploy_manifest` Data Storage collection is optional, but when present it is the strongest signal.** Some deployment tooling writes it after the deploy: one document holding `cib_version`, the deploy run id and every object the deploy created. The release and the CIB deploy tool do not create it, so its absence proves nothing. Read it with `data_storage_find` before you infer the baseline from the topology; if it does not exist, use the signals above.

**In a pulled prd2 tree:**

```bash
ls <org>/<dir>/workspaces        # 1 workspace -> 1.x;  6 -> 2.0 (v2.0.x);  8 -> v2.1.0;  9 -> v2.2.x/v2.3.0;  10 incl. "Queue Templates" -> v3.0.0;  14, names without numbers -> v3.1.0+
ls <org>/<dir>/rules | head -1   # "TEST - …" -> 1.x
```

Throughout this reference, a heading or row tagged **[1.x]** or **[2.0]** applies only to that baseline; **[2.1.0]** marks what v2.1.0 added on top of 2.0 — the Italian and Mexican country queues, their ingestion configurations and routing rules, the CFDI section and `item_po_line_number`. **[2.2.0]** marks the Romanian country queue, its RO-CIUS ingestion configuration and routing rule; **[2.3.0]** marks the contract-export, description-length and e-invoice country-routing changes. **[3.0.0]** marks the US queue and the `Queue Templates` renames, credit notes linked to their original invoice (a new import job, dataset, MDH configurations, fields and rules), the schema-formula refactoring (Coupa rounding, tax rates, charges, one credit-note sign rule, sum checks), the export changes (tags, buyer tax registration, contract on every line, tax-code rate), the removed fields and the Store-template code bumps. **[3.1.0]** marks the Serbian, Norwegian, Danish and UAE country queues with their ingestion configurations, routing rules and routing signals, the workspaces renamed without order numbers, the Invoice From / Ship From address fields, `delivery_number`, the header service period from e-invoices and the `period-start-date` / `period-end-date` export, the amount lines of non-PO documents, the negative-line and zero-quantity fix, and the e-invoice mapping fixes. v2.2.1 only cleared a stray `rir_url` on the RO queue (see 1.2). The release `CHANGELOG.md` in [rossumai/rossum-coupa-integration](https://github.com/rossumai/rossum-coupa-integration) is the authoritative per-version list, and from v3.0.0 the release also publishes the AP Base documentation (configuration, extraction schemas, e-invoicing mappings) at [rossumai.github.io/rossum-coupa-integration](https://rossumai.github.io/rossum-coupa-integration/). Every 2.x release, and 3.0.0 and 3.1.0, is still 2.0 in every respect this reference distinguishes: same export chain, same import jobs (3.0.0 adds one), same fresh-install rule. 3.1.0 adds no hook and no import; like every release it is for new deployments only, and an org deployed from 3.0.0 is not upgraded to it. 3.0.0 is a major version because names and behaviour a customisation can depend on changed — review a customisation built on 2.x before reusing it on 3.0.0. Untagged content applies to every baseline — the MDH matching cascades and every shared schema formula up to v2.3.0, and all 48 baseline rules, are carried into 2.0 unchanged; where 3.0.0 changed them, the text says so. What 2.0 *did* change in the schema is listed in section 3.

**Names and IDs**. Every shipped hook and rule name ends in ` (CIB)` — e.g. `MDH - Main (CIB)`, `PO is Closed (CIB)` — except the hook `Coupa E-Invoicing`, the `Move to XX queue` rules (four on v2.0.x, six from v2.1.0, seven from v2.2.0, eleven from v3.1.0; the US queue has none), `KSeF Offline Invoice (PL)` and the inactive 1.x `Export Pipeline - Request Processor`. Search by the full name. Every numeric hook, rule, queue, schema and engine ID in this reference is a **source-org ID** of the release; a deployed organisation gets its own, so use the IDs to recognise the shape, never to address objects.

---

## 1. Architecture Overview

The Rossum–Coupa integration has three layers:

1. **Technical Integration Components** — Coupa master-data import, export pipeline, MDH, formula fields, native Rules
2. **Coupa Integration Baseline (CIB)** — the pre-configured business logic (this reference)
3. **Customized Integration** — customer-specific enhancements on top of CIB

### 1.1 Data Flow

The PDF path is the same in both baselines:

```
Coupa Master Data ──(scheduled import)──> Rossum Data Storage
                                              │
Document arrives (email/upload/API) ──> Rossum AI Extraction
                                              │
                                        Formula Fields (calculations, transformations)
                                              │
                                        Master Data Hub (matching & enrichment)
                                              │
                                        Native Rules (validation & messages)
                                              │
                                        User Review (if needed)
                                              │
                                        Export Pipeline ──> Coupa Invoice/Credit Note
```

**[2.0]** Structured e-invoices enter differently. Coupa — not Rossum — receives them from the Peppol network, a national platform or a supplier portal, and hands them to Rossum for enrichment:

```
Peppol / national platform ──> Coupa ──(upload + invoice_enrichable_document)──> E-invoicing Inbox
                                                                                      │
                                                        Coupa E-Invoicing maps XML -> schema fields
                                                                                      │
                                                        routing rule on source_country (on confirm)
                                                                                      │
                                                                   Country queue (BE / PL / FR / DE; + IT / MX [2.1.0]; + RO [2.2.0]; + RS / NO / DK / AE [3.1.0])
                                                                                      │
                                                        full CIB logic -> Export Pipeline -> Coupa
```

From the country queue onwards an e-invoice is processed exactly like a PDF. See [8. E-invoicing](#8-e-invoicing-20).

### 1.2 Queue Topology

**[1.x] — one workspace, two queues:**

| Queue | ID | Taxation Model | Typical Region | Key Differences |
|-------|----|---------------|----------------|-----------------|
| **AP Documents - line level taxation** | 1260377 | Tax codes per line item | Europe, APAC | Has `fully_tax_coded` check, per-line tax rates/amounts, charges table with tax per charge |
| **AP Documents - header level taxation** | 1260388 | Single tax at header | US | No tax codes, shipping/handling/misc charges as separate fields, simpler submission logic |

**[2.0] — six workspaces, seven queues; [2.1.0] eight workspaces, nine queues; [2.2.0] nine workspaces, ten queues; [3.0.0] ten workspaces, eleven queues; [3.1.0] fourteen workspaces, fifteen queues.** The workspace column gives the v3.1.0 names; up to v3.0.0 they carried an order number, shown in brackets:

| Workspace | Queue | ID | Role |
|---|---|---|---|
| Coupa Integration Baseline (**[3.0.0]** `Queue Templates`) | AP Documents - line level taxation (**[3.0.0]** `Line level taxation template`) | 2766927 | Baseline AP queue, line-level taxation |
| Coupa Integration Baseline (**[3.0.0]** `Queue Templates`) | AP Documents - header level taxation (**[3.0.0]** `Header level taxation template`) | 2766928 | Baseline AP queue, header-level taxation |
| Inbox (`1. Inbox`) | E-invoicing Inbox | 2860788 | Triage only — maps e-invoice XML, then routes |
| Belgium (`2. Belgium`) | AP Documents - BE | 2860789 | Full AP queue |
| Poland (`3. Poland`) | AP Documents - PL | 2841935 | Full AP queue + KSeF section |
| France (`4. France`) | AP Documents - FR | 2868272 | Full AP queue + Peppol party fields |
| Germany (`5. Germany`) | AP Documents - DE | 3013757 | Full AP queue |
| Italy (`6. Italy`) **[2.1.0]** | AP Documents - IT | 3242608 | Full AP queue + `split_payment_mechanism` |
| Mexico (`7. Mexico`) **[2.1.0]** | AP Documents - MX | 3251179 | Full AP queue + CFDI section |
| Romania (`8. Romania`) **[2.2.0]** | AP Documents - RO | 3351481 | Full AP queue |
| United States (`9. United States`) **[3.0.0]** | AP Documents - US | 3405758 | Full AP queue, header-level taxation; no e-invoice format |
| Serbia **[3.1.0]** | AP Documents - RS | 3415175 | Full AP queue |
| Norway **[3.1.0]** | AP Documents - NO | 3415247 | Full AP queue |
| Denmark **[3.1.0]** | AP Documents - DK | 3415263 | Full AP queue |
| United Arab Emirates **[3.1.0]** | AP Documents - AE | 3415514 | Full AP queue |

Every country queue is a **complete AP processing queue** carrying the whole CIB logic — matching, validation, enrichment, tagging and the export pipeline. PDFs for that country can be sent straight to it. The Inbox is the only queue that is *not* a processing queue: it has no export pipeline and no matching, and documents leave it by routing rather than by export.

**[3.0.0] The US queue** is a copy of the header-level taxation queue — tax as one amount on the header, no tax codes — on the same engine, hooks and rules as that queue (its schema is node-for-node the header-level one, 228 nodes). It receives PDFs by email or upload only: there is no US ingestion configuration and no `Move to US queue` rule, and `Coupa E-Invoicing Status Sync (CIB)` is not bound to it. The renamed `Queue Templates` queues are still complete AP queues with every hook and rule bound; the release presents them as the queues to copy when a new queue is needed.

**[3.1.0] The RS, NO, DK and AE queues** are copies of the RO queue (each built from the previous one): line-level taxation engine, the same 26 hooks and 65 rules as every other e-invoicing country queue, schema identical to RO's apart from `country_code`. Each has a `Move to XX queue` rule on the Inbox, a `Coupa E-Invoicing` configuration (8.4) and the status sync, and trains the line-level engine.

Each country queue carries the locale of its market — `nl_BE`, `pl_PL`, `fr_FR`, `de_DE`, `it_IT`, `es_MX`, **[2.2.0]** `ro_RO`, **[3.0.0]** `en_US` (US), **[3.1.0]** `sr_Latn_RS`, `nb_NO`, `da_DK` and `ar_AE` (Rossum has no `en_AE`). Market locales start with v2.1.0; earlier trees had `en_GB` on every country queue. The baseline queues keep `en_GB` (line level) and `en_US` (header level), the Inbox `en_GB`.

**Quality spot check.** **[3.0.0]** every queue has `quality_spot_check_percentage` 0.02 — 2 % of the documents a queue would automate go to review, Rossum's default for new queues. Up to v2.3.0 the Inbox, BE, PL, FR and both baseline queues shipped 0 (DE, IT, MX and RO already 0.02); Rossum no longer accepts values below 0.001, and a stored 0 takes effect as that minimum.

> **Do not deploy v2.2.0.** It shipped the RO queue with `rir_url` set to a cluster-internal extraction-service address, which made the deploy fail. v2.2.1 sets it to `null`, like every other CIB queue. If a queue's `rir_url` is not `null`, treat it as this defect.

These are the source-org IDs of the CIB release. A deployed organisation gets its own — use them to recognise the shape, not to address objects.

### 1.3 Extraction Engines

Both baselines deploy two dedicated, learning-enabled engines. **[1.x]** a 43-field line-level and a 41-field header-level engine, each bound to its one queue. **[2.0]** the two below:

| Engine | ID | Fields | Bound queues |
|---|---|---|---|
| AP Documents - line level taxation | 56992 | 63; **[2.1.0]** 72; **[3.1.0]** 75 | baseline line-level, E-invoicing Inbox, BE, PL, FR, DE — **six queues**; **[2.1.0]** + IT, MX — **eight**; **[2.2.0]** + RO — **nine** (unchanged in 3.0.0); **[3.1.0]** + RS, NO, DK, AE — **thirteen** |
| AP Documents - header level taxation | 56991 | 41; **[2.1.0]** 42 | baseline header-level — one queue; **[3.0.0]** + US — **two** |

The line-level engine is **shared by six queues (eight on v2.1.0, nine from v2.2.0, thirteen from v3.1.0)**, which matters when removing any of them — see [2.4 Never remove](#24-never-remove). **[3.0.0]** the header-level engine is shared too, by the header-level template and the US queue. The engines keep their `AP Documents - … taxation` names in 3.0.0 and 3.1.0, although the baseline queues no longer carry them; the field counts did not change in 3.0.0. **[3.1.0]** the line-level engine gains three fields — `delivery_number`, `invoice_from_address_json`, `ship_from_address_json` — 75 in all; the header-level engine stays at 42 (117 engine fields in the release).

On an engine-bound queue the schema and the engine must agree: every extracted field needs a matching engine field, and the schema field must not carry `rir_field_names`. Adding an extracted field means creating the engine field first, then the schema field. One harmless leftover: `charge_type` carries `rir_field_names` on every line-engine schema and has no engine field.

**[2.1.0]** The nine new line-engine fields are `item_po_line_number` and the eight CFDI fields (3.15); the header-level engine gained `item_po_line_number` only. **Binding a queue to an engine and training the engine on it are separate settings**: a queue uses the engine through its own `engine`, but contributes to training only if it is listed in the engine's `training_queues`. In v2.1.0 the IT and MX queues use engine 56992 but are **not** in its `training_queues`, which still lists the six v2.0 queues. **[2.2.0]** `training_queues` lists all nine queues that use the engine, IT, MX and RO included. In an org deployed from v2.1.0, add IT and MX when the customer should train on those markets: `rossum_get /api/v1/engines/<id>` shows the list. **[3.0.0]** the header-level engine's `training_queues` lists the header-level template and the US queue; up to v2.3.0 it listed only the header-level baseline queue. The line-level engine's list is unchanged in 3.0.0 (the line-level template, the Inbox and the seven e-invoicing country queues). **[3.1.0]** it lists all thirteen queues on the engine, RS, NO, DK and AE included.

Only **some** fields populated from an e-invoice mapping carry `score_threshold: 0` — 22 of the 54 mapped schema ids on the Inbox schema, 13 of 45 on BE (v2.0.x counts; **[2.1.0]** adds `item_po_line_number`, also at `score_threshold: 0`, to every configuration, and the CFDI fields on the Inbox). `document_id`, `amount_total`, `date_issue`, `sender_name`, `iban` and others do not. For the fields that have it, extraction confidence never blocks automation while they remain trainable; the others use the normal threshold. **[3.1.0]** the three new fields (`delivery_number` and the two address JSON fields) are captured with `score_threshold: 0`.

### 1.4 Document Workflows

- **Non-PO (Draft)**: No PO number — always drafted in Coupa. Custom account coding can enable submission. **[3.1.0]** every line is exported as an amount line (`InvoiceAmountLine`, the line's net as its price), see 12.
- **PO-backed (Submit or Draft)**: PO matched — submitted if all conditions met (tax coded, no mismatches, not credit note, enforce_draft=No).
- **Contract-backed (Submit or Draft)**: Contract matched with default billing — submitted if conditions met. **[3.0.0]** on line-level taxation queues only when fully tax coded, like a PO-backed one (up to v2.3.0 it was submitted with uncoded lines). **[3.1.0]** not PO-backed, so its lines are amount lines like a non-PO document's.
- **Credit Notes**: up to v2.3.0 always drafted in Coupa regardless of other conditions. **[3.0.0]** linked to their original invoice and submitted under the invoice conditions once the original is matched and, for a PO-backed original, every line has its original line (see [13](#13-credit-note-handling)).

---

## 2. Scoping the Deployment [2.0]

**CIB 2.0 deploys everything, every time.** The init script has no country or feature switches: a customer who processes no e-invoices, or who operates in only some of BE / PL / FR / DE (/ IT / MX on v2.1.0; / RO from v2.2.0; / US from v3.0.0; / RS / NO / DK / AE from v3.1.0), still gets all seven queues — nine on v2.1.0, ten from v2.2.0, eleven from v3.0.0, fifteen from v3.1.0. Trimming the deployment to what they actually use is a normal part of the handover.

**Do it before any document is uploaded.** Queue deletion is asynchronous with a 24-hour grace window, and an annotation sitting in a queue you are about to delete turns a two-minute cleanup into a migration.

### 2.1 Which profile is this customer?

| Customer | Keep | Remove |
|---|---|---|
| No e-invoicing, one taxation model | the baseline queue for that model | the Inbox, all e-invoicing country queues, the other baseline queue, all e-invoicing hooks; **[3.0.0]** the US queue unless the row below applies |
| No e-invoicing, both taxation models | both baseline queues | the Inbox, all e-invoicing country queues, all e-invoicing hooks; **[3.0.0]** the US queue unless the row below applies |
| E-invoicing in some of the shipped countries (BE/PL/FR/DE; + IT/MX on v2.1.0; + RO from v2.2.0; + RS/NO/DK/AE from v3.1.0) | the Inbox + the country queues they operate in | the country queues they do not, and each one's ingestion configuration |
| E-invoicing in a country CIB does not ship | the Inbox + baseline queues | nothing — this is a build, not a prune: a new country queue, schema, ingestion configuration and routing rule are required |
| **[3.0.0]** US documents with header-level taxation (combines with any row above) | `AP Documents - US` — it can stand in for the header-level template | nothing extra: the US queue has no ingestion configuration, routing rule or status sync |

A customer who receives both e-invoices and PDFs for the same country normally runs both through that country's queue and needs no baseline queue at all.

**[3.0.0] The US queue** is not part of e-invoicing: it has no ingestion configuration, no routing rule and no status sync. Keep it for US documents with header-level taxation; remove it like any other country (2.2 steps 3–5 — there is nothing to do for steps 1 and 2). It shares the header-level engine with the header-level template, so deleting both queues takes that engine with them (2.4).

### 2.2 Removing a country

For each dropped country `XX`, in this order:

1. **Routing rule** — delete `Move to XX queue`. Do this *first*: a routing rule pointing at a deleted queue is a rule that fires and fails.
2. **Ingestion configuration** — in the `Coupa E-Invoicing` hook, delete the configuration(s) whose `source_country` literal is `XX` (see [8.4 Format coverage](#84-format-coverage)). Left in place, the XML still maps, still lands in the Inbox, and then has nowhere to go.
3. **Queue-scoped rules** — remove the queue from the `queues` array of every rule listing it. The 48 baseline rules split 36 / 8 / 4: 36 are bound to every AP queue, 8 to the line-level queue and every country queue, and 4 to the header-level queue only (see 6). A country queue therefore appears in 44 of them. **[2.3.0]** adds two common rules (`Description Too Long …`, see 6.1): 50 baseline rules split 38 / 8 / 4, and a country queue appears in 46. **[3.0.0]** 69 baseline rules split 58 / 7 / 4 — 19 new common rules (credit notes, PO-line mismatches, the `Show … (final)` rules, see 6.5), and `Required - Total Amount or Total Without Tax` moved from the line-level group to the common one. An e-invoicing country queue appears in 65 of them (PL in 66 with `KSeF Offline Invoice (PL)`), the US queue, like the header-level template, in 62 (58 common + 4 header-level). **[3.1.0]** the same 69 rules and split; RS, NO, DK and AE appear in 65 each.

   **For a live org, read the bindings from the API.** `rossum_list_rules` (or `GET /api/v1/rules?queue=<id>`) is authoritative. The v2.1.0 release tree was pulled without `prd2 pull --all`, so its 48 rule files' `queues` arrays listed only the six v2.0 AP queues and **v2.1.0 shipped with no baseline rule bound to IT or MX**. In an org deployed from v2.1.0, check that the IT and MX queues have their 44 rules. Fixed in v2.2.0, whose rule files bind all country queues.
4. **Hook bindings** — remove the queue from the `queues` array of every hook bound to it.
5. **Queue, then workspace** — delete the queue, then the now-empty workspace. `rossum_delete_queue` cascade-deletes the queue's schema and inbox.
6. **Poland only** — also delete hook `Get Barcodes - KSeF PL (CIB)` and rule `KSeF Offline Invoice (PL)`. Both are bound to the PL queue alone and are dead weight without it.

If **every** country goes, apply 2.3 as well — an Inbox with no country queue to route to is a document trap.

### 2.3 Removing e-invoicing entirely

1. Apply 2.2 for every country.
2. Delete any remaining `Move to XX queue` rules (BE/PL/FR/DE; + IT/MX on v2.1.0; + RO from v2.2.0; + RS/NO/DK/AE from v3.1.0).
3. Delete hooks `Coupa E-Invoicing`, `Coupa E-Invoicing Status Sync (CIB)`, `Coupa E-Invoicing Status Sync - Inbox (CIB)` and `Get Barcodes - KSeF PL (CIB)`.
4. Delete the `E-invoicing Inbox` queue, then its workspace (`1. Inbox` up to v3.0.0, **[3.1.0]** `Inbox`).
5. On the Coupa side, stop pointing the enrichment integration at Rossum — there is no longer a queue to receive `invoice_enrichable_documents`.

What remains is a 1.x-shaped deployment — the two baseline queues carrying the full AP flow — on the 2.0 export pipeline.

### 2.4 Never remove

| Object | Why |
|---|---|
| Engine `AP Documents - line level taxation` (56992) | Shared by six queues (eight on v2.1.0, nine from v2.2.0, thirteen from v3.1.0). `rossum_delete_queue` cascade-deletes an engine only when that queue is its **sole** reference, so it survives while any of them remain — and goes with the last one. Deleting the baseline line queue, the Inbox *and* every e-invoicing country queue takes the engine with them (**[3.0.0]** the US queue is not on it). **[3.0.0]** The same holds for `AP Documents - header level taxation` (56991), shared by the header-level template and the US queue. |
| The 12 `Coupa Master Data Import` hooks (**[3.0.0]** 13, with `- Invoices`) | Feed every matching cascade on every queue. Dropping a country changes nothing about the master data. |
| `MDH - Main (CIB)`, `- Payment Terms (CIB)`, `- Tax Codes (CIB)`, `- Coupa Invoice Check (CIB)` | Core matching. All are bound to every AP queue except `MDH - Tax Codes (CIB)`, which is bound to the line-level queue and the country queues only (**[3.0.0]** not to the US queue, which has no tax codes). |
| The 5 `Export Pipeline` hooks, `Handle Coupa Responses`, both `Export Mapping` hooks | The export chain. |
| `Duplicate Handling`, `Metadata Propagator`, the three memorization hooks | Cross-queue services. |
| The 48 baseline rules (50 from v2.3.0, 69 from v3.0.0) | Only their `queues` bindings change. |

### 2.5 Traps

**Ingestion configurations are ordered and country-specific.** `Coupa E-Invoicing` evaluates its configurations in order — six on v2.0.x, eight on v2.1.0, nine from v2.2.0, thirteen from v3.1.0; the first matching `trigger_condition` wins. From v2.0.1 the five UBL and CII configurations (six with RO-CIUS from v2.2.0, ten with RS, NO, DK and AE from v3.1.0) test the buyer's country — from v2.3.0 through an ordered resolution, see [8.4](#84-format-coverage) — and the national formats match on a root element only their country uses — KSeF `Faktura`, and on v2.1.0 FatturaPA `FatturaElettronica` and the CFDI 4.0 `Comprobante` — so a document whose buyer country is not a shipped one matches **nothing** and stays in the Inbox unmapped. That is deliberate — visible and unmapped beats silently attributed to the wrong country. Drop a country's configuration when you drop its queue, or its invoices will map and then strand. On **v2.0.0** the CII/France configuration is a catch-all; see [8.4](#84-format-coverage) before assuming a dropped country is really gone.

**[3.1.0] A CII invoice with an RS, NO, DK or AE signal stays in the Inbox.** The CII (DE, FR) triggers now treat those countries' format IDs, endpoint schemes and VAT prefixes as decisive, but no CII configuration exists for them — so such an invoice matches nothing, where v3.0.0 routed it to DE or FR by its postal country (e.g. a German-address buyer with a `0184` endpoint). After upgrading, check the Inbox for unmapped CII invoices; route them by hand or add a CII configuration for that country (8.4).

**An orphaned routing rule is worse than a missing one.** Deleting a country queue but leaving `Move to XX queue` gives you a rule that fires on confirmation and tries to move the annotation into a queue that no longer exists.

**Deletion is asynchronous.** Queue deletes return 202 and can take up to 24 hours. Until one completes, dependent engine and schema deletes return 409 / `engine_attached_to_queues_waiting_for_deletion`. Plan the cleanup as a single pass, not a retry loop.

**The status sync outlives individual countries.** `Coupa E-Invoicing Status Sync (CIB)` is bound to every e-invoicing country queue at once (four on v2.0.x, six on v2.1.0, seven from v2.2.0; **[3.0.0]** still seven — not the US queue; **[3.1.0]** eleven). Remove the queue from its `queues` array; delete the hook only when the last country goes.

### 2.6 Verification

```
rossum_list_queues    # only the intended queues remain
rossum_list_rules     # no rule lists a deleted queue; no Move-to rule without a target
rossum_list_hooks     # no hook still bound to a deleted queue
```

Also read each `Move to XX queue` rule's `actions[].payload.queue` and check the **host**, not only the queue id. In an org deployed by the CIB deploy tool the routing rules kept the source host `https://cib.rossum.app/...` next to the correct target ids: prd2 v2.20.2, which the tool runs, rewrites the ids but not the host. Rewrite the host by hand after the deploy. The effect on routing was not tested.

An empty `queues` array is **not** by itself a fault: `Coupa Master Data Import - Contracts`, `- Purchase Orders`, `- Purchase Order Lines` and **[3.0.0]** `- Invoices` ship unbound because they write only to Data Storage.

Finish by confirming the `Coupa E-Invoicing` hook holds exactly one configuration per surviving country, and upload one document to each remaining queue before handover.

---

## 3. Schema Structure

All field IDs below are the `schema_id` values used in formulas, MDH mappings and export templates. The structure is shared by every CIB schema — **[1.x]** the two baseline schemas, **[2.0]** those two plus the four country schemas (six on v2.1.0, seven from v2.2.0; **[3.0.0]** + the US schema, a copy of the header-level one; **[3.1.0]** + RS, NO, DK, AE — twelve) and the Inbox subset.

**Field types**. Every field that MDH writes is `type: enum` with `ui_configuration.type: data` and empty options; MDH fills the options at run time. The formula flags with fixed values — `epd_detected`, `po_backed`, `po_closed`, `backing_document`, `sf_submit_for_approval`, `line_items_present`, `fully_tax_coded`, and up to v2.3.0 `epd_tag`, the `*_tag` fields, `item_po_closed` and `rossum_tag` — are enums with fixed options too. A field created as `string` from these tables breaks MDH. The Type column below has been corrected accordingly.

**[3.1.0] schema differences at a glance:**

- **Three nodes added** to the line-level template, the Inbox and every e-invoicing country schema (not to the header-level template or the US schema): `delivery_number` (3.1) and the hidden `invoice_from_address_json` / `ship_from_address_json` (3.5), all captured with `score_threshold: 0` and engine fields on the line-level engine. The line-level template goes from 260 to 263 nodes, the Inbox from 96 to 99; the header-level template and the US schema stay at 228. Nothing removed, no `schema_id` renamed.
- **Formulas changed** on every AP schema, header-level included: `item_line_type` / `line_type` (amount lines for documents that are not PO-backed), `item_price_export`, `item_quantity_export`, `item_credit_type` (amount lines recognised by the line type, invoice lines with their sign on the quantity), `item_quantity_calculated`, `item_amount_base_calculated`, `item_total_base_calculated` (a captured 0 counts, negative lines keep their sign) — see 3.13 and 12. The descriptions of the hidden `epd_info`, `service_period_dates_parsed` and `service_period_item_dates_parsed` now say how to switch them to Reasoning.

**[3.0.0] schema differences at a glance** (line-level template; every AP schema got the same change):

- **34 fields removed, 33 added** — the line-level template goes from 261 to 260 nodes, the header-level one from 231 to 228 (33 removed, 30 added: it never had `item_description_calculated` or `item_order_requestor_match`, and gets neither `line_taxes_rounded_total` nor the tax-code rates; it also loses `tax_rate_calculated`). The Inbox schema is unchanged.
- **Removed — written or computed, never read:** the PO-line matches `item_po_line_total_match`, `item_po_line_price_match`, `item_po_line_quantity_match`, `item_po_line_description_match`, `item_po_line_supplier_display_name_match`, `item_order_header_ship_to_addr_match`, and on the header `po_line_total_match`, `po_line_price_match`, `po_line_quantity_match`, `po_line_supplier_display_name_match` (`po_line_description_match` stays); `item_po_line_split_billing_match`, `item_order_requestor_match`, `line_level_taxation`; `sender_country_code_match`, `sender_display_name_match`, `sender_number_match`; the formulas `item_order_item_number_export`, `order_item_number_export`, `item_description_calculated`, `item_po_closed`, `epd_amount`; and every tag field — `enforced_draft_tag`, `inv_total_issue_tag`, `charges_tag`, `epd_tag`, `inactive_po_line_tag`, `item_inactive_po_line_tag`, `recipient_mismatch_tag`, `supplier_mismatch_tag`, `item_recipient_mismatch_tag`, `item_supplier_mismatch_tag` (the line tags fed only the header ones; up to v2.3.0 `sf_submit_for_approval` named three of them in commented-out code only). Rows for them below say so.
- **Removed — absorbed into their only reader:** `item_net_total_coupa` (into `coupa_total_calculated`, 6.2) and `quantity_header_calculated` (into `quantity_export`).
- **Removed — no longer sent to Coupa:** `rossum_tag`, up to v2.3.0 the `rossum_submit` / `rossum_draft` tag in `taggings` (7.3, 11). A Coupa view or approval rule that filters on those tags breaks; use the invoice status or `doc_intel_automated`.
- **Added:** the credit-note link — 23 nodes in `credit_note_section` and 7 line-item columns (3.7, 13) — plus `tax_code_rate_match` / `item_tax_code_rate_match` (3.8) and `line_taxes_rounded_total` (6.2).
- **Labels follow Coupa's invoice screens; no `schema_id` changed.** For example `recipient_match` *Customer Match* → *Chart of Accounts*, `sender_match` *Supplier Match* → *Supplier*, `amount_total` *Total Amount* → *Gross Total*, `amount_total_base` *Total Without Tax* → *Net Total*, `amount_total_tax` *Tax Amount* → *Total Tax*, `order_item_match` / `item_order_item_match` *PO Line Match* → *PO Line*, `contract_match` *Contract Match* → *Contract*, `sender_name_export` / `recipient_name_export` *Supplier (export)* / *Customer (export)* → *Supplier (final)* / *Chart of Accounts (final)*. Values derived for the export are "(final)", user overrides "(manual)". Section labels too: `customer_section` is *Chart of Accounts & Bill-To*, `amounts_section` *Totals & Taxes*, `validation_tags` *Validation*. Search by `schema_id`, never by label.
- **Hidden now:** `sender_name_export`, `recipient_name_export` and `payment_terms_code_export` (shown by rules only when they differ from the match, see 6.5), `coupa_total_calculated` (shown by `Coupa Total Mismatch` when it fires), the exported prices and quantities (`item_price_export`, `item_quantity_export`; on the line-level schemas also `price_export`, `quantity_export` and `amount_total_base_calculated`, already hidden on the header-level one), `po_line_status_match` / `po_line_currency_match` and their line twins (the *PO Line* label shows them), and the contract's supplier, customer and status (the *Contract* label shows them).

**[2.0] schema differences at a glance:**

- `coupa_technical_fields` was split into four sections — `export_pipeline`, `submission_control`, `validation_tags` and `header_queue_compat` (see 3.14).
- 12 export-plumbing fields were removed (the 13th item in the diff is the `coupa_technical_fields` section itself) and two added; see 3.14.
- 21 fields that previously existed only on country queues were added to the baseline line-level schema, so the shared line-level export mapping resolves everywhere. Twenty are captured with `score_threshold: 0.0` and no pretrained seed; `type_of_receipt` is a `data` field written from e-invoice XML. They are listed in 3.15.
- **[2.1.0]** `item_po_line_number` (captured, `score_threshold: 0.0`) was added to the line-item tuple of every schema, both baseline schemas included — see 3.13.
- The country schemas and the Inbox subset are described in [8.7 Country schemas](#87-country-schemas) and [8.5](#85-the-e-invoicing-inbox-queue).
- `contract_number_normalized` no longer strips non-alphanumeric characters: the MDH contract lookup matches Coupa's `number` exactly, so stripping broke any contract number containing a separator.

### 3.1 General Information Section (`general_info_section`)

| Field ID | Type | Source | Purpose |
|----------|------|--------|---------|
| `document_type` | enum | Captured | `tax_invoice` or `credit_note` |
| `document_id` | string | Captured | Invoice number (AI-extracted) |
| `document_id_manual` | string | Formula | Cleaned invoice number: strips newlines, truncates to 40 chars |
| `date_issue` | date | Captured | Invoice date |
| `date_issue_manual` | date | Formula | Copy of `date_issue` (allows manual override) |
| `header_description` | string | Captured | Document description |
| `description_export` | string | Formula | Uses PO line description if matched, else `header_description`. **[2.3.0]** Cut to Coupa's 1550-character limit, ending in ` [truncated]`; earlier releases sent it whole and a longer one failed the export |
| `code` | string | Captured | Supplier part number |
| `notes_manual` | string | Manual | Notes field |
| `delivery_number` **[3.1.0]** | string | Captured | *Delivery Number*, after the delivery date; from the despatch advice reference (BT-16: UBL `DespatchDocumentReference/ID`, and CII) of e-invoices, `score_threshold: 0`, engine field on the line-level engine. Exported as `delivery-number` when set. Not on the header-level schemas |

### 3.2 Payment Terms Section (`payment_terms_section`)

| Field ID | Type | Source | Purpose |
|----------|------|--------|---------|
| `date_due` | date | Captured | Due date |
| `terms` | string | Captured | Payment terms text |
| `terms_calculated` | number | Formula | Days from issue to due, or parsed from `terms`, or supplier default; hidden, `can_export: false` |
| `payment_terms_match` | enum | MDH | Matched Coupa payment term ID |
| `payment_terms_days_match` | enum | MDH | Days for net payment from matched term |
| `payment_terms_code_match` | enum | MDH | Payment term code from matched term |
| `payment_terms_export` | string | Formula | EPD term if active, else standard payment term |
| `payment_terms_code_export` | string | Formula | EPD code if active, else standard code |

**Payment Terms Formula Logic** (`terms_calculated.py`):
```python
# Priority: 1) days between issue and due date, 2) digits from terms string, 3) supplier default
if is_set(field.date_issue) and is_set(field.date_due):
    terms_calculated = (field.date_due - field.date_issue).days
elif is_set(field.terms) and re.sub(r'\D', '', field.terms) != '':
    terms_calculated = re.sub(r'\D', '', field.terms)
elif is_set(field.sender_payment_days_match):
    terms_calculated = int(field.sender_payment_days_match)
```

### 3.3 Early Payment Discount (EPD) Section (`early_payment_dicount_section` — misspelled in the release)

EPD is **disabled by default** (requires Reasoning Fields / AI credits to enable). `epd_info` and `service_period_dates_parsed` ship as hidden manual string placeholders with no reasoning-field configuration; enabling them means converting them to reasoning fields.

| Field ID | Type | Source | Purpose |
|----------|------|--------|---------|
| `epd_info` | string | Manual placeholder (convert to Reasoning) | JSON with `is_epd_offered`, `epd_rate`, `epd_days` |
| `epd_detected` | enum | Formula | `"true"` if EPD found in `epd_info` JSON |
| `epd_rate` | number | Formula | Discount percentage from `epd_info` |
| `epd_days` | number | Formula | Discount days from `epd_info` |
| `epd_amount` | number | Formula | Up to v2.3.0: `round((amount_total / 100) * epd_rate)` — a whole number; falls back to `epd_payment_terms_rate_match`. Nothing read it; **[3.0.0]** removed |
| `epd_expires` | number | Formula | Days until discount expiry: `(date_issue + epd_days) - today` |
| `epd_payment_terms_match` | enum | MDH | Matched Coupa payment term with matching discount rate + days |
| `epd_payment_terms_code_match` | enum | MDH | EPD payment term code |
| `epd_payment_terms_rate_match` | enum | MDH | EPD discount rate from matched term |
| `epd_payment_terms_days_match` | enum | MDH | EPD discount days from matched term |
| `epd_tag` | enum | Formula | Up to v2.3.0: `"discount_terms"` if EPD expires > 0 and match found. **[3.0.0]** removed |

**EPD Export Logic**: If `epd_expires > 0` and a matching Coupa payment term exists, the EPD term is exported instead of the standard payment term. Up to v2.3.0 `epd_tag` was set too, but it was internal — the export template never sent it to Coupa. **[3.0.0]** `payment_terms_code_export` (*Payment Terms (final)*) is hidden, and the rule `Show Payment Terms (final) (CIB)` shows it with an info message — "The invoice will use the early payment discount terms …" — whenever it differs from `payment_terms_code_match`.

### 3.4 Customer (Chart of Accounts) Section (`customer_section`)

| Field ID | Type | Source | Purpose |
|----------|------|--------|---------|
| `recipient_name` | string | Captured | Customer/entity name |
| `recipient_address` | string | Captured | Customer address. **[3.1.0]** from e-invoices "street, postal code city[, state], country code" (CFDI: the buyer's postal code) |
| `recipient_tax_id` | string | Captured | Customer VAT/tax number |
| `recipient_tax_id_normalized` | string | Formula | `re.sub(r'\W+', '', recipient_tax_id)` |
| `recipient_search` | string | Manual | Manual search field for customer lookup |
| `recipient_match` | enum | MDH | Matched account type (entity) ID |
| `recipient_name_match` | enum | MDH | Name of matched account type |
| `recipient_primary_address_match` | enum | MDH | Primary address ID of matched entity |
| `recipient_entity_country_code_match` | enum | MDH | Country code of matched entity |
| `recipient_tax_registration_match` | enum | MDH | Matched tax registration number. **[3.0.0]** exported as `buyer-tax-registration` (see 5.2 config 2) |
| `recipient_country_code_match` | enum | MDH | Country code from tax registration |
| `recipient_ship_to_match` | enum | MDH | Matched ship-to address |
| `recipient_export` | string | Formula | Contract customer (when `backing_document == "contract"`) > PO line recipient (item level) > PO line recipient (header) > document customer — the same order as `sender_export`. **[2.3.0]** exported as an integer id (`int(float(v))`), so a match stored as `2.0` no longer exports as `"2.0"` |
| `recipient_name_export` | string | Formula | Same priority chain for name |

**Customer Matching MDH Query Cascade** (9 queries in `account_types_test`):
1. Manual search (user types in `recipient_search`)
2. Memorized value (lookup in `_customer_memorization_test` by name+address)
3. Exact match on VAT number (`primary-address.vat-number` regex with optional country prefix)
4. Exact match on entity name (case-insensitive)
5. Fuzzy match on entity name (Atlas Search, maxEdits:1, score normalized, threshold bands 0.95→0.6)
6. Exact match on primary address name
7. Fuzzy match on primary address name (score normalized, threshold > 0.8)
8. Fuzzy match on name + address fields (compound: must `primary-address.name` boost:2, should address fields boost:0.5)
9. Return all entities (fallback when nothing matches). **[3.0.0]** the first 100 active entities by name; the user can search for the others

**Header-level taxation**: no difference. Both header schemas carry `recipient_search`, and `MDH - Main (CIB)` is one hook bound to header and line queues with no `queue_ids` scoping, so the header queue runs the same 9-query cascade, including the manual search and the `_customer_memorization` query. The memorization hooks are bound to both queues as well.

### 3.5 Supplier Section (`vendor_section`)

| Field ID | Type | Source | Purpose |
|----------|------|--------|---------|
| `sender_name` | string | Captured | Supplier name |
| `sender_address` | string | Captured | Supplier address. **[3.1.0]** from e-invoices "street, postal code city[, state], country code", which supplier matching searches too; CFDI: the place of issue's postal code and `MX` |
| `sender_tax_id` | string | Captured | Supplier VAT/tax number |
| `sender_tax_id_normalized` | string | Formula | `re.sub(r'\W+', '', sender_tax_id)` |
| `sender_search` | string | Manual | Manual search for supplier lookup |
| `sender_match` | enum | MDH | Matched supplier ID |
| `sender_name_match` | enum | MDH | Supplier name |
| `sender_display_name_match` | enum | MDH | Supplier display name. **[3.0.0]** removed — the `sender_match` label shows `name - display-name` |
| `sender_number_match` | enum | MDH | Supplier number. **[3.0.0]** removed |
| `sender_country_code_match` | enum | MDH | Country code from supplier primary address. **[3.0.0]** removed |
| `sender_payment_days_match` | enum | MDH | Default payment days from supplier |
| `sender_export` | string | Formula | Contract supplier (when `backing_document == "contract"`) > PO line supplier (item level) > PO line supplier (header) > document supplier. **[3.0.0]** an integer id, empty while nothing is matched |
| `sender_name_export` | string | Formula | Same priority chain for name |
| `invoice_from_address_json` **[3.1.0]** | string | Captured, hidden | *Invoice From Address (XML)* — the supplier's address from the e-invoice as Coupa address JSON, `{"street1": …, "city": …, "postal-code": …, "country": {"code": …}}` (AE adds the state). Exported as `invoice-from-address` |
| `ship_from_address_json` **[3.1.0]** | string | Captured, hidden | *Ship From Address (XML)* — the same address, exported as `ship-from-address` |

**[3.1.0] Invoice From / Ship From.** `Coupa E-Invoicing` fills both from the supplier's postal address with the parts Coupa's own mappings read (street, city, postal code, the state for AE, country; RO, RS and AE use Coupa's placeholders for a missing street or postal code). Coupa then uses the supplier address with exactly these parts or adds one. The mapping writes a value only when the address has a street, city, postal code and an ISO 3166-1 country code — Coupa requires them and cannot store an address with another country code. Invoice From is mapped for every format except CFDI (KSeF: Polish suppliers only), Ship From for the UBL formats and CII France, as Coupa does. Both are on the line-level template, the Inbox and the e-invoicing country schemas only; PDFs send neither (the fields stay empty).

**Supplier Export Priority Logic** (`sender_export.py`):
```python
# Priority: contract supplier > PO line supplier (item level) > PO line supplier (header) > document supplier
if field.backing_document == "contract" and not is_empty(field.contract_supplier_match):
    field.contract_supplier_match
elif any(field.item_po_line_supplier_match.all_values):
    int(get_nonempty(field.item_po_line_supplier_match.all_values))
elif field.po_line_supplier_match:
    int(field.po_line_supplier_match)
else:
    int(field.sender_match)
```

This is the v2.3.0 form. **Before v2.3.0** the contract branch was a nested `if field.backing_document == "contract": if not is_empty(…)`, so a contract-backed document whose contract carried no supplier exported an **empty** supplier instead of falling through to the PO line or the document. `sender_name_export`, `recipient_export` and `recipient_name_export` had the same nesting and got the same fix.

**[3.0.0]** each branch goes through `coupa_id(v)` — `v if is_empty(v) else int(float(v))`, as `recipient_export` does — and the PO-line branch tests `not is_empty(field.po_line_supplier_match)`. The v2.3.0 form raised `int() argument must be … not 'NoneType'` while no supplier was matched.

**Supplier Matching MDH Query Cascade** (7 queries in `suppliers_test`):
1. Manual search (user types in `sender_search`)
2. Memorized value (lookup in `_supplier_memorization_test` by name+address)
3. Exact match on supplier `tax-id` (regex with optional country prefix)
4. Exact match on `primary-address.vat-number` (same regex pattern)
5. Exact match on name (`$toLower` of `name` against `{sender_name}`)
6. Fuzzy match on `name` (Atlas Search, maxEdits:1, score normalized, threshold bands 0.95→0.6)

7. Fuzzy match on name + address fields (compound query)

No query matches on `display-name`; up to v2.3.0 it was projected into `sender_display_name_match` and the `sender_match` label, **[3.0.0]** only into the label.

**Header-level taxation**: no difference. Both header schemas carry `sender_search`, and the header queue runs the same 7-query cascade, including the manual search and the `_supplier_memorization` query.

### 3.6 Bank Details Section (`payment_info_section`)

| Field ID | Type | Purpose |
|----------|------|---------|
| `iban` | string | IBAN |
| `bic` | string | BIC/SWIFT |
| `account_num` | string | Account number |
| `bank_num` | string | Bank code |

**Note**: CIB does NOT implement bank detail matching or Remit-To logic. This varies by customer and is always a custom implementation. The header-level schemas do capture a `sender_remit_to_address` field, which no baseline logic reads.

### 3.7 Credit Note Section (`credit_note_section`)

| Field ID | Type | Source | Purpose |
|----------|------|--------|---------|
| `original_document_id` | string | Captured | Original invoice number for credit note |
| `original_date_issue` | date | Captured | Original invoice date |
| `credit_notes_amounts` | string | Manual, hidden | `default_value: "negative"`, no options, not captured — users never see it. Sets the sign **Coupa receives** for a credit note, not the sign on the document (see 13) |
| `original_invoice_match` **[3.0.0]** | enum | MDH | *Original Invoice* — the Coupa invoice the credit note credits (its id), from `invoices_test` (5.2 config 11). Hidden; the rule `Credit Note Fields (CIB)` shows it on credit notes |
| `original_invoice_number_match`, `_date_match`, `_total_match`, `_supplier_match`, `_line_count_match`, `original_invoice_po_numbers` **[3.0.0]** | enum | MDH | The matched original's number, date, gross total, supplier id, line count and PO numbers (comma-separated); hidden, read by the rules in 6.5 |
| `original_line_match` + `original_line_description_match`, `_type_match`, `_price_match`, `_quantity_match`, `_uom_match`, `_po_line_match` **[3.0.0]** | enum | MDH | *Original Line* of a credit note **without** line items (config 13) and its values; `_po_line_match` is `PO number/PO line number`. Shown by `Original Line (No Line Items) (CIB)` |
| `credit_type` **[3.0.0]** | string | Formula | Credit without line items: `quantity` (credits the original line in full), `price` (part of a linked quantity line), `other` (no original line); empty on invoices and amount lines. Exported as `adjustment-type` |
| `amount_total_export` **[3.0.0]** | number | Formula | Gross total sent as `supplier-total`, `gross-total`, `total-with-taxes`: on a credit note `±abs(amount_total)` per `credit_notes_amounts`, else as captured; `0` when empty |
| `original_document_id_export`, `original_date_issue_export` **[3.0.0]** | string | Formula | The matched original's number and date, else the printed ones — sent as `original-invoice-number` / `original-invoice-date` (up to v2.3.0 the printed `original_document_id` / `original_date_issue`) |
| `original_date_issue_text`, `cn_po_number`, `cn_supplier_id`, `cn_original_id` **[3.0.0]** | string / number | Formula | Inputs for the match: the printed date as `YYYY-MM-DD`; the header PO, else the first line's, else `-`; the `sender_match` id, else `-1`; the original's id as a number, else `-1` — the placeholders make the match find nothing on invoices |
| `credit_note_lines_polarity` **[3.0.0]** | string | Formula | `positive`, `negative` or `mixed` — the printed sign of the lines (a line is negative when its total, unit price or quantity is); empty without lines |

**Credit Note Sign Logic**: The `credit_notes_amounts` field sets the sign convention of the exported credit note. Up to v2.3.0 the `set_sign` / `set_value_sign_line_items` helper functions in the amount formulas — three hand-copied variants — adjusted values based on:
- Document type (invoice vs credit note)
- Whether header total is positive
- Whether all line values are positive or negative
- The `credit_notes_amounts` setting

**[3.0.0]** one rule, the same `credit(v)` helper in `item_amount_base_calculated`, `item_total_base_calculated` and `item_tax_calculated`: when `credit_note_lines_polarity` is not `mixed`, every line is a credit and gets the setting's sign (`-abs(v)` for `negative`); on mixed lines, the lines whose sign equals the header's (`amount_total_base`, else `amount_total`) are credits and the others debits, with the opposite sign. A line's tax takes its line's sign (up to v2.3.0 the sign of the captured tax, often empty). Charges keep one sign, the setting's.

### 3.8 Taxes & Amounts Section (`amounts_section`)

#### Line Level Taxation

| Field ID | Type | Source | Purpose |
|----------|------|--------|---------|
| `amount_total` | number | Captured | Total amount (gross) |
| `amount_total_base` | number | Captured | Subtotal (net) |
| `amount_total_base_calculated` | number | Formula | Net: `amount_total_base` or `amount_total - tax` |
| `amount_total_tax` | number | Captured | Tax amount |
| `amount_total_tax_calculated` | number | Formula | Tax: from captured, or `total - base`, or `base * rate/100`. **[3.0.0]** rounded half-up to 2 decimals, signed per `credit_notes_amounts` on credit notes |
| `tax_rate` | number | Captured | Tax rate % |
| `tax_rate_calculated` | number | Formula | Rate: from captured, or `tax/base * 100`. **[3.0.0]** no longer rounded to 1 decimal (`round(rate, 6)`: 8.875 % stays 8.875 %); empty instead of a division-by-zero error. Removed from the header-level schema, which never read it |
| `tax_code_match` | enum | MDH | Matched tax code (header level, for no-line-items case); the export sends it only on the fallback line of a document without line items. **[3.0.0]** with line items it no longer counts for `fully_tax_coded` (3.14) |
| `tax_code_rate_match` **[3.0.0]** | enum | MDH | Hidden; the matched code's percentage, exported as the tax line's `rate` (line level: `item_tax_code_rate_match`) |
| `line_taxes_rounded_total` **[3.0.0]** | number | Formula | Hidden; `round(sum(item_tax_calculated) + charges_total_tax_calculated, 2)` — the line and charge taxes as Coupa adds them, compared with the header tax (6.2) |
| `currency` | enum | Captured | Currency code — 58 lower-case options, required; exported directly. There is no `currency_upper` field |
| `coupa_total_calculated` | number | Formula | Coupa's backward calculation check. **[3.0.0]** hidden; `Coupa Total Mismatch` shows it when it fires |

**[3.0.0] Rounding as Coupa does.** Every amount CIB sends to Coupa as money is rounded half-up to 2 decimals (an `r2()` helper, `int(abs(v) * 100 + 0.5 + 1e-7) / 100` with the sign restored): the line tax `item_tax_calculated`, `amount_total_tax_calculated`, `charges_net_amount_total_calculated`, `charges_total_tax_calculated` and, on the header-level schemas, the shipping, handling and misc charges. Prices and quantities keep 6 decimals. It assumes 2 decimals for every currency.

**Coupa Total Calculation** (line level) — up to v2.3.0:
```python
# Mimics how Coupa calculates total from the exported data
if field.line_items_present == 'false':
    total_amount = default_to(field.quantity_export,1) * field.price_export
    taxes = default_to(field.amount_total_tax_calculated,0)
else:
    total_amount = sum(default_to(field.item_net_total_coupa.all_values,0))
    taxes = sum(default_to(field.item_tax_calculated.all_values,0))
taxes += field.charges_total_tax_calculated
charges = field.charges_net_amount_total_calculated
total = total_amount + charges + taxes
```

**[3.0.0]** each line's net is computed in place from the exported price and quantity and rounded the way Coupa rounds it, so `item_net_total_coupa` is gone. Empty inputs no longer fail: an empty price counts as 0 (the line adds nothing), an empty quantity as 1. The product carries the line's sign, which sits on the quantity for a `quantity` or `other` credit (the price is unsigned) and on the price for a `price` credit (3.13):
```python
def net_total(price, quantity):   # quantity x price, as Coupa computes a line's amount
    return 0 if is_empty(price) else r2(default_to(quantity, 1) * price)

if field.line_items_present == 'false':
    total_amount = r2(default_to(field.quantity_export, 1) * default_to(field.price_export, 0))
    taxes = r2(default_to(field.amount_total_tax_calculated, 0))
else:
    total_amount = sum(net_total(p, q) for p, q in zip(field.item_price_export.all_values,
                                                        field.item_quantity_export.all_values))
    taxes = sum(default_to(field.item_tax_calculated.all_values, 0))
taxes += r2(default_to(field.charges_total_tax_calculated, 0))
charges = r2(default_to(field.charges_net_amount_total_calculated, 0))
round(total_amount + charges + taxes, 2)
```

Up to v2.3.0 the unrounded sum warned of mismatches Coupa did not have and missed ones it had; on a credit note it gave every line the setting's sign, while 3.0.0 lets a debit line count against the credits, as Coupa does.

#### Header Level Taxation — Key Differences

| Difference | Line Level | Header Level |
|-----------|-----------|--------------|
| Tax amount | Single value | List (`all_values` summed) |
| Tax rate calculation | From captured or derived from base/tax | Up to v2.3.0 derived from `tax_calculated / (total - tax_calculated) * 100`, read by nothing; **[3.0.0]** the field is removed |
| Charges | Charges table with individual tax per charge | Three named fields: `shipping_charge`, `handling_charge`, `misc_charge` |
| Subtotal calculation | `amount_total_base` or `amount_total - tax` | captured `amount_total_base` when present, else `amount_total - charges_calculated - abs(tax)`, then the credit-note sign |
| Tax codes | Per-line + header | None |

### 3.9 Charges

#### Line Level Taxation — Charges Table (multivalue `line_item_charges`, tuple `charge_annotated`)

| Field ID | Type | Source |
|----------|------|--------|
| `charge_type` | enum | Hidden — `InvoiceShippingCharge` / `InvoiceHandlingCharge` / `InvoiceMiscCharge`, filled by the 2.0 e-invoice import. There is no `charge_description` |
| `charge_amount` | number | Captured |
| `charge_tax` | number | Captured |
| `charge_tax_calculated` | number | Formula |
| `charge_tax_rate` | number | Captured |
| `charge_tax_rate_calculated` | number | Formula |

Aggregated fields:
- `charges_net_amount_total_calculated` = `sum(charge_amount.all_values)` (**[3.0.0]** rounded to 2 decimals; on a credit note signed per `credit_notes_amounts`)
- `charges_total_tax_calculated` = `sum(charge_tax_calculated.all_values)` (**[3.0.0]** rounded to 2 decimals)
- `charges_tax_rate_average_calculated` = up to v2.3.0 the plain average of all charge tax rates; **[3.0.0]** amount-weighted, `round(abs(Σ charge_tax_calculated / Σ charge_amount * 100), 6)`, the plain average only when there are no charge amounts

All charges are exported as **Shipping** type in Coupa (with associated tax line).

**[3.0.0]** The charge amount is net everywhere: `charge_tax_rate_calculated` without a captured rate is `charge_tax / charge_amount * 100` (up to v2.3.0 `tax / (amount − tax)`), and a rate is never signed, also on credit notes. `charge_tax_calculated` follows the `positive` credit-note setting too (up to v2.3.0 it was always negative on credit notes). Known limit: a negative charge (a discount) on a credit note is exported with the credit sign; `Coupa Total Mismatch` and `Total Without Tax Not Equal to Sum of Item Totals` flag it.

#### Header Level Taxation — Named Charge Fields

- `shipping_charge` → `shipping_charge_calculated` = `sum(shipping_charge.all_values)`
- `handling_charge` → `handling_charge_calculated` = `sum(handling_charge.all_values)`
- `misc_charge` → `misc_charge_calculated` = `sum(misc_charge.all_values)`
- `charges_calculated` = shipping + handling + misc

The header-level schemas also carry the multivalues `amount_total_tax_ns`, `shipping_charge_ns`, `handling_charge_ns` and `misc_charge_ns`, and have no `tax_rate` field.

### 3.10 Purchase Order Section (`po_section`)

The table groups the PO fields by meaning, not by section. Of the `po_line_*_match` fields only `po_line_currency_match`, `po_line_status_match` and `po_line_uom_match` sit in `po_section`. The others, `po_backed` and `po_closed` sit in `coupa_technical_fields` **[1.x]** or in `header_queue_compat` / `submission_control` **[2.0]** (see 3.14).

| Field ID | Type | Source | Purpose |
|----------|------|--------|---------|
| `order_id` | string | Captured | PO number from document |
| `order_id_calculated` | string | Formula | `order_id` or `order_blanket_match` |
| `order_header_match` | enum | MDH | Matched PO header (by `po-number`) |
| `order_header_status_match` | enum | MDH | PO status |
| `order_header_ship_to_addr_match` | enum | MDH | Ship-to address ID from PO |
| `order_blanket_match` | enum | MDH | Blanket PO selection (for POs not on document) |
| `order_item_match` | enum | MDH | Matched PO line (header-level, for no-line-items case) |
| `po_line_number_match` | enum | MDH | PO line number |
| `po_line_type_match` | enum | MDH | `OrderQuantityLine` or `OrderAmountLine` |
| `po_line_status_match` | enum | MDH | PO line status. **[3.0.0]** hidden — the `order_item_match` label shows it |
| `po_line_uom_match` | enum | MDH | UOM code from PO line |
| `po_line_total_match` | enum | MDH | PO line total. **[3.0.0]** removed — shown in the label |
| `po_line_price_match` | enum | MDH | PO line price. **[3.0.0]** removed — shown in the label |
| `po_line_description_match` | enum | MDH | PO line description |
| `po_line_quantity_match` | enum | MDH | PO line quantity. **[3.0.0]** removed — shown in the label |
| `po_line_recipient_match` | enum | MDH | Customer from PO line account |
| `po_line_supplier_match` | enum | MDH | Supplier from PO line |
| `po_line_currency_match` | enum | MDH | Currency from PO line. **[3.0.0]** hidden — shown in the label |
| `po_backed` | enum | Formula | `"true"` if `order_header_match` or any `item_order_header_match` |
| `po_closed` | enum | Formula | `"true"` if PO status in `soft_closed, closed, cancelled` |
| `backing_document` | enum | Formula | `"contract"` if no PO and contract approved (**[2.3.0]** or published), else `"po"` |

**Blanket PO Matching** (config "10. Order Blanket Header"):
- Looks up PO lines where: account-type matches `recipient_match` AND supplier matches `sender_match`
- Joins to `purchase_orders_test` to get PO header
- Filters to POs with status `"issued"`
- Groups by order-header to show unique POs for selection
- **[3.0.0]** filters the supplier's lines first, then the entity, and looks up only their issued POs, sorted by PO number. Up to v2.3.0 it converted the supplier and entity of every PO line on each document event before filtering; the result is the same

**[3.0.0] PO Line label.** `order_item_match` and `item_order_item_match` (configs 6 and 7) are labelled `{line-num}, {description} · {quantity} {uom} × {price} = {total} {currency} · {status}`, e.g. `1, Engine Gaskets W1 · 1530.0 PCS × 8.70 = 13311.00 USD · created`, which replaces the removed total / price / quantity matches and the hidden status and currency.

### 3.11 Contract Section (`contract_section`)

| Field ID | Type | Source | Purpose |
|----------|------|--------|---------|
| `contract_number` | string | Captured | Contract number from document |
| `contract_number_normalized` | string | Formula | **[1.x]** `re.sub(r'[^a-zA-Z0-9]', '', contract_number)`; **[2.0]** `default_to(field.contract_number, '')` |
| `contract_match` | enum | MDH | Matched contract. Up to v2.2.x the contract `number`; **[2.3.0]** the Coupa contract `id`, labelled `number - name (status)`; **[3.0.0]** labelled `number - name (status) · supplier · chart of accounts` |
| `contract_status_match` | enum | MDH | Contract status. **[3.0.0]** hidden |
| `contract_supplier_match` | enum | MDH | Supplier ID from contract |
| `contract_supplier_name` | enum | MDH | Supplier name from contract. **[3.0.0]** hidden |
| `contract_customer_match` | enum | MDH | Customer (account-type) ID from contract default-account |
| `contract_customer_name` | enum | MDH | Customer name from contract. **[3.0.0]** hidden |

**Backing Document Logic** (`backing_document.py`):
```python
# Contract-backed only when: no PO matched AND the contract is open
# [2.3.0] status "approved" or "published"; up to v2.2.x only "approved"
'contract' if (is_empty(field.order_header_match) and is_empty(field.order_blanket_match)
               and default_to(field.contract_status_match, '') in ('approved', 'published')) else 'po'
```

**[3.0.0]** The formula is unchanged, but `MDH - Main` config 9 now matches first only the contracts Coupa accepts on an invoice line — `published`, used for buying, not an amendment or master contract, within its start and end dates — and falls back to the number alone, any status (5.2). `backing_document` tests only `contract_status_match`, so a contract found only by that fallback with status `approved` or `published` (e.g. an expired published one) still makes the document contract-backed, although the query's comment says it should not. Read from the tree; not tested against Coupa.

### 3.12 Service Period Section

| Field ID | Type | Source | Purpose |
|----------|------|--------|---------|
| `service_period` | string | Captured | Raw service period text |
| `service_period_dates_parsed` | string | Manual placeholder (convert to Reasoning) | JSON `{"start_date":"YYYY-MM-DD","end_date":"YYYY-MM-DD"}` |
| `sp_date_start` / `sp_date_end` | date | Captured | Start/end dates |
| `service_period_start_export` / `service_period_end_export` | date | Formula | Captured `sp_date_*` first, then the parsed JSON. The ISO strings are in `service_period_start_text` / `service_period_end_text` |

Also available at **line item level** with `service_period_item`, `sp_item_start_date_export`, `sp_item_end_date_export`.

PO line service period dates are matched from `period.start-date` and `period.end-date` fields and normalized for comparison.

**[3.1.0] Service period from e-invoices and in Coupa's period fields.** `Coupa E-Invoicing` maps the header `sp_date_start` / `sp_date_end` from the e-invoice's invoice period — UBL `InvoicePeriod/StartDate` / `EndDate`, CII `BillingSpecifiedPeriod`, KSeF `OkresFa` (every configuration except FatturaPA and CFDI). The line service period (`service_period_item_start` / `_end`) is mapped by every configuration except KSeF and CFDI. Both Export Mapping hooks now also send `period-start-date` / `period-end-date`, each only when set: on the invoice header and on the fallback line of a document without line items from `service_period_*_export`, on each line from `sp_item_*_date_export` — next to the `start-date` / `end-date` they already sent. Per the release notes Coupa's invoice API ignores the line `start-date` / `end-date` unless the instance has custom fields of those names.

### 3.13 Line Items Tuple (`line_items`)

Each line item has these fields (showing key ones):

| Field ID | Type | Source | Purpose |
|----------|------|--------|---------|
| `item_description` | string | Captured | Line item description |
| `item_description_export` | string | Formula | `item_description` as-is. **[2.3.0]** Cut to 1550 characters, ending in ` [truncated]`. **[3.0.0]** a credit-note line linked to an original line takes the original's description |
| `item_description_calculated` | string | Formula | Up to v2.3.0: if `po_closed == "true"`, `item_order_id_calculated` (the PO number). Otherwise `item_po_line_description_match`, but only when the header `po_line_description_match` is set (probably a bug), else `item_description` (LINE LEVEL ONLY). Nothing read it; **[3.0.0]** removed |
| `item_quantity` | number | Captured | Quantity |
| `item_quantity_calculated` | number | Formula | `abs(qty)` or derived from `total/price`, default 1. **[3.1.0]** a captured 0 stays 0 (`is_set`; up to v3.0.0 a 0 was read as missing and became 1) |
| `item_amount_base` | number | Captured | Unit price (net) |
| `item_amount_base_calculated` | number | Formula | Complex credit note sign handling + fallback calc (**[3.0.0]** the shared credit-note sign rule, 3.7; empty instead of an error when inputs are missing). **[3.1.0]** a captured unit price of 0 counts as 0 (up to v3.0.0 it was read as missing and the price came out empty) |
| `item_total_base` | number | Captured | Line total (net) |
| `item_total_base_calculated` | number | Formula | Credit note sign handling, or `price * qty` (**[3.0.0]** as above). **[3.1.0]** on an invoice without a captured line total, `price * qty` is negative when the captured price or quantity is (e.g. returned deposits, −296 × 0.25) |
| `item_rate` | number | Captured | Tax rate % (LINE LEVEL ONLY) |
| `item_rate_calculated` | number | Formula | Derived from captured, or `tax/total*100`, or header rate (LINE LEVEL ONLY). **[3.0.0]** `round(rate, 6)` — up to v2.3.0 rounded to 1 decimal |
| `item_tax` | number | Captured | Tax amount (LINE LEVEL ONLY) |
| `item_tax_calculated` | number | Formula | From captured or `total * rate/100` (LINE LEVEL ONLY). **[3.0.0]** rounded half-up to 2 decimals and given its line's credit-note sign; exported as the tax line's `amount` |
| `item_tax_code_match` | enum | MDH | Matched tax code for this line (LINE LEVEL ONLY) |
| `item_tax_code_rate_match` **[3.0.0]** | enum | MDH | Hidden; the matched code's percentage, exported as the line's tax `rate` (a line without a code sends `item_rate_calculated`) |
| `item_order_id` | string | Captured | Per-line PO number |
| `item_order_id_calculated` | string | Formula | `item_order_id` or `order_id_calculated` or `order_blanket_match` |
| `item_po_line_number` | string | Captured | **[2.1.0]** PO line number as stated on the document; mapped from every e-invoice format, `score_threshold: 0.0`, engine field on both engines. **Nothing reads it** — not MDH, not a formula, not the export; the exported `order-line-num` comes from `item_po_line_number_match` (up to v2.3.0 the schema also carried an `item_order_item_number_export` formula that the export never read). Use it as the input when a project wants PO line matching by line number |
| `item_code` | string | Captured | Supplier part number |
| `item_order_item_match` | enum | MDH | Matched PO line for this invoice line |
| `item_order_header_match` | enum | MDH | Matched PO header for this line's PO number |
| `item_po_line_number_match` | enum | MDH | PO line number |
| `item_po_line_type_match` | enum | MDH | `OrderQuantityLine` or `OrderAmountLine` |
| `item_po_line_uom_match` | enum | MDH | UOM from matched PO line |
| `item_po_line_total_match` | enum | MDH | PO line total. **[3.0.0]** removed — shown in the *PO Line* label |
| `item_po_line_price_match` | enum | MDH | PO line price. **[3.0.0]** removed — shown in the label |
| `item_po_line_description_match` | enum | MDH | PO line description. **[3.0.0]** removed — shown in the label |
| `item_po_line_quantity_match` | enum | MDH | PO line quantity. **[3.0.0]** removed — shown in the label |
| `item_po_line_status_match` | enum | MDH | PO line status. **[3.0.0]** hidden — shown in the label |
| `item_po_line_recipient_match` | enum | MDH | Customer from PO line |
| `item_po_line_supplier_match` | enum | MDH | Supplier from PO line |
| `item_po_line_currency_match` | enum | MDH | Currency from PO line. **[3.0.0]** hidden — shown in the label |
| `item_po_line_sp_start_date_match` | enum | MDH | PO line service period start |
| `item_po_line_sp_end_date_match` | enum | MDH | PO line service period end |
| `item_line_type` | string | Formula | `InvoiceAmountLine` if PO line is `OrderAmountLine`, else `InvoiceQuantityLine`. **[3.0.0]** a linked credit-note line takes the original line's type. **[3.1.0]** also `InvoiceAmountLine` on every line of a document that is not PO-backed (`po_backed == 'false'`, contract-backed included), see 12 |
| `item_quantity_export` | number | Formula | Rounded qty if `InvoiceQuantityLine`, else empty. **[3.0.0]** on a `quantity` or `other` credit the line's sign goes on the quantity. **[3.1.0]** on an invoice too: a negative quantity line gets a negative quantity; amount lines send no quantity (up to v3.0.0 the quantity lost its sign and the line went to Coupa positive) |
| `item_price_export` | number | Formula | Unit price for qty lines, total for amount lines. **[3.0.0]** a `quantity` credit sends the original line's price, an `other` line its own price, both unsigned; a `price` credit keeps the sign on the price. **[3.1.0]** amount lines are recognised by `item_line_type == 'InvoiceAmountLine'` (up to v3.0.0 by the PO line's `OrderAmountLine`). On an invoice a quantity line's unit price is sent unsigned, the sign being on the quantity; an amount line — every line of a document that is not PO-backed — sends the signed line total `item_total_base_calculated` with an empty quantity, so its sign stays on the price |
| `item_uom_export` | string | Formula | PO line UOM or default `"EA"`. **[3.0.0]** a linked credit-note line takes the original line's UOM first |
| `item_net_total_coupa` | number | Formula | Up to v2.3.0: Coupa backward calc, `qty * price` (or just price for amount lines). **[3.0.0]** removed — computed inside `coupa_total_calculated` |
| `item_order_item_number_export` | string | Formula | Up to v2.3.0: PO line number if status allows; the export never used it. **[3.0.0]** removed |
| `item_recipient_mismatch_tag` | enum | Formula | Up to v2.3.0: `"recipient_mismatch"` if PO customer != document customer. **[3.0.0]** removed; the rule `PO Line Chart of Accounts Mismatch (Line Items)` replaces it (6.5) |
| `item_supplier_mismatch_tag` | enum | Formula | Up to v2.3.0: `"supplier_mismatch"` if PO supplier != document supplier. **[3.0.0]** removed; `PO Line Supplier Mismatch (Line Items)` replaces it |
| `item_inactive_po_line_tag` | enum | Formula | Up to v2.3.0: `"po_line_inactive"` if PO line status not in active set. **[3.0.0]** removed |
| `item_po_closed` | enum | Formula | Up to v2.3.0: `"true"` if item's PO status in closed/cancelled. **[3.0.0]** removed |
| `item_original_line_match` **[3.0.0]** | enum | MDH | *Original Line* — the original invoice's line this credit-note line credits (config 12). Visible column, filled on credit notes only |
| `item_original_line_description_match`, `_type_match`, `_price_match`, `_uom_match`, `_po_line_match` **[3.0.0]** | enum | MDH | Hidden values of the original line; `_po_line_match` is `PO number/PO line number` |
| `item_credit_type` **[3.0.0]** | string | Formula | Hidden; `quantity` (fewer units at the original price), `price` (the original units at a lower price) or `other` (no original line, or a line charged back); empty on invoices and amount lines. Exported as the line's `adjustment-type`. **[3.1.0]** amount lines are recognised by `item_line_type` (up to v3.0.0 by the PO line type), so the lines of a non-PO credit note get none and Coupa treats them as price adjustments |

### 3.14 Coupa Technical Fields

**[1.x]** one `coupa_technical_fields` section. **[2.0]** the same fields split across four sections:

| Section | Holds |
|---|---|
| `export_pipeline` | `country_code`, `coupa_api_base_url`, `oauth_client_id`, `coupa_invoice_id`, `api{1,2,3,4}_status_code`, `attachments_status_code`, `original_file_name`, `rossum_annotation_link` |
| `submission_control` | `sf_submit_for_approval`, `enforce_draft`, `rossum_tag`, `po_backed`, `fully_tax_coded`, `line_items_present`, `po_closed`. **[3.0.0]** without `rossum_tag` (six; five on the header-level schemas, which have no `fully_tax_coded`) |
| `validation_tags` | `recipient_mismatch_tag`, `supplier_mismatch_tag`, `inactive_po_line_tag`, `inv_total_issue_tag`, `enforced_draft_tag`, `charges_tag`, `coupa_invoices_statuses`, `is_duplicate`, `duplicate_invoice_statuses`. **[3.0.0]** only the last three; the section label is *Validation* (was *Validation & Tags*) |
| `header_queue_compat` | `line_level_taxation`, `line_type`, eleven `po_line_*_match` fields (type, number, recipient, recipient_name, supplier, supplier_name, supplier_display_name, description, total, price, quantity — currency, status and uom are in `po_section`), `quantity_header_calculated`, `quantity_export`, `price_export`, `uom_export`. **[3.0.0]** eleven nodes: `line_type`, seven `po_line_*_match` fields (type, number, recipient, recipient_name, supplier, supplier_name, description), `quantity_export`, `price_export`, `uom_export` |

**Removed in 2.0** — the Request Processor supersedes them: `api1_status`, `api{1,2,3,4}_response_body`, `api{2,3,4}_url`, `api{2,4}_gate`, `oauth_url`, `create_draft_url`. Rows for them below are **[1.x] only**.

**Removed in 3.0.0** — nothing read them: `enforced_draft_tag`, `line_level_taxation`, `recipient_mismatch_tag`, `supplier_mismatch_tag`, `inactive_po_line_tag`, `inv_total_issue_tag`, `charges_tag`. Absorbed into its only reader: `quantity_header_calculated` (`quantity_export` is 1 itself). No longer sent: `rossum_tag`, which up to v2.3.0 went to Coupa as the `rossum_submit` / `rossum_draft` tag (7.3) — Coupa views or approval rules filtering on those tags must use the invoice status instead. Rows for them below are **up to v2.3.0**. A customisation that read a tag field must use the rule or the fields it was computed from.


| Field ID | Type | Source | Purpose |
|----------|------|--------|---------|
| `sf_submit_for_approval` | enum | Formula | `"Yes"` or `"No"` — dynamic submission decision |
| `enforce_draft` | enum | Manual | `"Yes"` or `"No"` — user can force draft |
| `rossum_tag` | enum | Formula | Up to v2.3.0: `"rossum_submit"` or `"rossum_draft"`, sent as a Coupa tag. **[3.0.0]** removed (see 11) |
| `enforced_draft_tag` | enum | Formula | Up to v2.3.0: `"enforced_draft"` if enforce_draft=Yes |
| `line_level_taxation` | string | Default | Up to v2.3.0: hidden, `default_value: "False"` on **every** schema, line level included. No hook or rule read or wrote it: it was dead and could not tell the queues apart. **[3.0.0]** removed |
| `line_items_present` | enum | Formula | `"true"` if line_items count > 0 |
| `fully_tax_coded` | enum | Formula | Up to v2.3.0: `"true"` if tax_code_match set OR all item tax codes set (LINE LEVEL ONLY). **[3.0.0]** with line items only the line codes count (`all(item_tax_code_match)`), without them `tax_code_match` |
| `quantity_header_calculated` | number | Formula | Up to v2.3.0: always `1` (fallback line quantity) |
| `recipient_mismatch_tag` | enum | Formula | Up to v2.3.0: aggregates `item_recipient_mismatch_tag` from all lines |
| `supplier_mismatch_tag` | enum | Formula | Up to v2.3.0: aggregates `item_supplier_mismatch_tag` from all lines |
| `inactive_po_line_tag` | enum | Formula | Up to v2.3.0: `"po_line_inactive"` if any PO line inactive |
| `inv_total_issue_tag` | enum | Formula | Up to v2.3.0: `"inv_total_issue"` if Coupa total != document total |
| `duplicate_invoice_statuses` | enum | MDH | Coupa invoice statuses for duplicate check |
| `coupa_invoices_statuses` | string | Formula | Unique comma-separated statuses from duplicate check |
| `is_duplicate` | string | Hook (`ui: data`) | Written by `Duplicate Handling (CIB)` |
| `charges_tag` | enum | Hook (`ui: data`) | Up to v2.3.0: tag for charges presence |
| `coupa_invoice_id` | string | Export | Coupa invoice ID from API response |
| `api1_status_code` | string | Export | Create Draft HTTP status |
| `api1_response_body` | string | Export | Create Draft response |
| `api2_status_code` | string | Export | Attach Image Scan HTTP status |
| `api2_response_body` | string | Export | Attach Image response |
| `api2_url` | string | Formula | `{base_url}api/invoices/{coupa_invoice_id}/image_scan` |
| `api2_gate` | string | Formula | Non-empty if `api1_status_code == "201"` |
| `api3_status_code` | string | Export | Attach Rossum URL HTTP status |
| `api3_response_body` | string | Export | Attach URL response |
| `api3_url` | string | Formula | `{base_url}api/invoices/{coupa_invoice_id}/attachments` |
| `api4_status_code` | string | Export | Submit HTTP status |
| `api4_response_body` | string | Export | Submit response |
| `api4_gate` | string | Formula | Non-empty if `api1_status_code == "201"` AND `sf_submit_for_approval == "Yes"` |
| `api4_url` | string | Formula | `{base_url}api/invoices/{coupa_invoice_id}/submit` |
| `coupa_api_base_url` | string | Formula | Coupa instance URL — a hard-coded constant (release default `https://<tenant>.coupacloud.com/`), override per environment |
| `oauth_url` | string | Formula | `{coupa_api_base_url}oauth2/token` |
| `oauth_client_id` | string | Formula | OAuth client ID |
| `create_draft_url` | string | Formula | `{coupa_api_base_url}api/invoices` |
| `original_file_name` | string | Function | Original document filename |
| `rossum_annotation_link` | string | Function | URL back to Rossum annotation |

### Submit Logic

Up to v2.3.0 — **Line Level** (`sf_submit_for_approval.py`):
```python
if (field.enforce_draft == 'No'
    and field.document_type != 'credit_note'
    and ((field.po_backed == "true" and field.fully_tax_coded == "true")
         or field.backing_document == "contract")):
    "Yes"
else:
    "No"
```

**Header Level** — same but WITHOUT `fully_tax_coded` check:
```python
if (field.enforce_draft == 'No'
    and field.document_type != 'credit_note'
    and (field.po_backed == "true" or field.backing_document == "contract")):
    "Yes"
else:
    "No"
```

**[3.0.0]** — credit notes are no longer excluded, and on the line level a contract-backed document needs tax codes too:
```python
credit_note_linked = True
if field.document_type == 'credit_note':
    lines_linked = (all(not is_empty(o) for o in field.item_original_line_match.all_values)
                    if field.line_items_present == 'true' else not is_empty(field.original_line_match))
    credit_note_linked = (not is_empty(field.original_invoice_match)
                          and (is_empty(field.original_invoice_po_numbers) or lines_linked))

if (field.enforce_draft == 'No'
    and credit_note_linked
    and (field.po_backed == "true" or field.backing_document == "contract")
    and field.fully_tax_coded == "true"):      # header level: this line is absent
    "Yes"
else:
    "No"
```

A credit note is submitted once its original invoice is matched and, when the original is PO-backed, every line (or the one line of a credit note without line items) has its original line — Coupa releases the goods receipt only for linked lines. The header-level form has the same credit-note gate and no `fully_tax_coded` (the header-level schemas have no such field).

### Line Items Optional Behavior

When `line_items_present == "false"`:
- Header-level fields `order_item_match` and `tax_code_match` become visible (native rules `ShowHide - Hide Order Item Match (CIB)` / `ShowHide - Hide Tax Code Match (CIB)`, action `show_hide_field`). **[3.0.0]** `order_item_match` only when the document is PO-backed
- Export uses header fields (`quantity_export`, `price_export`, `uom_export`, `line_type`) to create a single fallback line
- **[3.1.0]** `line_type` is `InvoiceAmountLine` on a document that is not PO-backed, as its lines would be (12); `quantity_export` still sends 1 there.
- Up to v2.3.0 `quantity_header_calculated` = 1, `price_export` = `amount_total_base_calculated`. **[3.0.0]** `quantity_export` is 1 itself; on a credit note `quantity_export` / `price_export` follow `credit_type` (a `quantity` credit sends the original line's quantity and price, a `price` credit the original quantity and the net per original unit, an `other` one quantity ±1 and the unsigned net)

### 3.15 Fields not listed above

**[2.0] The 21 fields added to the line-level schema:** `delivery_date`, `requester_email_xml`, `source_country`, `type_of_receipt`, `cash_accounting_scheme_reference`, `payment_order_number`, `payment_order_reference`, `split_payment_mechanism`, `recipient_electronic_address`, `sender_electronic_address`, `recipient_party_identifier`, `sender_party_identifier`, `credit_reason`, `exchange_rate`, `invoice_misc_charge`, `invoice_rounding_amount`, `invoice_shipping_charge`, `item_tax_description`, `item_tax_exempt`, `item_tax_out_of_scope`, `item_tax_reverse_charge`. The 20 captured ones are engine fields with `pre_trained_field_id: null`. `type_of_receipt` sits in `payment_terms_section` on the line-level schema but in `general_info_section` on the Inbox.

**[3.1.0] Fields from e-invoices:** `delivery_number` (3.1), `invoice_from_address_json` and `ship_from_address_json` (3.5) — captured, `score_threshold: 0`, engine fields on the line-level engine, on the line-level template, the Inbox and the e-invoicing country schemas.

**[2.1.0] CFDI fields** (`cfdi_section`, MX schema visible, Inbox hidden): `series`, `folio_number`, `use_of_invoice`, `form_of_payment`, `payment_method`, `issuance_place`, `confirmation`, `type_of_relationship`. All `string`, captured, `score_threshold: 0.0`, engine fields on the line-level engine with no pretrained seed. Exported as `series`, `folio-number`, `use-of-invoice`, `form-of-payment`, `payment-method`, `issuance-place`, `confirmation`, `type-of-relationship` when non-empty.

**Requestor routing:** `requestor_email` (enum, MDH), `requestor_email_calculated` (formula), `item_requestor_email_match`, and up to v2.3.0 `item_order_requestor_match` (never filled; **[3.0.0]** removed). They feed `requester-email` in the export (see 7.3). **[2.3.0]** `MDH - Main` configs 4 and 5 project `requisition-header.requested-by.email` into a `requestor-email` key (`$ifNull` → `''`) and map that key, instead of mapping the dotted path directly.

**Other header fields:** `po_line_recipient_name_match`, `po_line_supplier_name_match`, `service_period_start_text` / `service_period_end_text`, `po_line_sp_start_date_match` / `po_line_sp_end_date_match`, `po_line_sp_*_normalized`; up to v2.3.0 also `order_item_number_export` and `po_line_supplier_display_name_match` (**[3.0.0]** removed).

**Other line-item columns:** `item_order_header_status_match`, `item_po_line_recipient_name_match`, `item_po_line_supplier_name_match`, `sp_item_start_date_text` / `sp_item_end_date_text`, `item_po_line_sp_*_normalized`, `service_period_item_start` / `service_period_item_end`, `service_period_item_dates_parsed`; up to v2.3.0 also `item_po_line_split_billing_match`, `item_order_header_ship_to_addr_match` and `item_po_line_supplier_display_name_match` (**[3.0.0]** removed).

**Per-environment constants:** `coupa_api_base_url` and `oauth_client_id` are formulas that return hard-coded constants and must be overridden per environment (see 14). `country_code` is `''` on the baseline schemas and `'BE'` / `'PL'` / `'FR'` / `'DE'` (**[2.1.0]** + `'IT'` / `'MX'`; **[2.2.0]** + `'RO'`; **[3.1.0]** + `'RS'` / `'NO'` / `'DK'` / `'AE'`) on the country schemas, and **[3.0.0]** `''` on the US schema too; the export sends it as `override-tax-country`.

---

## 4. Data Import — Coupa to Rossum

### 4.1 Import Hooks

Twelve scheduled imports (**[3.0.0]** thirteen) replicate Coupa master data into Rossum Data Storage. Each one:
1. Authenticates via OAuth client credentials
2. Calls a Coupa API endpoint with field selection
3. Stores results in a Rossum Data Storage collection
4. Syncs differentially — only records created or updated since the last run

The datasets, endpoints and schedules below are identical in both baselines, apart from the **[3.0.0]** Invoices import (#13). What differs is the extension carrying them:

| | CIB 1.x | CIB 2.0 |
|---|---|---|
| Hook name | `Coupa Webhook Import - X (CIB)` | `Coupa Master Data Import - X (CIB)` |
| `type` | `webhook` to `https://<cluster gateway>/svc/scheduled-imports/api/coupa/v1/import` — the release ships `shared-eu2.rossum.app`; the deploy tool sets the host per region from its `hooks.csv` (`elis.rossum.ai`, `shared-eu2.rossum.app`, `us.app.rossum.ai`), never the org's vanity domain | `job` (Store template 55) |
| Events | `invocation.scheduled`, `invocation.manual` | `invocation.scheduled`, `invocation.manual` |
| Settings root | `settings.credentials` + `settings.import_config` + `settings.job_run_settings` | the same |
| Schedule lives in | `config.schedule.cron` | `config.schedule.cron` |
| Webhook-only config | `timeout_s` 30, `retry_count` 4, `max_polling_time_s` 300, webhook `secret` | — |

The settings are identical between the baselines; only `type`, the webhook `config.url` and retry settings, and `hook_template` (none vs 55) differ.

In both baselines the imports subscribe to `invocation.manual`, so they can be triggered by hand — which is how the deploy seeds the datasets right after a deploy — and `settings.job_run_settings.max_run_time_s` is `36000`.

**[2.0] Running the import jobs** (job hooks in general: `rossum-reference` → Job Extension):

- **Template 55 must be visible.** It is shown only to organization groups with the
  `integrations_team` visibility tag; without it `GET /hook_templates/55` returns 404, the hooks
  cannot be installed, and a prd2 deploy of them stalls on a template picker
  (`prd-reference` → Hooks created from Store templates). Only Rossum can add the tag.
- **Each hook needs a `token_owner`** — without one every run fails at once with `Set the token
  owner of the extension.`
- **Watch runs in the run log**, not the hook log: `rossum_list_hook_logs` with
  `include_run_log=true`, or `GET /hooks/runs?hook=<id>`, then
  `GET /hooks/runs/<uuid>/logs` shows `waiting` → `running`, one `Imported N records` line per
  page, and the failure reason. Expect minutes in `waiting` before a worker picks the job up.
- **A run that ends `completed` with no `Imported N records` line imported nothing.** `${last_modified_date}` resolves to the start of the last *successful* operation for that `dataset_name` in the org's MDH operation log (`GET /svc/master-data-hub/api/v1/operation/?dataset_name=<name>`). The log survives teardown, collection drops and new hook IDs, so a redeploy into the same org resumes from the old watermark against an empty collection and imports 0 records. Repair: set the anchor key to a literal `1970-01-01T00:00:00Z`, invoke once, check the count, then restore `${last_modified_date}` (`coupa-bulk-replication`). This applies to both baselines and to any redeploy into an org that had CIB before, whichever way it was deployed. The deploy tool does not do this repair.
- **Paging:** `records_per_request` is at most 50; `offset` and `limit` cannot appear in `query`
  (the job pages with them itself).
- **Records keep Coupa's field names**: `fields: ["updated_at"]` is stored as `updated-at`. Write
  MDH queries against the stored names.

| # | Dataset | Coupa Endpoint | Schedule | Notes |
|---|---------|---------------|----------|-------|
| 1 | `suppliers_test` | `/api/suppliers` | `0 */2 * * *` (every 2h) | Active/inactive suppliers |
| 2 | `account_types_test` | `/api/account_types` | `5 */2 * * *` | Entities / Chart of Accounts |
| 3 | `purchase_orders_test` | `/api/purchase_orders` | `*/15 * * * *` (every 15m) | PO headers — frequent sync |
| 4 | `purchase_order_lines_test` | `/api/purchase_order_lines` | `*/15 * * * *` (every 15m) | PO lines — frequent sync |
| 5 | `lookup_values_test` | `/api/lookup_values` | `15 */2 * * *` | Billing segments (not used in CIB logic directly) |
| 6 | `tax_codes_test` | `/api/tax_codes` | `10 */2 * * *` | Tax codes with rates/countries |
| 7 | `uoms_test` | `/api/uoms` | `10 2 * * *` (daily 2am) | Units of measure |
| 8 | `tax_registrations_test` | `/api/tax_registrations` | `20 */2 * * *` | Tax registrations per entity |
| 9 | `addresses_test` | `/api/addresses` | `25 */2 * * *` | Ship-to addresses |
| 10 | `payment_terms_test` | `/api/payment_terms` | `10 1 * * *` (daily 1am) | Payment terms |
| 11 | `suppliers_remit_to_addresses_test` | `/api/suppliers` (remit_to) | `25 */2 * * *` | Remit-to addresses (for custom use) |
| 12 | `contracts_test` | `/api/contracts` | `0 */2 * * *` | Contracts. **[3.0.0]** also imports `start-date`, `end-date` and `type` (5.2 config 9) |
| 13 **[3.0.0]** | `invoices_test` | `/api/invoices` | `*/15 * * * *` (every 15m) | Coupa invoices and credit notes with their lines — the originals a credit note is matched to (5.2 configs 11–13). Job `Coupa Master Data Import - Invoices (CIB)`, unbound, scope `core.invoice.read`, no status filter. Also imports payment and dispute fields nothing in CIB reads yet |

**[3.0.0] The Invoices import reads Coupa's whole invoice history.** Its first run can take about an hour; until it has finished, credit notes cannot be matched with their originals. The deploy tool patches its Coupa client secret and invokes it after the deploy, like the other imports (one new `deploy/hooks.csv` row and one new slot in `deploy/cib_target_secrets.json`).

### 4.2 Import Configuration Pattern

Both baselines use the same `settings` layout. Neither release has a `third_party_service_settings`, `nested_fields` or `auth` block; a hook built in that shape cannot be read by the import service.

```json
{
  "credentials": {
    "base_api_url": "https://<tenant>.coupacloud.com/",
    "client_id": "<coupa-oauth-client-id>",
    "client_scope": "core.supplier.read"
  },
  "import_config": {
    "endpoint": "api/suppliers",
    "dataset_name": "suppliers_test",
    "method": "update",
    "id_keys": ["id"],
    "records_per_request": 50,
    "query": {
      "fields": ["id", "name", "display_name", {"primary_address": ["id", "city"]}],
      "order_by": "id",
      "updated-at[gt_or_eq]": "${last_modified_date}"
    }
  },
  "job_run_settings": { "max_run_time_s": 36000 }
}
```

**Key configuration properties**:
- `query.fields` — fields to replicate. Nested objects are single-key objects with Coupa's snake_case names (`primary_address`, `remit_to_addresses`, `payment_term`). Addresses and Payment Terms ship without `fields` and import whole records.
- `query.order_by` — `id` on all 24 shipped import hooks of 1.x and 2.x, and on the **[3.0.0]** Invoices job. The import pages by offset, so the sort key must be unique; `updated_at` has ties that duplicate or drop records.
- `query["updated-at[gt_or_eq]"]` — the delta anchor. Remit To Addresses uses `remit-to-addresses[updated-at][gt_or_eq]` instead; tooling that rewrites the anchor must handle both keys. Leaving the anchor out re-imports everything on every run.
- `method` — the dataset write mode, not an HTTP verb. `update` upserts by `id_keys`; `replace` rewrites the dataset. All 12 shipped hooks (**[3.0.0]** 13) use `update`.
- `credentials.client_scope` — the OAuth scope for the endpoint (see 16).

For a project-specific slice the baseline does not ship (a `lookup_values` segment, a child
level, one currency's exchange rates), start from the `master-data/coupa-import-delta` part
(`parts-index`).

#### `dir: desc` in the shipped PO imports

The Purchase Orders and Purchase Order Lines imports ship with `"dir": "desc"` in `query` in both releases. The parts library (`coupa-import-delta`, `coupa-bulk-replication`) says never to add it, because the import service can return only the first page and hang until the run-time kill. On 2026-10-13 full loads with it did finish (purchase_orders 24–52 min, purchase_order_lines 32–92 min), so the hang is not deterministic. If a PO import hangs or stays `processing`, remove `dir` first.

#### Status filters on incremental imports

The baseline imports filter on `updated-at[gt_or_eq]: ${last_modified_date}` (Remit To Addresses: `remit-to-addresses[updated-at][gt_or_eq]`) and on no status.
Project-specific slices often add more — `active: "true"`, `status`, `lookup[name][in]` — and a
status key in an incremental query is a trap: the import returns records that **changed and
still match**, so a GL account deactivated after the first load no longer matches, is never
fetched again, and stays `active: true` in the dataset. Matching keeps offering it. On one
project, 17 GL accounts deactivated in Coupa during the previous month were still active in the
dataset.
Deletions never arrive either: the import only upserts.

Ask two questions about every query key other than `updated-at`:

1. **Can a record leave the filtered set through an update?** (`active`, `status`.) If yes, do
   not filter on it in the import. Import the field (keep it in `fields`) and filter in the MDH
   matching query — inside `$search` or after the `$lookup`.
2. **Does anything downstream need the records outside the set?** (A "this PO is closed" or
   "this account is deactivated" warning instead of "not found", a validation rule.) If yes,
   load them, including in the first full load.

A filter is fine when the field never changes for a record (`lookup[name][in]`, a parent, a
currency, a `created-at[gt_or_eq]` floor), when records can only enter the set, and in a one-time
seed or bulk load whose follow-up incremental import is unfiltered. Limit history by
`created-at`, not by status.

**Detect:** query the endpoint with the excluded state and `updated-at[gt_or_eq]` set to the
dataset's first load (e.g. `active=false`), look those `id`s up in the dataset, and count the ones
still active.
**Repair:** first check that every matching query filters the status itself — a query that
relied on the import filter starts offering inactive records. Then remove the filter and let
one run use a fixed `updated-at[gt_or_eq]` date reaching back to the earliest stale record (it
is the backfill — in the case above an 18-record window, a 3-second run, 17 of 17 corrected),
then restore `${last_modified_date}`.

### 4.3 Dataset Naming Convention

Every imported dataset and the supplier and customer memorization collections carry the `_test` suffix by default (e.g., `suppliers_test`); `_tax_code_memorization` has none. The suffix is part of the release: the import hooks' `dataset_name` and the MDH configurations carry it, and the deploy tool creates the memorization collections under these fixed names — it has no suffix setting. It was chosen because CIB is deployed first against a Coupa TEST instance. When promoting to production:
- Create new datasets without `_test` suffix (e.g., `suppliers`)
- Update all MDH configurations, memorization hooks, and import webhooks to reference the new dataset names
- Or keep `_test` suffix and just point the import at the production Coupa URL

### 4.4 Memorization Collections

These are not imported from Coupa but built up by Rossum as users process documents:

| Collection | Created By | Natural Key | Stored Fields |
|-----------|-----------|-------------|---------------|
| `_supplier_memorization_test` | Supplier Memorization hook | `sender_name` + `sender_address` | `sender_match` |
| `_customer_memorization_test` | Customer Memorization hook | `recipient_name` + `recipient_address` | `recipient_match` |
| `_tax_code_memorization` | Tax Coding Memorization hook | `recipient_match` + `sender_match` + `line_item.item_description` + `description_export` | `item_tax_code_match`, `description_export`, `tax_code_match` |

> A filling collection is **not** evidence that memorization works — a key that is too specific mints a new row per document and is never recalled. Run the reuse-rate check in [9.1.1 Health check](#911-health-check-is-the-memorization-collection-actually-being-reused) before trusting any of these.

---

## 5. Master Data Hub — Matching & Enrichment

The MDH is the core engine that connects extracted document data to Coupa master data. CIB has **4 MDH hooks** with **15 match configurations** (**[3.0.0]** 18: `MDH - Main` gains three for credit notes).

### 5.1 Hook Execution Order

```
MDH - Main (CIB)  (events: initialize, started, updated)
    ├── MDH - Payment Terms (CIB)        (run_after: MDH - Main)
    ├── MDH - Tax Codes (CIB)            (run_after: MDH - Main) — line-level and e-invoicing country queues only
    └── MDH - Coupa Invoice Check (CIB)  (run_after: MDH - Main)
```

Source-org IDs: **[1.x]** 343051 / 453520 / 540278 / 735955; **[2.0]** 1123384 / 1123400 / 1123401 / 1123402. A deployed org has its own.

### 5.2 MDH - Main (10 configurations; [3.0.0] 13)

**Config 1: Entities / Account Types** → `recipient_match`
- Dataset: `account_types_test`
- 9-query cascade: manual search → memorization → exact VAT → exact name → fuzzy name → exact address name → fuzzy address name → fuzzy name+address → all entities (**[3.0.0]** the first 100 active entities by name)
- Maps: `recipient_name_match`, `recipient_primary_address_match`, `recipient_entity_country_code_match`

**Config 2: Customer Tax Registration** → `recipient_tax_registration_match`
- Dataset: `tax_registrations_test`
- Up to v2.3.0: 4-query cascade: exact number + owner-id → owner-id only → number only → all active
- **[3.0.0]** 2-query cascade, following Coupa: (1) an active registration owned by the matched entity's primary address (`owner-type: Address`) whose number equals `{recipient_tax_id_normalized}` compared upper-case with spaces and `- . / ( ) :` removed → (2) any active registration of that address (one: selected, the one Coupa would take itself; several: the user picks). No match across other owners and no "all active" fallback — Coupa refuses a number that is not the invoice's buyer's, and the field is now exported as `buyer-tax-registration`. Known limit: when the chart of accounts belongs to a legal entity with its own bill-to address, Coupa takes that address's registrations, which CIB's datasets do not carry
- Maps: `recipient_country_code_match`

**Config 3: Supplier** → `sender_match`
- Dataset: `suppliers_test`
- 7-query cascade: manual search → memorization → exact tax-id → exact primary-address VAT → exact name (`$toLower`) → fuzzy name → fuzzy name+address. No query uses `display-name`
- Maps: `sender_country_code_match`, `sender_payment_days_match`, `sender_display_name_match`, `sender_number_match`, `sender_name_match`. **[3.0.0]** only `sender_payment_days_match` and `sender_name_match`; the label is `{name} - {display-name}`

**Config 4: Order Header - Line Items** → `item_order_header_match`
- Dataset: `purchase_orders_test`
- 1 query: exact `po-number` match with `{item_order_id_calculated}`
- Condition: `'{item_order_id_calculated}' != '' and '{order_id}' == '{order_id}' and '{item_order_id}' == '{item_order_id}'`
- Maps: `item_order_header_status_match`, `item_order_header_ship_to_addr_match` (**[3.0.0]** removed), `item_requestor_email_match`

**Config 5: Order Header - Headers** → `order_header_match`
- Dataset: `purchase_orders_test`
- 1 query: exact `po-number` match with `{order_id_calculated}`
- Condition: `'{order_id_calculated}' != '' and '{order_id}' == '{order_id}'`
- Maps: `order_header_status_match`, `order_header_ship_to_addr_match`, `requestor_email`

**Config 6: Order Line - Line Items** → `item_order_item_match`
- Dataset: `purchase_order_lines_test`
- 6-query cascade: date range match → source-part-num match → description exact → description fuzzy → all lines for order → fallback without account lookup
- Condition: `'{item_order_id_calculated}' != ''`
- Maps 16 fields including: `item_po_line_number_match`, `item_po_line_type_match`, `item_po_line_uom_match`, `item_po_line_total_match`, `item_po_line_price_match`, `item_po_line_description_match`, `item_po_line_quantity_match`, `item_po_line_status_match`, `item_po_line_recipient_match`, `item_po_line_recipient_name_match`, `item_po_line_supplier_match`, `item_po_line_supplier_display_name_match`, `item_po_line_supplier_name_match`, `item_po_line_currency_match`, `item_po_line_sp_start_date_match`, `item_po_line_sp_end_date_match`. **[3.0.0]** 11 — without the total, price, description, quantity and supplier display name, which the *PO Line* label shows instead (3.10)
- **[3.0.0]** The service-period query (1) is skipped when the document or the PO line has no service period. Up to v2.3.0 it errored on an empty period and, on a missing one, returned every PO line without a period, so the cascade stopped there and never tried the part number or the description. The fuzzy description query takes up to 1000 `$search` hits before filtering (a `$search` stage returns only its top 50 unless `$limit` follows it directly)

**PO Line Account Resolution**: The query uses `$cond` to resolve the account from either `account.account-type-id` or the first element of `account-allocations[0].account.account-type-id`, then `$lookup` to `account_types_test` to get the account type name.

**Config 7: Order Line - Headers** → `order_item_match`
- Same as Config 6 but for header-level fields (when no line items)
- Uses `{order_id_calculated}`, `{description_export}`, `{header_description}`, `{code}`, etc.
- Maps 16 fields with `po_line_*` prefix (no `item_` prefix). **[3.0.0]** 12 — config 6's eleven plus `po_line_description_match`, which `description_export` reads. The service-period and fuzzy changes of config 6 apply here too

**Config 8: Customer Ship-To Address** → `recipient_ship_to_match`
- Dataset: `addresses_test`
- 2-query cascade: exact ID match using `{order_header_ship_to_addr_match}` → fuzzy address search on `{recipient_address}`
- Label template: `{"name"} {"street1"} {"street2"} {"city"} {"postal-code"} {"state"}`
- **[3.0.0]** query 1 converts the PO's ship-to id once (empty: no match); up to v2.3.0 it converted the id of every address and failed when the PO had no ship-to address. The fuzzy query takes up to 1000 hits before filtering

**Config 9: Contract** → `contract_match`
- Dataset: `contracts_test`
- Up to v2.2.x: 1 query, exact `number` match with `{contract_number_normalized}`; maps the contract `number`
- **[2.3.0]** 2-query cascade: exact `number` with `status` in `approved` / `published` → exact `number`, any status (so the document still shows the contract it references, without being backed by it). Maps the contract **`id`**, label `{number} - {name} ({status})`. An amended contract keeps its number and the earlier versions go inactive, so several contracts can share a number: on multiple matches the field stays on the `---` default and a warning asks the user to pick one. With nothing selected, the document is not contract-backed.
- **[3.0.0]** query 1 matches only a contract Coupa accepts on an invoice line: `status: published`, `used-for-buying: true`, `type` not `AmendmentContract` / `MasterContract`, and now within `start-date` / `end-date` (an empty date passes). An approved or expired contract failed the export with "Unable to find valid Contract record". Query 2 is unchanged — but see the caveat on `backing_document` in 3.11. Label `{number} - {name} ({status}) · {supplier.name} · {default-account.account-type.name}`
- Maps: `contract_supplier_match`, `contract_supplier_name`, `contract_customer_match`, `contract_customer_name`, `contract_status_match`

**Config 10: Order Blanket Header** → `order_blanket_match`
- Dataset: `purchase_order_lines_test`
- 1 complex aggregation: finds PO lines where account matches `{recipient_match}` AND supplier matches `{sender_match}`, then joins to POs with status `"issued"`. **[3.0.0]** supplier filter first (indexed), then the entity; sorted by PO number (3.10)
- All result actions = `default` (always shows list for user selection)

**Config 11 [3.0.0]: Original Invoice (credit notes)** → `original_invoice_match`
- Dataset: `invoices_test`. Condition: `'{document_type}' == 'credit_note'`
- 10-query cascade. On the credit note's PO (`{cn_po_number}`): number + date → number + total → number → total. Then the same supplier and chart of accounts: number + date → number + total → number → total. No match: the invoices of the credit note's PO, then the newest 50 invoices of the supplier and chart of accounts, to pick from
- Label `{invoice-number} - {date} - {total-with-taxes} {currency} - {status}`
- Maps: `original_invoice_number_match`, `original_invoice_date_match`, `original_invoice_total_match`, `original_invoice_po_numbers`, `original_invoice_line_count_match`, `original_invoice_supplier_match`

**Config 12 [3.0.0]: Original Invoice Line (credit notes)** → `item_original_line_match`
- Dataset: `invoices_test`. Condition: a credit note with `original_invoice_match` and a line PO (`item_order_id_calculated`)
- 4 queries: the original's line on the same PO line with the same unit price → with the same description → the original's lines on that PO line, to pick from → all the original's lines, to pick from
- Maps: `item_original_line_description_match`, `_type_match`, `_price_match`, `_uom_match`, `_po_line_match`

**Config 13 [3.0.0]: Original Invoice Line - Headers (credit notes)** → `original_line_match`
- The one line of a credit note without line items (`line_items_present == 'false'`): the original's line on the document's PO line with the credit note's net as its total → with the same description → the original's lines on that PO line → all its lines (an original with one line: selected)
- Maps: `original_line_description_match`, `_type_match`, `_price_match`, `_quantity_match`, `_uom_match`, `_po_line_match`

### 5.3 MDH - Payment Terms (2 configurations)

**Config 1: Payment Terms** → `payment_terms_match`
- Dataset: `payment_terms_test`
- 2-query cascade: exact match on `days-for-net-payment` + type `DaysAfterNetPaymentTerm` + active + no discount days → all active DaysAfterNetPaymentTerm without discount
- Maps: `payment_terms_days_match`, `payment_terms_code_match`

**Config 2: Early Payment Discount Terms** → `epd_payment_terms_match`
- Dataset: `payment_terms_test`
- 2-query cascade: exact match on `discount-rate` + `days-for-discount-payment` → all with discount days
- Condition: `'{epd_detected}' == 'true'`
- Maps: `epd_payment_terms_days_match`, `epd_payment_terms_code_match`, `epd_payment_terms_rate_match`

### 5.4 MDH - Tax Codes (2 configurations) — LINE LEVEL ONLY

**Config 1: Tax Codes (line-items)** → `item_tax_code_match`
- Dataset: `tax_codes_test` + `_tax_code_memorization`
- Complex single-query aggregation with:
  1. Memorization lookup via `$unionWith` on `_tax_code_memorization` (matches `sender_match` + `recipient_match` + `item_description`)
  2. Three-tier country matching via `$facet`: recipient country code → entity country code → any country
  3. Deduplication and priority sorting

**Config 2: Tax Codes (headers)** → `tax_code_match`
- Same pattern as line-items but uses `description_export` and `tax_rate_calculated` instead of `item_description` and `item_rate_calculated`

**[3.0.0] changes to both configurations:**
- The document's rate and the codes' `percentage` are both rounded to 1 decimal for the match, so codes such as 6.25 % or 9.975 % match their rate now that `item_rate_calculated` / `tax_rate_calculated` are no longer rounded (3.13). Each config also maps the code's percentage into the new hidden `item_tax_code_rate_match` / `tax_code_rate_match`, which the export sends as the tax line's `rate` — so a rate computed from the captured amounts (e.g. 20.96 %) is never sent with a 21 % code, which a VAT code refuses.
- The memorized code is recalled only at the document's rate, the newest record first, and never for an empty description. Up to v2.3.0 the recall ignored the rate and country, picked any of several records and matched the empty description that FatturaPA, CFDI and KSeF documents share, so e.g. a Mexican 16 % code could be pre-selected on Italian invoices.
- The header recall also takes the code memorized for a *line* whose description equals the header description (header records first) — a document without line items exports its description and header code as its one line.

Because the hook is bound only to the line-level and e-invoicing country queues, Config 2 never runs on the header-level queue (**[3.0.0]** nor on the US queue), so `tax_code_match` stays empty there. The "headers" in its name means "no line items", not "header-level taxation".

### 5.5 MDH - Coupa Invoice Check (1 configuration)

**Config: Coupa Invoice Existence Check** → `duplicate_invoice_statuses`
- Source: **External API** (not dataset — live Coupa call)
- Authentication: OAuth client credentials with `core.invoice.read` scope
- Query: GET `/api/invoices?supplier_id={sender_export}&invoice_number={document_id_manual}&fields=["id","status"]`
- Returns list of existing Coupa invoice statuses for the same supplier + invoice number
- Used for duplicate detection in Coupa
- The Coupa tenant URL and `client_id` are **hard-coded** in `source.auth` and in the query URL; only the secret comes from `{secrets.client_secret}`. Override both per environment (see 14)

---

## 6. Business Rules Validation

Validation is implemented with **native Rossum Rules** (the `/v1/rules` entity) in both baselines — *not* with the legacy Business Rules Validation extension. Each rule is a `trigger_condition` written in TxScript plus an `actions[]` array, typically a `show_message` and an `add_automation_blocker` on the same field. See the `business-rules-reference` and `txscript-reference` packs for the entity and the expression language.

**48 baseline rules**, byte-for-byte identical between 1.x and 2.0 in both trigger conditions and actions (2.x adds rules; 3.0.0 also changes some of the 48). The only difference is the name:

- **[1.x]** every rule is prefixed `TEST - ` (e.g. `TEST - PO is Closed (CIB)`).
- **[2.0]** the prefix is dropped, and five rules are added (seven on v2.1.0, eight from v2.2.0) — see 6.4.
- **[2.3.0]** two common rules are added, `Description Too Long (Line Items)` and `Description Too Long (No Line Items)` — see 6.1.
- **[3.0.0]** 19 common rules are added (6.5), two line-level rules are renamed (6.2), `Required - Total Amount or Total Without Tax` becomes common, and many trigger conditions and messages change: the sum checks sign credit notes as Coupa gets them, the line-sum checks run only with line items, and the messages use the new labels. 69 baseline rules, 77 in all.
- **[3.1.0]** four routing rules are added (`Move to RS queue`, `Move to NO queue`, `Move to DK queue`, `Move to AE queue`, see 6.4); the 69 baseline rules change only in their `queues` (+ RS, NO, DK, AE). 81 in all.

How the 48 are scoped:

| Scope | Count | Bound to |
|---|---|---|
| Common | 36 (38 from v2.3.0; 58 from v3.0.0) | every AP queue |
| Line-level taxation only | 8 (7 from v3.0.0) | the line-level queues (**[2.0]** baseline line queue + every e-invoicing country queue) |
| Header-level taxation only | 4 | the header-level queue (**[3.0.0]** + the US queue) |

Two of the 48 are not validation at all — `ShowHide - Hide Order Item Match` and `ShowHide - Hide Tax Code Match` drive field visibility (see 9.2). **[3.0.0]** six rules only show or hide fields, and three more show a field next to their message (9.2).

### 6.1 Common Rules — 36 rules (38 from v2.3.0; 58 from v3.0.0, of which 19 are listed in 6.5)

The catalogue below is taken from the release rule objects. Names drop the ` (CIB)` suffix here; **[1.x]** adds the `TEST - ` prefix. *Blocker* means the rule also has an `add_automation_blocker` action.

| Rule | Severity | Blocker | Fires when |
|---|---|---|---|
| `Coupa Duplicate Found` | warning | yes | `coupa_invoices_statuses` not empty. Fixed text — the statuses are not in the message |
| `Coupa Total Mismatch` | warning | yes | `abs(coupa_total_calculated) != abs(amount_total)` — compared directly, not through `inv_total_issue_tag`. **[3.0.0]** both rounded to 2 decimals, and the rule also shows the hidden `coupa_total_calculated` |
| `Currency Mismatch (No Line Items)` | warning | yes | no line items, PO-backed, and `po_line_currency_match` is empty or differs from `currency.upper()` |
| `Currency Mismatch (With Line Items)` | warning | yes | the same per line, against `item_po_line_currency_match` |
| `Customer Mismatch Warning` | warning | yes | `recipient_name_match != recipient_name_export` — compared directly, not through the tag. **[3.0.0]** the message is on `recipient_name_export` (was `recipient_match`) and says the invoice uses the backing document's chart of accounts |
| `Supplier Mismatch Warning` | warning | yes | `sender_name_match != sender_name_export`. **[3.0.0]** the message is on `sender_name_export` (was `sender_match`) |
| `Duplicate Detected` | warning | yes | `is_duplicate == 'true'`. Fixed text, no link to the other annotation |
| `Invoice Date Out of Range` | warning | yes | `date_issue_manual` at least 365 days in the past (`PAST_LIMIT_DAYS`) or 180 days in the future. Up to v2.3.0 the message said "three months in the future"; **[3.0.0]** "180 days" |
| `Invoice Number Missing` | warning | yes | `document_id` empty |
| `Invoice Number Too Long` | warning | yes | `len(document_id) > 40` |
| `Invoice Number Manual Too Long` | error | yes | `len(document_id_manual) > 40` |
| `Line Total Not Equal to Quantity x Unit Price` | warning | yes | `round(item_total_base, 2) != round(item_quantity * item_amount_base, 2)`. **[3.0.0]** on credit notes compared with `abs()` — the minus may be printed on the total, the price or the quantity only |
| `Negative Amount - Not Credit Note` | warning | yes | not a credit note and `coupa_total_calculated < 0` |
| `Payment Terms Mismatch` | warning | yes | `int(sender_payment_days_match) != int(payment_terms_days_match)` |
| `PO Not Found in Coupa` | warning | yes | `order_id_calculated` set and `order_header_match` empty. **[3.0.0]** the message is on `order_id` (was `order_id_calculated`, hidden on the header-level queue) |
| `PO Not Found in Coupa (Line Items)` | warning | yes | the same per line. **[3.0.0]** on `item_order_id` (was the hidden `item_order_id_calculated`, so a document with the PO on its lines only never told the user) |
| `PO is Closed` | error | **no** | `order_header_status_match != 'issued'`, on `order_item_match` |
| `PO is Closed (Line Items)` | error | **no** | `item_order_header_status_match != 'issued'` |
| `PO Line Match Required (No Line Items)` | error | yes | no line items, PO-backed, `po_closed != 'true'` and `order_item_match` empty |
| `PO Line Match Required (Line Items)` | error | yes | line items, PO-backed and `item_order_item_match` empty |
| `PO Line is Closed` | error | **no** | `po_line_status_match` not in `created`, `received`, `partially_received`, `soft_closed_for_receiving` |
| `PO Line is Closed (Line Items)` | error | **no** | the same per line |
| `Required - Description (No Line Items)` | error | **no** | no line items and `description_export` empty |
| `Required - Line Total or Unit Price` | error | **no** | `item_total_base` and `item_amount_base` both empty |
| `Required - Recipient Match` | error | **no** | `recipient_export` empty. **[3.0.0]** the message is on `recipient_match` (*Chart of Accounts*; was `recipient_export`) |
| `Required - Total Amount or Total Without Tax` **[3.0.0]** | error | **no** | `amount_total` and `amount_total_base` both empty. Line-level only up to v2.3.0 (6.2), so the header-level queue gave no error for a document with neither total |
| `Description Too Long (No Line Items)` **[2.3.0]** | error | yes | `line_items_present == 'false'` and `len(description_export) > 1550` |
| `Description Too Long (Line Items)` **[2.3.0]** | error | yes | `len(item_description_export) > 1550` on a line |
| `Service Period …` — 10 rules | warning | yes | header and line-item (`(Line Items)`) pairs of: Start After Document End, Start Before PO Start, Start After PO End, End Before PO Start, End After PO End — comparing `service_period_*_export` / `sp_item_*_date_export` with the `*_po_line_sp_*_normalized` fields |
| `ShowHide - Hide Order Item Match` | `show_hide_field` | — | `line_items_present == 'false'` (see 9.2). **[3.0.0]** and `po_backed == 'true'` |

**[2.3.0]** The `description_export` / `item_description_export` formulas already cut to 1550 characters, so the two `Description Too Long` rules fire only when someone has overwritten the formula value by hand with a longer one.

**Not in either release**, though earlier versions of this reference listed them: a "Customer not matched" or "Supplier not matched" warning (nothing fires on an empty `sender_match`; an empty `recipient_export` is the `Required - Recipient Match` error), "Payment terms not matched", any rule on `terms_calculated`, a contract-status rule and a rule on `inactive_po_line_tag`. No rule uses `currency_upper`, which does not exist.

**Error vs. blocker.** An `error` message blocks confirmation; a `warning` does not. Automation is stopped only by `add_automation_blocker`. Ten validation rules have no blocker — the eight `error` rules marked **no** above and in 6.2, and the two `Tax Code Required` warnings in 6.2 — plus the two ShowHide rules. **[3.0.0]** thirteen: the same ten (`Required - Total Amount or Total Without Tax` now common) and three `info` rules — `Original Invoice Number Differs`, `Original Invoice Date Differs` (6.5) and `Show Payment Terms (final)` (3.3) — plus the six show/hide-only rules (9.2).

**[3.0.0] Sum checks on credit notes.** The sum checks below and in 6.3 compare a credit note's values with the sign Coupa gets them with: `n(v) = S * abs(v)` with `S = -1` when `credit_notes_amounts == 'negative'`, applied to the captured header values, against the calculated line totals (`item_total_base_calculated`, counted only where `item_total_base` was captured) and the charges with the setting's sign. Invoices are compared as captured, as before. The checks no longer fire when the printed signs differ from the setting or between header and lines, and they do fire when the export would send a different net.

### 6.2 Line Level Taxation Rules — 8 rules (7 from v3.0.0)

Bound to the line-level queue and **[2.0]** every e-invoicing country queue.

| Rule | Severity | Blocker | Fires when |
|---|---|---|---|
| `Total Amount Not Equal to Without Tax + Tax` | warning | yes | `round(amount_total, 2) != round(amount_total_base + amount_total_tax, 2)` — the captured fields, not the `_calculated` ones. **[3.0.0]** credit notes signed per the setting (above) |
| `Total Without Tax Not Equal to Sum of Item Totals` | warning | yes | `amount_total_base` differs from the sum of `item_total_base`. **[3.0.0]** only with line items (without them it compared the header with 0 and warned on every such document), against the line totals **plus the charges** (it warned on every document with a charge or allowance), credit notes signed |
| `Header Tax Not Equal to Sum of Line Taxes and Charges` | warning | yes | `amount_total_tax_calculated` differs from the sum of `item_tax_calculated` + `charges_total_tax_calculated`. **[3.0.0]** only with line items; compares `round(amount_total_tax_calculated, 2)` with `line_taxes_rounded_total` and shows that field when it fires — it fires together with `Coupa Total Mismatch` when the total is off by tax rounding |
| `Total Amount Less Than Without Tax (Tax Invoice)` | warning | yes | tax invoice and `amount_total < amount_total_base` |
| `Required - Total Amount or Total Without Tax` | error | **no** | `amount_total` and `amount_total_base` both empty. **[3.0.0]** a common rule (6.1) |
| `Tax Code Required (No Line Items, PO Backed)` — **[3.0.0]** `Tax Code Required (No Line Items, PO or Contract Backed)` | warning | **no** | no line items, PO-backed and `tax_code_match` empty. **[3.0.0]** PO- **or contract-backed** |
| `Item Tax Code Required (Line Items, PO Backed)` — **[3.0.0]** `Item Tax Code Required (Line Items, PO or Contract Backed)` | warning | **no** | line items, PO-backed and `item_tax_code_match` empty. **[3.0.0]** PO- **or contract-backed** |
| `ShowHide - Hide Tax Code Match` | `show_hide_field` | — | `line_items_present == 'false'` |

The per-line currency rule is not line-only: `Currency Mismatch (With Line Items)` is one of the 36 common rules.

**[3.0.0]** The two tax-code rules were renamed because a contract-backed invoice on a line-level queue now needs tax codes to be submitted (3.14); up to v2.3.0 it was submitted with uncoded lines and without a warning. Search for both names in an org of unknown version.

### 6.3 Header Level Taxation Rules — 4 rules

Bound to the header-level queue only (**[3.0.0]** and the US queue).

| Rule | Severity | Blocker | Fires when |
|---|---|---|---|
| `Total Amount Not Equal to Subtotal + Tax + Charges` | warning | yes | `amount_total != amount_total_base + amount_total_tax_calculated + charges_calculated` (rounded to 2) — uses `amount_total_base`, not `amount_total_base_calculated`. **[3.0.0]** credit notes signed |
| `Total Amount Not Equal to Line Sum + Tax + Charges` | warning | yes | `amount_total` differs from the sum of `item_total_base` + `amount_total_tax_calculated` + `charges_calculated`. **[3.0.0]** only with line items, credit notes signed |
| `Subtotal Not Equal to Sum of Item Totals` | warning | yes | `amount_total_base` differs from the sum of `item_total_base`. **[3.0.0]** only with line items, credit notes signed |
| `Total Amount Less Than Subtotal (Tax Invoice)` | warning | yes | tax invoice and `amount_total < amount_total_base` |

### 6.4 Rules added in 2.0 — 5 rules (7 on v2.1.0, 8 from v2.2.0; unchanged in 3.0.0; 12 from v3.1.0)

| Rule | Queue | Trigger | Action |
|---|---|---|---|
| `Move to BE queue` | E-invoicing Inbox | `field.source_country == 'BE'` | `change_queue` on `annotation_confirmed`, `reimport: true` |
| `Move to PL queue` | E-invoicing Inbox | `field.source_country == 'PL'` | as above |
| `Move to FR queue` | E-invoicing Inbox | `field.source_country == 'FR'` | as above |
| `Move to DE queue` | E-invoicing Inbox | `field.source_country == 'DE'` | as above |
| `Move to IT queue` **[2.1.0]** | E-invoicing Inbox | `field.source_country == 'IT'` | as above |
| `Move to MX queue` **[2.1.0]** | E-invoicing Inbox | `field.source_country == 'MX'` | as above |
| `Move to RO queue` **[2.2.0]** | E-invoicing Inbox | `field.source_country == 'RO'` | as above |
| `Move to RS queue` **[3.1.0]** | E-invoicing Inbox | `field.source_country == 'RS'` | as above |
| `Move to NO queue` **[3.1.0]** | E-invoicing Inbox | `field.source_country == 'NO'` | as above |
| `Move to DK queue` **[3.1.0]** | E-invoicing Inbox | `field.source_country == 'DK'` | as above |
| `Move to AE queue` **[3.1.0]** | E-invoicing Inbox | `field.source_country == 'AE'` | as above |
| `KSeF Offline Invoice (PL)` | AP Documents - PL | `field.ksef_offline_invoice == 'true'` | blocking `error` + automation blocker on `ksef_offline_invoice` |

The routing rules are the only rules on the Inbox, and the only rules in CIB whose action is `change_queue` rather than a message. `KSeF Offline Invoice (PL)` is the only country-specific *validation* rule: an invoice issued while the issuer was offline has no KSeF number yet, and the rule blocks confirmation until one is assigned.

### 6.5 Common rules added in 3.0.0 — 19 rules [3.0.0]

All bound to every AP queue. Fourteen concern credit notes and fire only when `document_type == 'credit_note'`; most need a matched `original_invoice_match` (5.2 config 11).

| Rule | Severity | Blocker | Fires when |
|---|---|---|---|
| `Original Invoice Not Matched` | warning | yes | no `original_invoice_match` |
| `Original Invoice Number Differs` | info | no | the printed `original_document_id` differs (case-insensitive, ignoring leading and trailing spaces) from the matched number; the matched one is sent |
| `Original Invoice Date Differs` | info | no | `original_date_issue_text` differs from the matched date; the matched one is sent |
| `Original Invoice Supplier Differs` | warning | yes | the original's supplier is not `sender_export` — a credit note links only to an invoice of the same supplier |
| `Credit Note Exceeds Original Invoice` | warning | yes | `abs(amount_total) > abs(original_invoice_total_match)` |
| `Credit Note PO Differs From Original` | warning | yes | `cn_po_number` is not among `original_invoice_po_numbers` |
| `Credit Note Without PO, Original PO-Backed` | warning | yes | the original has PO numbers, the credit note none |
| `Credit Note Without Lines, Original With Several` | warning | yes | no line items and `original_invoice_line_count_match > 1` — only one original line is credited |
| `Original Line Missing (Line Items)` | warning | yes | PO-backed original and a line with no `item_po_line_number_match` or no `item_original_line_match`. Only a missing `item_original_line_match` keeps the credit note a draft (`sf_submit_for_approval`); a line with an original line but no PO-line match is still submitted |
| `Original Line On Another PO Line (Line Items)` | error | yes | `item_original_line_po_line_match` is not this line's `PO/line` — Coupa would refuse the credit note |
| `Original Line On Another PO Line (No Line Items)` | error | yes | the same for `original_line_match` against `order_id_calculated` / `po_line_number_match` |
| `Credit Note Total Sign` | error | yes | `coupa_total_calculated` has the wrong sign for `credit_notes_amounts` — the lines charged back outweigh the credits |
| `Credit Note Fields` | `show_hide_field` | — | shows `original_invoice_match` on credit notes |
| `Original Line (No Line Items)` | `show_hide_field` | — | shows `original_line_match` on a credit note without line items once the original is matched |
| `PO Line Chart of Accounts Mismatch (Line Items)` | error | yes | a line's `item_po_line_recipient_name_match` differs from `recipient_name_export`; the message is on the line's *PO Line*. Replaces `item_recipient_mismatch_tag` |
| `PO Line Supplier Mismatch (Line Items)` | error | yes | a line's `item_po_line_supplier_name_match` differs from `sender_name_export` — Coupa refuses another supplier's PO line even on a draft. Replaces `item_supplier_mismatch_tag` |
| `Show Supplier (final)` | `show_hide_field` | — | shows `sender_name_export` when it differs from `sender_name_match`, from any line's PO-line supplier, or (credit notes) from the original's supplier |
| `Show Chart of Accounts (final)` | `show_hide_field` | — | shows `recipient_name_export` when it differs from `recipient_name_match` or from any line's PO-line chart of accounts |
| `Show Payment Terms (final)` | `show_hide_field` + info | no | shows `payment_terms_code_export` when it differs from `payment_terms_code_match` (EPD terms apply), with an info message |

Pairing the lines stays optional: a credit note whose lines have no original line can still be confirmed and exported, but it is not submitted (3.14) and Coupa does not release the goods receipt for those lines.

---

## 7. Export Pipeline — Rossum to Coupa

The export pipeline is a chain of hooks that execute on the `annotation_content.export` event, driven by `run_after`. Both baselines start from the same Jinja mapping and end at the same Coupa invoice, but the chain between them was rebuilt in 2.0.

### 7.1 Pipeline Flow

**[1.x] — eight webhooks, four of them response parsers:**

```
Export Mapping (418429/419136)     ← Jinja template → Coupa invoice JSON
    │
Create Draft (418430)              ← POST /api/invoices → Draft invoice created
    │
Create Draft - parse response (418431)  ← Extracts api1_status_code, coupa_invoice_id
    │
    ├── Attach Image Scan (418432)      ← PUT /api/invoices/{id}/image_scan (gated by api2_gate)
    │       │
    │   parse response (418433)         ← Extracts api2_status_code
    │
    ├── Attach Rossum URL (418434)      ← POST /api/invoices/{id}/attachments (gated by api2_gate)
    │       │
    │   parse response (418435)         ← Extracts api3_status_code
    │
Submit Document (418436)           ← PUT /api/invoices/{id}/submit (gated by api4_gate)
    │
Submit Document - parse response (418437)  ← Extracts api4_status_code
    │
Handle Coupa Responses (418438)    ← Serverless function: shows errors/warnings
```

Attach Image Scan and Attach Rossum URL run in **parallel** (both depend on 418431). Submit waits for both.

**[2.0] — five serverless functions in a strict line:**

```
Export Mapping - Line Level (1123383)  /  - Header Level (1123394)   ← Jinja template → Coupa invoice JSON
    │
Export Pipeline - 1. Create Draft (1157241)             ← POST /api/invoices
    │
Export Pipeline - 2. Attach Image Scan (1342015)
    │
Export Pipeline - 3. Attach Rossum URL (1342016)
    │
Export Pipeline - 4. Attach Supplementary Files (1342017)   ← new in 2.0
    │
Export Pipeline - 5. Submit Document (1342018)
    │
Handle Coupa Responses (1123389)                        ← reads document_relations, surfaces errors
```

Three things changed with it:

- **No response-parser hooks.** Each stage handles its own response, and response *bodies* land in `document_relations` rather than in schema fields. 2.0 therefore removed `api1_status`, `api{1,2,3,4}_response_body`, `api{2,3,4}_url`, `api{2,4}_gate`, `oauth_url` and `create_draft_url`. The `api{1,2,3,4}_status_code` fields **survive**, joined by `attachments_status_code` for the new stage 4.
- **No per-cluster URL.** The stages are `function` hooks, so a deployment no longer has to point them at the right region. `Export Mapping` remains a `webhook` against the Custom Format Templating service and still does.
- **Serial, not parallel.** Every stage declares the previous one in `run_after`, including the two attachment stages that ran in parallel in 1.x.
- **Stage 4 is new.** It attaches the source email as `.eml` and every e-invoice XML (`iterate_over` the document relations of type `einvoice`). All five stages run the same Request Processor code and differ only in settings; only Submit has `retry_count` 4, the others 0.
- **[3.0.0] Current Request Processor code.** The five hooks carry the current code of the Store template *Export Pipeline - Request Processor* (a function hook built from a template holds a copy of its code that does not follow template updates). A Rossum API call that fails with 429 or 503 is now retried, and so is a GET, PATCH, PUT or DELETE that fails with 408, 502, 504 or a connection error — up to 3 times, with backoff, honouring `Retry-After`; the error names the status code, method and URL. Settings and the calls to Coupa are unchanged.

> **[2.0] deployment prerequisite.** The pipeline functions need `maximum_hook_timeout` ≥ 360s on the organization group. Without it every pipeline hook is rejected at deploy with `400 Ensure this value is less than or equal to 60` — and because prd2 logs that per hook and still exits 0, the deploy looks successful while the organisation has **no export chain at all**. Only Rossum can raise the cap; arrange it before the deploy.

### 7.2 Gating Logic

**[1.x]** — gates are schema fields:

- `api2_gate`: non-empty if `api1_status_code == "201"` — gates API 2 and 3
- `api4_gate`: non-empty if `api1_status_code == "201"` AND `sf_submit_for_approval == "Yes"` — gates API 4

**[2.0]** — stages 2–4 gate on `api1_status_code` 200/201 and a non-empty `coupa_invoice_id`. Stage 5 `Submit Document` gates on `api3_status_code` — the **Attach Rossum URL** stage — and on `sf_submit_for_approval == "Yes"`. A failed URL attachment therefore blocks submission, and up to v2.3.0 `Handle Coupa Responses (CIB)` showed no message for it: the invoice silently stayed a draft. **[3.0.0]** the failed attachment shows a warning ("Coupa backlink"), and the submission is checked only when stage 3 succeeded (7.6).

In both: if draft creation fails, the later calls are skipped. If submission is not warranted, only the submit call is skipped — the invoice stays a draft in Coupa. **[2.0]** Submit is also skipped when stage 3 fails; **[1.x]** submit depends only on `api1_status_code` through `api4_gate`.

### 7.3 Export Mapping Template (Line Level)

The Jinja template produces Coupa invoice JSON. Key structure (up to v2.3.0; **[3.0.0]** changes below):

```json
{
  "taggings": [{"tag": {"name": "rossum_draft|rossum_submit"}}, {"tag": {"name": "rossum_automated"}}],
  "currency": {"code": "EUR"},
  "supplier": {"id": 12345},
  "document-type": "Invoice",
  "account-type": {"id": "entity_id"},
  "invoice-date": "2024-01-15",
  "invoice-number": "INV-001",
  "payment-term": {"id": 12},
  "line-level-taxation": true,
  "invoice-charges": [{"type": "InvoiceShippingCharge", "total": 10, "tax-lines": {"tax-line": {"type": "TaxLine", "amount": 1.9, "rate": 19}}}],
  "invoice-lines": [
    {
      "uom": {"code": "EA"},
      "price": 100.00,
      "type": "InvoiceQuantityLine",
      "quantity": 2,
      "description": "Widget",
      "order-line-num": "1",
      "order-header-num": "PO-001",
      "tax-lines": {"tax-line": {"type": "TaxLine", "amount": 38.00, "rate": 19, "tax-code": {"id": 5}}}
    }
  ]
}
```

**Conditional elements in template:**
- `taggings`: `rossum_tag`, plus `rossum_automated` if the annotation was automated — nothing else. The other `*_tag` fields are internal and are not sent. (**[3.0.0]** only `doc_intel_automated`, see below.)
- `ship-to-address`: Only if `recipient_ship_to_match` is set
- `contract`: Only if `backing_document == "contract"`. **[2.3.0]** sends `{"id": contract_match}` (the Coupa contract id); earlier releases sent `{"number": …}`. The header-level mapping has the same change
- `payment-term`: Only if `payment_terms_export` is set
- `requester-email`: From `requestor_email` or `requestor_email_calculated`
- Line items: Loop over `line_items` tuple, with fallback to header fields if no line items
- **[2.0]** also sends `creation_source`, a `requester_email_xml` fallback for `requester-email`, `override-tax-country` from `country_code`, the e-invoice party fields, `transaction-uuid`, `split-payment-mechanism`, and on each line `line-tax-exempt`, `line-tax-reverse-charge`, `line-tax-out-of-scope` and `line-tax-description`
- **[2.1.0]** also sends the eight CFDI attributes (`series`, `folio-number`, `use-of-invoice`, `form-of-payment`, `payment-method`, `issuance-place`, `confirmation`, `type-of-relationship`), each only when its field is non-empty — so the shared line-level mapping stays valid for every other country

**[3.0.0] What changed in both mappings:**
- `taggings` holds only `doc_intel_automated`, and only for an automated annotation (otherwise an empty array). `rossum_submit` / `rossum_draft` and `rossum_automated` are no longer sent; whether an invoice was submitted is its Coupa status. Anything in Coupa filtering on the old tags (views, approval rules) must use the status or `doc_intel_automated`.
- `document-type` is gone: Coupa has no such field and derives the type from `is-credit-note`. A customisation reading it in the template must use `is-credit-note`.
- `supplier-total`, `gross-total` and `total-with-taxes` send `amount_total_export` (the credit note's sign, 3.7) instead of `amount_total`.
- `buyer-tax-registration: {"number": …}` from `recipient_tax_registration_match`, when set.
- `original-invoice-number` / `original-invoice-date` send the matched original's values (`original_document_id_export`, `original_date_issue_export`).
- Each line, and the fallback line of a document without line items, sends `adjustment-type` (`item_credit_type` / `credit_type`) when set, and `contract: {"id": …}` when the document is contract-backed — so Coupa defaults the line coding from the contract. The header still sends the contract too.
- Line-level mapping only: a tax line with a tax code sends the code's own percentage as `rate` (`item.item_tax_code_rate_match | default(item.item_rate_calculated, true)`; the fallback line of a document without line items `field.tax_code_rate_match | default(field.tax_rate_calculated, true)`). The `true` matters: without it Jinja's `default` replaces only an undefined value, so an empty rate match would send `"rate": ""`. A line without a code sends `item_rate_calculated` (the fallback line `tax_rate_calculated`) as before. Coupa keeps no rate when none is sent, and a VAT code refuses any other rate.

**[3.1.0] What changed in both mappings** (each key only when its field is non-empty):
- `invoice-from-address` / `ship-from-address` — the address JSON of `invoice_from_address_json` / `ship_from_address_json`, inserted as JSON, not quoted (3.5).
- `delivery-number` from `delivery_number` (3.1).
- `period-start-date` / `period-end-date` on the header, on the fallback line and on each line, next to the existing `start-date` / `end-date` (3.12).
- Unchanged template, changed values: `type`, `price`, `quantity` and `adjustment-type` follow the 3.1.0 line-type and sign formulas (3.13, 12) — a line of a document that is not PO-backed goes out as an `InvoiceAmountLine` with its net as the price and an empty `quantity`; the template still sends its `uom`.

### 7.4 Header Level Template Differences

- `line-level-taxation: false`
- Tax at header level: `"tax-lines": [{"amount": tax_amount}]` (no tax-code)
- Charges as separate fields: `"shipping-amount"`, `"handling-amount"`, `"misc-amount"` (no `invoice-charges`)
- No per-line tax-lines
- **[3.0.0]** sends `notes_manual` as `supplier-note` when set, as the line-level mapping does; up to v2.3.0 the header-level mapping did not send the notes
- **[3.1.0]** gets the same new keys as the line-level mapping, but the header-level schemas (template and US) have no `delivery_number` or address JSON fields, so of those only `period-start-date` / `period-end-date` are ever sent from them

### 7.5 OAuth Configuration

All export API calls use OAuth 2.0 client credentials:
- Token URL: `{coupa_api_base_url}oauth2/token`
- Client ID: from `oauth_client_id` formula field
- Client Secret: from hook secret `client_secret`
- Scopes: `core.invoice.create core.invoice.read core.invoice.write`

Declare `client_secret` in the export hook's `secrets_schema` so the Secrets editor
prefills the key as `__change_me__` — and use the **open string-map shape**, because the
Request Processor caches the OAuth token into hook secrets at runtime (a closed
`"additionalProperties": false` schema would reject that write):

```json
"secrets_schema": {
  "type": "object",
  "properties": {
    "client_secret": { "type": "string", "minLength": 1, "description": "Coupa OAuth client secret" }
  },
  "additionalProperties": { "type": "string" }
}
```

The shipped hooks declare `client_secret` without `minLength`; the schema above is the recommended form.

### 7.6 Handle Coupa Responses (Serverless Function)

The final step parses the API responses and shows errors/warnings to the user. **[1.x]** it reads the `api{1..4}_response_body` schema fields; **[2.0]** it reads `document_relations` — keys `draft_creation_response`, `image_scan_response`, `rossum_url_response`, `email_attachment_response`, `xml_attachment_response`, `submission_response` — but up to v2.3.0 never the stage-4 results, so attachment failures are invisible, and a submit skipped because stage 3 failed shows no message. Up to v2.3.0 the error handling is the same in both:

```python
def handle_api_response(x, status_code, response_body, message, is_error):
    if int(status_code) < 400: return
    # Parse Coupa error JSON: {"errors": {"field": ["message1", "message2"]}}
    # Show as error (API 1 - blocks export) or warning (API 2-4)
```

- **API 1 failure** (Create Draft): Shows **error** — document moves to Failed Export
- **API 2-4 failure**: Shows **warning** — document moves to Exported but with visible warnings

**[3.0.0] Rewritten.** Up to v2.3.0 the hook itself failed on a submission refused with its messages nested in a list (`unhashable type: 'dict'`, Coupa's answer when *validate invoice API fields* is on), so an invoice Coupa had created ended as a failed export. 3.0.0:
- reads every response shape Coupa's API produces — errors keyed by field or wrapped in `request` (also nested), OAuth errors (`error` + `error_description`), detailed errors, `{"errors": [...]}`, plain-text or HTML pages (unhandled errors, gateways) and empty bodies (401/403) — and never raises: an exception would turn an invoice that already exists into a failed export;
- checks every stage, the stage-4 email (`attachments_status_code`) and XML attachments included (the XML call stores no status code, so its body decides: a created object with an `id` is success), and the submission only when stage 3 succeeded and `sf_submit_for_approval == "Yes"`;
- shows **one** message per export, a line per failed Coupa call — an error only when the invoice could not be created, otherwise a warning — because the document list shows only the first message;
- treats the submission's "The invoice is '…' and can not be approved" as a warning only when the invoice stayed where it was (e.g. Draft); no message when it moved on (Pending Approval, Pending Receipt, On Hold, …);
- without a Coupa message, says from the status code what went wrong (authentication, permission, validation, Coupa unavailable, …), with the first line of a plain-text answer.

---

## 8. E-invoicing [2.0]

For the other ways e-invoices can enter Rossum (the B2Brouter E-Invoicing extension, the hosted upload import, plain SFI), see `einvoicing-reference` → [Choosing a route](../einvoicing-reference/reference.md#0-choosing-a-route).

### 8.1 Why e-invoices are different

In the classic CIB flow a document arrives as a PDF, Rossum's AI extracts the values, and extraction confidence drives automation. With an e-invoice the data is already structured — there is nothing to extract. What the integration still has to provide is everything *around* extraction: validation against Coupa master data, enrichment, the human review step when something does not reconcile, and the export.

CIB therefore treats an e-invoice as a document whose captured values are populated by a **mapping** instead of by the engine, and then runs it through the same business logic as any other AP document. Some fields populated from XML carry `score_threshold: 0`, so confidence never blocks automation for them; most do not (see 1.3). They stay captured fields, so a user can still correct them against the rendered document and the engine can be trained on them.

### 8.2 Direction of the integration

E-invoices do **not** reach Rossum from the network. Coupa receives them and hands them over:

1. Coupa receives the e-invoice and creates an *invoice enrichable document* record.
2. Coupa uploads the XML (and any rendered PDF) to the Rossum **E-invoicing Inbox** queue.
3. Rossum maps the XML into the schema, determines the source country, and routes to the country queue.
4. The country queue runs the full CIB logic — matching, validation, enrichment, review.
5. The export pipeline creates the invoice in Coupa and, where warranted, submits it.
6. Throughout, Rossum reports annotation status back onto the Coupa record.

The **Coupa upload record, not the Rossum annotation, is the anchor**. Its id is stored on the annotation in the hidden `upload_id` field, and that is what the status sync writes against.

### 8.3 Ingestion — the Coupa E-Invoicing extension

Hook `Coupa E-Invoicing` (1170832), a webhook on `upload.created` bound to the Inbox queue only. It holds one configuration per supported national format under `settings.configurations`. Each has:

- a **`trigger_condition`** — an XPath `selector` evaluated against the uploaded XML plus `file_type: xml`. Configurations are evaluated **in order and the first match wins**.
- a **`fields`** list — for every schema field, one or more XPath `selectors`. The first selector returning a value wins, so a configuration can express fallbacks (the Polish `P_2A` invoice number falling back to `P_2`).

Beyond plain node selection a field mapping can concatenate and normalise (multi-line addresses folded into one `sender_address`), aggregate with XPath functions (`sum()` over the numbered Polish `P_13_*` / `P_14_*` elements), translate a code list through a `mapping` table (KSeF `RodzajFaktury`: `KOR`, `KOR_ROZ`, `KOR_ZAL` → `credit_note`; `VAT`, `ROZ`, `UPR`, `ZAL` → `tax_invoice`; plus a `__default__` entry), or assign a literal — which is how `source_country` is set.

**Currency is not a code list.** v2.0.x mapped `currency` through a 17-entry table with `__default__: other` — and `other` is not among the schema's 58 currency options. Every configuration in v2.1.0 instead lower-cases the ISO code in XPath (`translate(normalize-space(…), 'ABC…Z', 'abc…z')`), so any code the schema lists arrives as a valid option. A code the schema does not list still produces no valid value; the fix is a schema option, not a mapping entry.

**Fallbacks are increasingly written as one expression.** Since v2.1.0 several fields that had one selector per variant (`/Invoice/…`, then `/CreditNote/…`) use a single union selector (`/*[local-name()='Invoice' or local-name()='CreditNote']/…`) or a `concat(A, substring(B, 1, string-length(B) * (A='')))` idiom that yields B only when A is empty. Read the whole expression before concluding a field has no fallback.

`skip_non_existing_schema_ids: true` means fields the target schema lacks are skipped rather than failing the import, so one configuration can serve queues with slightly different schemas.

### 8.4 Format coverage

Six configurations on v2.0.x, eight from v2.1.0, nine from v2.2.0 (**[3.0.0]** still nine, same field counts — the US queue has no e-invoice format), **[3.1.0]** thirteen, in the evaluation order of v3.1.0: the four new UBL configurations sit between RO-CIUS and the Peppol ones, so up to v3.0.0 FR UBL was #3, BE #4, DE UBL #5, CII DE #6, CII FR #7, FatturaPA #8 and CFDI #9. The buyer-country tests in the table are those of v2.0.1–v2.2.x; **[2.3.0]** replaced them, see below the table.

| # | Format | Root element | Buyer-country test | `source_country` | Fields v2.2.0–v3.0.0 | Fields **[3.1.0]** |
|---|---|---|---|---|---|---|
| 1 | KSeF FA(3) — Polish National e-Invoice System | `Faktura` | — (format is country-specific) | `PL` | 32 | 35 |
| 2 **[2.2.0]** | UBL 2.1 / RO-CIUS (ANAF e-Factura) | `Invoice` or `CreditNote` | `CustomizationID` contains `CIUS-RO`, or `IdentificationCode = RO` | `RO` | 31 | 36 |
| 3 **[3.1.0]** | UBL 2.1 / SRBDT (SEF e-Faktura) — Serbia | `Invoice` or `CreditNote` | the four signals below; postal `IdentificationCode = RS` last | `RS` | — | 36 |
| 4 **[3.1.0]** | UBL 2.1 / EHF 3.0 (Peppol BIS Billing 3.0) — Norway | `Invoice` or `CreditNote` | as RS, with `NO` | `NO` | — | 36 |
| 5 **[3.1.0]** | UBL 2.1 / OIOUBL 2.1, OIOUBL 3, Peppol BIS 3.0 — Denmark | `Invoice` or `CreditNote` | as RS, with `DK` | `DK` | — | 36 |
| 6 **[3.1.0]** | UBL 2.1 / PINT AE — United Arab Emirates | `Invoice` or `CreditNote` | as RS, with `AE` | `AE` | — | 36 |
| 7 | UBL 2.1 / Peppol BIS 3.0 | `Invoice` or `CreditNote` | `IdentificationCode = FR` | `FR` | 36 | 41 |
| 8 | UBL 2.1 / Peppol BIS 3.0 | `Invoice` or `CreditNote` | `IdentificationCode = BE` | `BE` | 32 | 37 |
| 9 | UBL 2.1 / Peppol BIS 3.0 | `Invoice` or `CreditNote` | `IdentificationCode = DE` | `DE` | 32 | 38 |
| 10 | UN/CEFACT CII — X-Rechnung, ZUGFeRD | `CrossIndustryInvoice` | `CountryID = DE` | `DE` | 30 | 34 |
| 11 | UN/CEFACT CII — Factur-X | `CrossIndustryInvoice` | `CountryID = FR` | `FR` | 35 | 40 |
| 12 **[2.1.0]** | FatturaPA v1.2 — Italy (SDI) | `FatturaElettronica` | — (format is country-specific) | `IT` | 29 | 30 |
| 13 **[2.1.0]** | CFDI 4.0 — Mexico (SAT) | `Comprobante` in namespace `http://www.sat.gob.mx/cfd/4` with `@TipoDeComprobante` `I` or `E` | — (format is country-specific) | `MX` | 29 | 29 |

The v2.2.0–v3.0.0 field counts are those of v3.0.0, checked against the release tree; RO-CIUS has existed only since v2.2.0. **[3.1.0]** the existing configurations gained, where the format carries them: `sp_date_start` / `sp_date_end` (all but FatturaPA and CFDI), `invoice_from_address_json` (all but CFDI), `ship_from_address_json` (the UBL ones and CII France), `delivery_number` (the UBL and CII ones), and on Germany UBL `terms` (from `PaymentTerms/Note`). CFDI is unchanged.

The same syntax serves several markets, so the configurations are separated by the buyer's country code — `cac:AccountingCustomerParty/…/cac:Country/cbc:IdentificationCode` for UBL, `BuyerTradeParty/PostalTradeAddress/CountryID` for CII. There is deliberately **no catch-all**: a document whose buyer country is none of the UBL/CII countries (BE, DE, FR; + RO from v2.2.0; + RS, NO, DK, AE from v3.1.0) matches nothing and stays in the Inbox unmapped, rather than being silently attributed to a country it did not come from.

**[2.3.0] Buyer-country resolution.** From v2.3.0 every UBL (BE, DE, FR, RO; **[3.1.0]** + RS, NO, DK, AE) and CII (DE, FR) configuration takes the buyer's country from the **first** of these signals present on the document:

1. **The format ID**: `cbc:CustomizationID` in UBL, `GuidelineSpecifiedDocumentContextParameter/ID` in CII. `xrechnung` → DE, `CIUS-RO` → RO; **[3.1.0]** `mfin.gov.rs` (SEF) → RS, `OIOUBL-2` / `oioubl.dk` → DK, `@ae-` (PINT AE billing and self-billing) → AE. Norway has none: EHF 3.0 uses the Peppol BIS profile. A document carrying one of these IDs is decided here.
2. **The buyer's electronic address scheme**: UBL `AccountingCustomerParty/Party/EndpointID/@schemeID`, CII `BuyerTradeParty/URIUniversalCommunication/URIID/@schemeID`. `0204`, `9930` → DE; `0009`, `0002`, `0225`, `9957` → FR; `0208`, `9925` → BE; `9947` → RO; **[3.1.0]** `9948` → RS; `0192` → NO; `0184` (CVR), `0198` (SE number), `0096` (P number) → DK; `0235` (UAE TIN) → AE.
3. **The buyer's VAT ID prefix**: the `CompanyID` of the `VAT` `PartyTaxScheme` in UBL, `SpecifiedTaxRegistration/ID[@schemeID='VA']` in CII. `DE`, `FR`, `BE`, `RO`; **[3.1.0]** `RS`, `NO`, `DK`, and for AE a UAE TRN, which has no country prefix (15 digits, starting with `1` and ending with `03`).
4. **The postal country**: the v2.0.1–v2.2.x test.

A later signal counts only when no earlier one is present with a recognised value, so an endpoint in a known scheme decides even when the postal country disagrees. When a country queue receives an e-invoice you did not expect, read the four signals in this order. **[3.1.0]** every UBL and CII trigger lists the new countries' signals too, so that an earlier signal of RS, NO, DK or AE stops the older configurations from matching on a later one: a UBL invoice with one of them goes to the new country's queue, not by its buyer's postal country. **CII is different, and this changes behaviour from v3.0.0:** there is no CII configuration for RS, NO, DK or AE, so a CII invoice whose strongest signal belongs to one of them now matches nothing and stays unmapped in the Inbox. On v3.0.0 the CII triggers did not know those signals, so the invoice fell through to the postal country and routed to DE or FR — for example a German-address CII invoice whose buyer endpoint uses scheme `0184` (Danish CVR), which v3.1.0 leaves in the Inbox (2.5).

Field counts are top-level `fields` entries; the two repeating groups (`line_items`, `line_item_charges`) count as one each. **[2.1.0]** every configuration also gained `item_po_line_number` inside `line_items`.

**[3.0.0] UBL credit notes.** In the four UBL configurations (RO, FR, BE, DE; **[3.1.0]** and the RS, NO, DK and AE ones) a document with a `CreditNote` root is always a credit note: `document_type` maps `concat(Invoice/InvoiceTypeCode, '381' if the root is CreditNote)` through the code table. Up to v2.3.0 a `CreditNote` root was a credit note only with type code 81, 83, 381, 396 or 532, and any other code made it a `tax_invoice`. An `Invoice` root is mapped by its `InvoiceTypeCode` as before.

**[2.1.0] What the two national formats need you to know:**

- **FatturaPA** — only `FatturaElettronicaBody[1]` is read, so a batch file with several invoice bodies yields one annotation for the first. `TD04`/`TD08` map to `credit_note`. The line PO number and PO line number come from `DatiGenerali/DatiOrdineAcquisto`, looked up by `RiferimentoNumeroLinea = NumeroLinea` with **one selector per line number, 1–100** (**[3.0.0]** 1–500), plus a fallback when the file has a single order reference without line references. **[3.0.0]** the reference without line numbers, which FatturaPA applies to every line no other reference names, is used for those lines also next to line-level references; up to v2.3.0 it was used only when it was the document's only reference, so such lines got no PO and fell back to the header PO — the first reference, a wrong PO and no PO-line match. With several references without line numbers the fallback matches none, so the lines no line-level reference names get no line PO from the file and fall back to the header PO, the document's first `DatiOrdineAcquisto`. `split_payment_mechanism` is `t` when any `DatiRiepilogo` has `EsigibilitaIVA = 'S'`. `item_tax` is computed as `round(PrezzoTotale * AliquotaIVA) div 100` because FatturaPA states VAT per summary, not per line. *Natura* codes drive `item_tax_exempt` (N3*, N4), `item_tax_reverse_charge` (N6*), `item_tax_out_of_scope` (N1, N2*) and a `code - text` `item_tax_description`. The *cassa previdenziale* (`DatiCassaPrevidenziale`, amount > 0) becomes a charge line of type `InvoiceShippingCharge`.
- **CFDI 4.0** — the namespace test excludes CFDI 3.3, and the `TipoDeComprobante` test excludes payment (`P`), transfer (`T`) and payroll (`N`) receipts; all of them stay in the Inbox unmapped. `document_id` is the SAT stamp UUID (`TimbreFiscalDigital/@UUID`), not series + folio. `document_type` is `credit_note` for type `E` or a `CfdiRelacionados/@TipoRelacion` of `01`/`03`, built as an intermediate `x`/`xc` string that a `mapping` translates. Addresses are postal codes (`LugarExpedicion`, `DomicilioFiscalReceptor`). `recipient_tax_id` skips the generic foreign RFC `XEXX010101000` and falls back to `NumRegIdTrib`. `@Descuento` becomes one negated `InvoiceMiscCharge` charge line with tax 0; **[3.0.0]** `amount_total_base` is therefore `SubTotal − Descuento` (up to v2.3.0 `SubTotal`, which is before the discount, so a CFDI with a discount got `Total Amount Not Equal to Without Tax + Tax`). `amount_total_tax` is `TotalImpuestosTrasladados` only — withholdings are not mapped. **There is no header `order_id`**: line PO numbers come only from a trading-partner addenda (`Addenda/AddendaLineas/AddendaLinea[@NoIdentificacion = Concepto/@NoIdentificacion]`, attributes `NumeroDeDocumentoDeLaOrdenDeCompra` / `NumeroLineaOrden`), one selector per line position 1–100. An invoice without that addenda reaches the MX queue with no PO number.
- **[2.3.0] CFDI `credit_reason`**: `TipoRelacion` `03` (*devolución*) → "Credit note for returned goods", `01` → "Credit note for related documents". v2.1.0–v2.2.x had the two codes swapped, and labelled the second one "discounts/rebates/bonuses".
- **[2.2.0] RO-CIUS** — UBL with Romanian specifics. `notes_manual` is composed in Romanian from the `InvoiceTypeCode` (380 *Factura*, 381 *Nota de creditare*, 383, 384, 386, 389, 751), the PO reference (`OrderReference/ID`, else `PaymentMeans/PaymentID`), the contract and tender references (`ContractDocumentReference`, `OriginatorDocumentReference`), the notes, the payment terms, the supplier contact and the payment means. The Belgian configuration builds `notes_manual` the same way in Dutch, French and German. Each line's `item_tax_description` joins `TaxExemptionReason` with a Romanian text per VAT category (`AE`, `E`, `Z`, `G`, `O`, `K`, `L`, `M`). `order_id` also falls back to `PaymentMeans/PaymentID`, `invoice_rounding_amount` is set only when `PayableRoundingAmount` is non-zero, and the tax ids are stripped of spaces. Unlike BE, it does not map `type_of_receipt`.
- **[3.1.0] SRBDT (Serbia, SEF e-Faktura)** — aligned with Coupa's RS mapping: Serbian document type labels and tax category texts, the supplier note as Coupa writes it, the date of supply from `TaxPointDate` (else the delivery date), the line description from the item name and description, the line service period from the line's `InvoicePeriod`. The PO number is read as Coupa reads it: from `OrderReference`, else from `PaymentMeans/PaymentID`, which also goes to `payment_order_reference`.
- **[3.1.0] EHF 3.0 (Norway)** — aligned with Coupa's NO mapping: English document type labels, the supplier note as Coupa writes it; the supplier's tax number as Coupa forms it (a Norwegian VAT number without the `NO` prefix and with `MVA`, else the organisation number with `MVA`), the buyer's from its organisation number (else its VAT number, the same way); zero-rated lines (category `Z`) are tax exempt; the tax description is the exemption reason followed by the category text; the date of supply from the delivery date only; the original invoice of a credit note only for the credit-note type codes.
- **[3.1.0] Denmark** — one configuration for the three formats Danish suppliers send (OIOUBL 2.1, OIOUBL 3, Peppol BIS 3.0), aligned with Coupa's DK mapping: Danish document type labels, the supplier note as Coupa writes it; the supplier's tax number without spaces, the buyer's from its CVR number (else its VAT or legal-entity number); the requester from the buyer reference; the FIK payment reference (payment means 93) as Coupa forms it; the original invoice of a credit note only for the credit-note type codes. Where Coupa reads only one format's way, CIB reads all three: the line tax rate from the line's tax category or its line tax total; the OIOUBL 2.1 tax categories (`StandardRated`, `ZeroRated`, `ReverseCharge`) as well as the EN 16931 ones (zero-rated and exempt lines are tax exempt); the due date from the payment means when there is no `DueDate`; and the OIOUBL 2.1 net amount as the total less the tax, because OIOUBL 2.1's `TaxExclusiveAmount` is the tax amount.
- **[3.1.0] PINT AE (United Arab Emirates)** — Peppol PINT, UAE specialisation, aligned with Coupa's AE mapping: English document type labels, the supplier note as Coupa writes it (with the tax exemption reason codes), the date of supply from the tax point date, the credit reason from the discrepancy response's description or reason code, the line tax from the line's VAT amount (`ItemPriceExtension`), the line tax category from the line's tax subtotal or its item, only category `E` tax exempt, and the line service period. Where Coupa's mapping does not fit PINT AE, CIB follows PINT AE: the tax total and the line VAT only in the invoice's currency (an invoice not in AED also states its tax in AED), the original invoice of every credit note (self-billing ones included), labels for the PINT AE document types Coupa does not know (480, 389, 261), and the item description added to the line description only when it differs from the name. The address JSON fields carry the state.
- **[3.1.0] Fixes in the existing configurations.** The due date of UBL credit notes (and of invoices without `DueDate`) comes from `PaymentMeans/PaymentDueDate`. RO and Germany UBL read the date of supply from `TaxPointDate` first, then `ActualDeliveryDate`, as Coupa does. The CII line unit price (Germany, France) is the line total divided by the billed quantity — up to v3.0.0 Germany subtracted line allowances twice and France ignored them. The supplier note is on one line (RO, RS, AE, France UBL and CII, Germany UBL), Germany UBL maps the payment terms from `PaymentTerms/Note`, and `sender_address` / `recipient_address` read "street, postal code city[, state], country code" (3.4, 3.5).
- **Lines past 100** get no line-level PO number from FatturaPA or CFDI: their per-line lookups are unrolled to 100 selectors. **[3.0.0]** FatturaPA goes to 500 (XPath 1.0 needs one selector per line number); CFDI stays at 100. Check the KSeF configuration's line selectors before assuming the same limit applies there.

> **v2.0.0 shipped the CII / Factur-X (France) configuration without its country test.** The selector was a bare `/*[local-name()='CrossIndustryInvoice']`, making it a catch-all evaluated after the German one, so in an organisation deployed from v2.0.0 **any CII invoice not identified as German is labelled `FR`**, routed to the French queue, and validated against French expectations. Fixed in **v2.0.1**. Check this selector first when a CII invoice turns up in the wrong country queue, and treat it as a known defect of any org still on v2.0.0.

### 8.5 The E-invoicing Inbox queue

All e-invoices land in the single **E-invoicing Inbox** (2860788) before reaching a country queue. It is a triage queue, not a processing queue: its schema is an 86-field subset of the 260-field line-level schema (**[2.1.0]** 96 of 261: + the 9-node `cfdi_section` and `item_po_line_number`; **[3.0.0]** still 96, of a 260-node line-level schema again after the 3.0.0 removals and additions; **[3.1.0]** 99 of 263, with `delivery_number` and the two address JSON fields) — the header, supplier, customer, amounts, charges and line-item fields the mappings populate, and nothing else. No matching fields, no `recipient_search` / `sender_search`, no EPD section, no export pipeline, and no MDH hook bound to it. It has only three formula fields — the charge tax ones and `oauth_client_id`, whose client id is hard-coded.

The Inbox exists so that one upload target serves every country (keeping the Coupa side simple), the source country is determined from the document rather than the upload target, and a document in an unexpected format is visible in one place instead of failing silently.

**[2.1.0]** `source_country` is `required: true` on the Inbox, so a file that no configuration matched cannot be confirmed — and therefore cannot be routed — until someone sets a country; `currency`, `charge_type` and `charge_amount` are no longer required there. The CFDI fields are hidden on the Inbox and visible on the MX queue.

It is the only queue with `automation_level: always`. In production the Inbox is expected to confirm automatically, because every value in it comes from the mapping and no rule blocks it.

### 8.6 Routing to the country queues

Four rules on the Inbox (six on v2.1.0, seven from v2.2.0; **[3.0.0]** unchanged — no rule routes to the US queue; **[3.1.0]** eleven), each firing on `annotation_confirmed`:

| Rule | Condition | Target |
|---|---|---|
| Move to BE queue | `field.source_country == 'BE'` | AP Documents - BE |
| Move to PL queue | `field.source_country == 'PL'` | AP Documents - PL |
| Move to FR queue | `field.source_country == 'FR'` | AP Documents - FR |
| Move to DE queue | `field.source_country == 'DE'` | AP Documents - DE |
| Move to IT queue **[2.1.0]** | `field.source_country == 'IT'` | AP Documents - IT |
| Move to MX queue **[2.1.0]** | `field.source_country == 'MX'` | AP Documents - MX |
| Move to RO queue **[2.2.0]** | `field.source_country == 'RO'` | AP Documents - RO |
| Move to RS queue **[3.1.0]** | `field.source_country == 'RS'` | AP Documents - RS |
| Move to NO queue **[3.1.0]** | `field.source_country == 'NO'` | AP Documents - NO |
| Move to DK queue **[3.1.0]** | `field.source_country == 'DK'` | AP Documents - DK |
| Move to AE queue **[3.1.0]** | `field.source_country == 'AE'` | AP Documents - AE |

All of them use `change_queue` with `reimport: true`. Re-import is required because the country schema is far richer than the Inbox schema: on arrival the document is processed from the beginning — values carried over from the Inbox are kept, formula fields are evaluated, and matching against Coupa master data runs for the first time.

> Routing happens **on confirmation**, so in the worst case a user sees an e-invoice twice — once in the Inbox, once in the country queue. If documents pile up in the Inbox, check its automation settings before assuming a mapping problem.

### 8.7 Country schemas

Each country queue has its own schema, derived from the line-level baseline schema (260 nodes up to v3.0.0, **[3.1.0]** 263). All of them **add** the hidden `upload_id` and **drop** `source_country` — that field exists only to drive the routing rule, and has done its job by the time the document arrives.

| Queue | Fields v2.0.x | Fields v2.1.0 | Fields v2.2.x–v2.3.0 | Fields v3.0.0 | Fields v3.1.0 | Relative to the line-level baseline |
|---|---|---|---|---|---|---|
| AP Documents - FR | 256 | 257 | 257 | 256 | 259 | + `upload_id`; − `source_country`, `invoice_misc_charge`, `invoice_shipping_charge`, `payment_order_number`, `split_payment_mechanism`. Keeps the Peppol `sender`/`recipient_electronic_address` and `…_party_identifier` fields, which Peppol uses for routing and French compliance requires be retained. |
| AP Documents - PL | 262 | 263 | 263 | 262 | 265 | + `upload_id` and a 5-field `ksef_section` (`ksef_offline_invoice`, `barcode_qrcode`, `barcode_qrcode_item`, `transaction_id`, `transaction_date`) — 7 nodes with `upload_id` and the section itself; − `source_country` and the four Peppol party fields. Keeps `split_payment_mechanism`, which Poland needs. `type_of_receipt` becomes an enum (VAT, KOR, ZAL, ROZ, UPR, KOR_ZAL, KOR_ROZ), both mismatch tags are hidden, and the new XML fields have `can_export: true`. |
| AP Documents - BE | 252 | 253 | 253 | 252 | 255 | + `upload_id`; − `source_country`, the four Peppol party fields, `invoice_misc_charge`, `invoice_shipping_charge`, `payment_order_number`, `split_payment_mechanism`. |
| AP Documents - DE | 252 | 253 | 253 | 252 | 255 | identical delta to BE. |
| AP Documents - IT **[2.1.0]** | — | 254 | 254 | 253 | 256 | the BE/DE delta, but **keeps** `split_payment_mechanism` (Italian *scissione dei pagamenti*). |
| AP Documents - MX **[2.1.0]** | — | 264 | 262 | 261 | 264 | the BE/DE delta, plus a `cfdi_section` holding the eight CFDI fields (3.15). v2.1.0 also carried a hidden `barcode_qrcode` multivalue with `barcode_qrcode_item`, the KSeF barcode field. Nothing populated it on MX, because `Get Barcodes - KSeF PL (CIB)` is bound to PL only, and **[2.2.0]** removed it. |
| AP Documents - RO **[2.2.0]** | — | — | 253 | 252 | 255 | identical delta to BE and DE. |
| AP Documents - RS **[3.1.0]** | — | — | — | — | 255 | identical delta to BE, DE and RO (the schema is RO's apart from `country_code`). |
| AP Documents - NO **[3.1.0]** | — | — | — | — | 255 | as RS. |
| AP Documents - DK **[3.1.0]** | — | — | — | — | 255 | as RS. |
| AP Documents - AE **[3.1.0]** | — | — | — | — | 255 | as RS. |

The v2.1.0 column differs by one from v2.0.x for the older countries because **[2.1.0]** adds `item_po_line_number` to every schema; the baseline line-level schema goes from 260 to 261. The v3.0.0 column is one lower again because **[3.0.0]** removed 34 nodes from every line-level schema and added 33 (section 3): the baseline line-level schema goes from 261 to 260, and the deltas in the last column are unchanged. The v3.1.0 column is three higher than v3.0.0 because **[3.1.0]** added `delivery_number`, `invoice_from_address_json` and `ship_from_address_json` to the line-level template and every e-invoicing country schema (the template goes from 260 to 263); the deltas are unchanged. The **[3.0.0]** US schema is not in this table: it is the 228-node header-level schema, unchanged (`country_code` `''`, no `upload_id`), also in 3.1.0.

All of them also set `country_code` to a constant (`'BE'` / `'PL'` / `'FR'` / `'DE'`, **[2.1.0]** `'IT'` / `'MX'`, **[2.2.0]** `'RO'`, **[3.1.0]** `'RS'` / `'NO'` / `'DK'` / `'AE'`; `''` on the baseline schemas) and hide `quantity_export` and `price_export`.

Everything else — every formula, every matching field, every export field — is the baseline schema. That is what makes a country queue a full AP queue and lets PDFs for that country be sent straight to it.

### 8.8 Status synchronisation back to Coupa

Coupa owns the invoice record from the moment it receives the e-invoice, so it has to be told what happened in Rossum. Two `function` hooks (python3.12) do this on `annotation_status.changed`, issuing a `PUT` against `api/invoice_enrichable_documents/{upload_id}`:

- `Coupa E-Invoicing Status Sync (CIB)` (1309898) — bound to every e-invoicing country queue (four; six on v2.1.0, seven from v2.2.0; **[3.0.0]** not the US queue; **[3.1.0]** eleven).
- `Coupa E-Invoicing Status Sync - Inbox (CIB)` (1309899) — bound to the Inbox.

| Rossum status | Coupa `external_status` | Also sets `status: not_completed` |
|---|---|---|
| `to_review` | `reviewing` | no |
| `postponed` | `postponed` | no |
| `exported` | `exported` (with the Coupa invoice id) | no |
| `rejected` | `rejected` | yes |
| `deleted` | `deleted` | yes |
| `failed_export` | `export failed` | yes |
| `failed_import` | `import failed` | yes |

The Inbox instance uses the same map **without** `exported` and `rejected`, because documents leave the Inbox by routing rather than by export. Its Coupa base URL is hard-coded in `settings.coupa_base_url`; its OAuth client id comes from the Inbox schema's hidden `oauth_client_id` formula field, and its `settings` carry no `client_id`.

The hooks cache their Coupa token in the hook secret `coupa_auth_token`, and treat a 404 on an already closed enrichable document as a warning.

**Annotations without an `upload_id` are skipped** — they did not arrive through a Coupa upload, so there is no Coupa record to update. This is what lets PDFs and e-invoices share a country queue.

The Coupa base URL and OAuth client id are read from the `coupa_api_base_url` and `oauth_client_id` schema fields when the queue's schema has them, falling back to the extension settings otherwise — the same resolution the export pipeline uses, keeping the queue the single source of truth for its Coupa instance.

### 8.9 Country-specific handling

**Poland — KSeF.** Two mechanics no other supported market needs, which is why the Polish schema carries a dedicated KSeF section:
- *Offline invoices.* An invoice issued while the issuer was offline carries no KSeF number yet. The `KSeF Offline Invoice (PL)` rule raises a blocking error while `ksef_offline_invoice` is true, so the document cannot be confirmed until a KSeF ID is assigned and the document updated.
- *Verification codes.* `Get Barcodes - KSeF PL (CIB)` (1157629) runs on `annotation_content.initialize` — bound to the PL queue alone — and populates the QR/barcode values the Polish rules require.

**Germany.** Served by two configurations because both syntaxes are in real use: UBL (X-Rechnung) and CII (X-Rechnung CII profile, ZUGFeRD). Both map into the same German schema and queue.

**France.** Served by UBL (Peppol BIS 3.0) and CII (Factur-X). The French schema additionally retains the electronic address and party identifier fields for both trading parties.

**Belgium.** UBL only.

**[2.1.0] Italy.** FatturaPA only. The Italian schema keeps `split_payment_mechanism`, set from VAT chargeability `S` and exported as `split-payment-mechanism`; the *Natura* codes feed the four line tax indicator fields. No Italy-specific rule or hook.

**[2.1.0] Mexico.** CFDI 4.0 income and expense receipts only. The `cfdi_section` holds the SAT receipt attributes, exported to Coupa when set. The invoice number is the SAT UUID, and `document_id_manual` copies it (36 characters, inside the 40-character cap) — so `Duplicate Handling (CIB)` compares UUIDs, and the export sends the UUID as Coupa's `invoice-number`, not series + folio. A customer who wants series + folio in Coupa needs a changed `document_id_manual` formula on the MX schema. No Mexico-specific rule or hook.

**[2.2.0] Romania.** RO-CIUS (ANAF e-Factura, UBL) only. Its configuration is evaluated before the Peppol ones, so a `CIUS-RO` document never reaches them. The schema is identical to BE and DE apart from `country_code`. No Romania-specific rule or hook.

**[3.1.0] Serbia, Norway, Denmark, United Arab Emirates.** One UBL configuration each (8.4) — SRBDT (SEF e-Faktura), EHF 3.0, the OIOUBL 2.1 / OIOUBL 3 / Peppol BIS 3.0 trio and PINT AE — evaluated after RO-CIUS and before the Peppol ones, each aligned with Coupa's mapping for that country. The schemas are identical to RO's apart from `country_code`. No country-specific rule or hook.

**[3.0.0] United States.** No e-invoice format: the US queue is a header-level taxation queue for PDFs and other documents received by email or upload (1.2), outside the e-invoicing flow.

### 8.10 Export

E-invoices are exported by the same pipeline as any other CIB document, including the submit stage. Whether a given document is submitted or left as a draft is decided by the CIB submission logic on the document itself, not by which country queue it sits in.

The E-invoicing Inbox has no export pipeline at all — documents leave it by routing, and the country queue does the exporting.

---

## 9. Serverless Functions

### 9.1 Memorization Hooks

Three memorization hooks save user selections to Data Storage for future recall:

IDs differ by baseline: **[1.x]** 693315 / 693316 / 747526; **[2.0]** 1123404 / 1123405 / 1123407. Collections and behaviour are the same.

**Supplier Memorization** (hook 693315 / 1123404):
- Events: `annotation_status.changed`; acts only when the annotation becomes confirmed or exported. `skip_automated_annotations: true`, so **automated documents are never memorized**, and `skip_record_insert` skips rows with an empty name and address
- Collection: `_supplier_memorization_test`
- Saves: `sender_name`, `sender_address` → `sender_match`
- Natural key: `sender_name` + `sender_address` (first record wins for `sender_match`)

**Customer Memorization** (hook 693316 / 1123405):
- Same code as supplier, different settings
- Collection: `_customer_memorization_test`
- Saves: `recipient_name`, `recipient_address` → `recipient_match`

**Tax Coding Memorization** (hook 747526 / 1123407):
- Collection: `_tax_code_memorization`
- Saves: `sender_match`, `recipient_match`, `item_description`, `description_export`, `tax_code_match`, `item_tax_code_match`
- Uses `unwind` on `line_item` — creates separate records per line item
- Same event and `skip_automated_annotations: true`; `skip_record_insert` skips rows with an empty description or an empty supplier and customer (**[3.0.0]** and rows where neither the line nor the header has a tax code — up to v2.3.0 every confirmed line was stored). Header and line memories share the one collection
- Natural key: `recipient_match` + `sender_match` + `line_item.item_description` + `description_export`

**[3.0.0] Current *Write Data to Mongo* code and settings format.** The three hooks run the current code of the Store template *Write Data to Mongo*, whose settings format changed:

| Up to v2.3.0 | v3.0.0 |
|---|---|
| `datapoints_to_save: ["sender_name", …]` | `datapoints_to_save: [{"schema_id": "sender_name", "is_natural_key": true}, …]` |
| `unique_natural_key: [...]` | `is_natural_key: true` on the fields |
| `keep_first_record: ["sender_match"]` | `is_primary_key: true` on the field |
| `skip_record_insert: [{"sender_name": "", "sender_address": ""}]` | a list of rule groups, `[[{"schema_id": "sender_name", "operator": "$eq", "value": ""}, …]]` |

The collections and record shapes are unchanged. Behaviour changes: a supplier or customer already memorized with another match is **replaced** by the match the user confirmed (up to v2.3.0 the first record was kept), and Tax Coding Memorization replaces the record of every line with the same supplier, customer and description (up to v2.3.0 only the first line's). The 3.0.0 release notes are not consistent here — another entry says only the first line's record is replaced and later lines pile up duplicates, which the newest-first recall (5.4) tolerates — so check the collection (9.1.1) rather than assume either behaviour.

### 9.1.1 Health check: is the memorization collection actually being reused?

A memorization hook that writes perfectly can still never be read from. Rows accumulate, the hook log is green, nothing errors — and yet every confirmed document mints a **new** key, so the `$unionWith` recall in the MDH cascade never once hits. This is a silent failure: from the write side a memory that has fired thousands of times and one that has never fired look identical. Check it explicitly; never assume a memorization feature works because the collection is filling up.

**The check — reuse rate.**

1. Read the hook's `settings.unique_natural_key` (**[3.0.0]** the `datapoints_to_save` entries with `is_natural_key: true`). That is the authoritative key — not this document, not the hook's `.py`.
2. Group the collection by exactly those fields, applying the **same normalization the consuming MDH `$unionWith` applies** (typically `$trim` → `$toLower` → `$toString` → `$ifNull`). Normalizing differently here measures a key nobody uses.
3. Compare distinct-key count to row count.

```json
[
  { "$group": {
      "_id": {
        "name": { "$toLower": { "$trim": { "input": { "$ifNull": ["$sender_name", ""] } } } },
        "addr": { "$toLower": { "$trim": { "input": { "$ifNull": ["$sender_address", ""] } } } }
      },
      "rows": { "$sum": 1 }
  }},
  { "$group": { "_id": null, "distinct_keys": { "$sum": 1 }, "rows": { "$sum": "$rows" } } },
  { "$addFields": { "reuse_rate": { "$divide": ["$rows", "$distinct_keys"] } } }
]
```

| Reading | Meaning |
|---|---|
| `reuse_rate ≈ 1.0` (distinct keys ≈ rows) | **The memory has never fired.** Every document creates a new key — the key is too specific. Write-only collection. |
| `reuse_rate > 1` | Keys are being hit again; the memory is doing real work. |

**Companion check — which key components are load-bearing?** Group by a *subset* of the key and look for subset-keys that map to more than one target value:

```json
[
  { "$group": { "_id": "$sender_address", "targets": { "$addToSet": "$sender_match" } } },
  { "$addFields": { "n": { "$size": "$targets" } } },
  { "$match": { "n": { "$gt": 1 } } },
  { "$sort": { "n": -1 } },
  { "$limit": 20 }
]
```

A subset that almost never maps to more than one target is **not discriminating** — it is only fragmenting the key, and dropping the other components would cost no accuracy while restoring recall. A subset with many multi-target keys genuinely needs the extra components to stay unambiguous.

**Measured example (production deployment, 2026-08).** A ship-to memorization collection held 49 rows across 48 distinct keys — a reuse rate of 1.02, meaning the memory had fired essentially never. The natural key includes the raw OCR'd `recipient_address`, and OCR of one physical location varies like this:

```
1200 EXAMPLE DRIVE, # B
1200 EXAMPLE DRIVE SUITE B
1200 Example Dr, Suite B
```

Those are three separate keys for one location, all pointing at the same ship-to. `$trim` only strips the **ends** of a string, so internal punctuation, abbreviation variance (`DRIVE`/`Dr`, `SUITE`/`#`), and a trailing country line defeat it completely.

This generalizes to every settings-driven memorization collection in the CIB shape — a single deployment typically runs several (supplier, customer, GL coding, GL location, tax code), all built with the same key construction, so one over-specific key pattern tends to affect all of them at once. Run the reuse-rate check on each before reporting that memorization "is working".

**Fixes**, in order of preference: narrow the key to the components the companion check proves are load-bearing (often an ID or code, not an address); or normalize harder on **both** the write and the `$unionWith` read side — collapse internal whitespace and punctuation, not just the ends. Changing normalization on only one side orphans every existing row.

### 9.2 ShowHide Fields

Field visibility is driven by **native Rules, not hooks**. Up to v2.3.0 these are the only two, in both baselines; **[3.0.0]** seven more follow below:

| Rule | Scope | Controls |
|---|---|---|
| `ShowHide - Hide Order Item Match (CIB)` | every AP queue | `order_item_match` |
| `ShowHide - Hide Tax Code Match (CIB)` | line-level queues only | `tax_code_match` |

When the `line_items` multivalue is empty, the header-level PO line match (and, on a line-level queue, the header tax code match) is shown; when line items are present those fields are hidden, because matching happens per line item instead. **[3.0.0]** the PO line match only on a PO-backed document.

**[3.0.0]** more fields are hidden by default and shown by a rule when they matter (on every AP queue unless noted; see 6.1, 6.2 and 6.5):

| Rule | Shows |
|---|---|
| `Credit Note Fields (CIB)` | `original_invoice_match` on credit notes |
| `Original Line (No Line Items) (CIB)` | `original_line_match` on a credit note without line items, once the original is matched |
| `Show Supplier (final) (CIB)` | `sender_name_export` when it differs from what was matched on the document |
| `Show Chart of Accounts (final) (CIB)` | `recipient_name_export` likewise |
| `Show Payment Terms (final) (CIB)` | `payment_terms_code_export` when EPD terms apply, with an info message |
| `Coupa Total Mismatch (CIB)` | `coupa_total_calculated`, next to its warning |
| `Header Tax Not Equal to Sum of Line Taxes and Charges (CIB)` | `line_taxes_rounded_total`, next to its warning (line-level queues) |

Rossum shows no message attached to a hidden field, which is why 3.0.0 moved several rule messages to visible fields (6.1).

### 9.3 Metadata Propagator (hook 735954 / 1123391)

Sets two technical fields on `initialize` and `started` events:
- `rossum_annotation_link` = URL to the Rossum annotation
- `original_file_name` = name of the uploaded document file

---

## 10. Duplicate Detection

### 10.1 Rossum Duplicates (Duplicate Handling hook 444021 / 1123399)

Uses the `duplicate-finder.rossum-ext.app` extension:
- Searches by: `document_id_manual` + `sender_export`
- When duplicate found: `is_duplicate` field is populated
- Rule `Duplicate Detected (CIB)` shows a fixed-text warning and adds an automation blocker when `is_duplicate == 'true'` — no link to the other annotation
- Runs on `initialize`, `started`, `updated`, `confirm`, `export` and `annotation_status.changed`, with `run_after: MDH - Main (CIB)`. It has two configurations: data-based (`fill_field` + `mark_duplicate`) and file-based (`relation`, on initialize only)

**Two detection methods:**
- **File-based**: Bitwise comparison — detects exact same file uploaded multiple times
- **Extracted data-based**: Same invoice number + same supplier = duplicate

### 10.2 Coupa Duplicates (MDH - Coupa Invoice Check hook 735955 / 1123402)

Live API call to Coupa on every document open/update:
- GET `/api/invoices?supplier_id={sender_export}&invoice_number={document_id_manual}`
- Returns statuses of any existing Coupa invoices with same supplier + number
- `duplicate_invoice_statuses` field shows results
- `coupa_invoices_statuses` formula joins unique statuses as comma-separated string
- Rule `Coupa Duplicate Found (CIB)` shows a fixed-text warning — the statuses are not in the message — and adds an automation blocker
- The Coupa URL and `client_id` are hard-coded in the hook; see 5.5

---

## 11. Tagging System

Tags are Coupa-side labels attached to invoices. **Only two reach Coupa** up to v2.3.0: `rossum_tag` (`rossum_draft` / `rossum_submit`) and `rossum_automated`. The Export Mapping templates of both baselines send nothing else in `taggings`; the other rows below are internal formula flags, visible in Rossum only. To send one to Coupa, add it to the template's `taggings` array (see 14).

**[3.0.0] Only `doc_intel_automated` reaches Coupa**, on automated documents only. `rossum_submit`, `rossum_draft` and `rossum_automated` are no longer sent — whether an invoice was submitted or left a draft is its Coupa status — and `rossum_tag` and every tag field in the table below are removed from the schemas. Coupa views or approval rules that filter on the old tags have to use the status or `doc_intel_automated`. The table describes v2.3.0 and earlier:

| Tag | Formula Field | Condition | Purpose |
|-----|--------------|-----------|---------|
| `rossum_draft` | `rossum_tag` | `sf_submit_for_approval == "No"` | Document drafted (not submitted) |
| `rossum_submit` | `rossum_tag` | `sf_submit_for_approval == "Yes"` | Document submitted |
| `rossum_automated` | (in template) | Annotation was automated in Rossum | No human review needed |
| `enforced_draft` | `enforced_draft_tag` | `enforce_draft == "Yes"` | User forced draft |
| `inv_total_issue` | `inv_total_issue_tag` | Coupa total != document total | Amount discrepancy |
| `recipient_mismatch` | `recipient_mismatch_tag` | PO customer != document customer | Entity mismatch |
| `supplier_mismatch` | `supplier_mismatch_tag` | PO supplier != document supplier | Supplier mismatch |
| `po_line_inactive` | `inactive_po_line_tag` | PO line status not active | Inactive PO line |
| `discount_terms` | `epd_tag` | EPD expires > 0 and EPD term matched | Early payment discount |

---

## 12. UOM & Line Type Logic

### Invoice Line Type
- PO line type `OrderAmountLine` → Invoice line type `InvoiceAmountLine`
- PO line type `OrderQuantityLine` (or no PO) → Invoice line type `InvoiceQuantityLine` (up to v3.0.0)

**[3.1.0]** in this order (`item_line_type`; `line_type` for a document without line items):
1. a credit-note line linked to its original line → the original's type;
2. PO line `OrderAmountLine` → `InvoiceAmountLine`;
3. **a document that is not PO-backed** (`po_backed == 'false'` — non-PO and contract-backed documents, invoices and credit notes alike) → `InvoiceAmountLine` on every line;
4. otherwise → `InvoiceQuantityLine` — including a line of a PO-backed document that has no PO line yet, so the user can still pair it (an unlinked credit-note line stays an `other` credit).

Coupa then gets the line's net as its price, with an empty quantity, and treats a credit-note amount line as a price adjustment. Up to v3.0.0 the lines of a non-PO document went out as quantity lines with the captured quantity and unit price.

### Export Values by Line Type

| | InvoiceQuantityLine | InvoiceAmountLine |
|---|---|---|
| Quantity | `round(item_quantity_calculated, 6)`; **[3.1.0]** with the line's sign (a negative invoice line gets a negative quantity) | Empty (`"quantity": ""`) |
| Price | `item_amount_base_calculated` (unit price); **[3.1.0]** unsigned on invoices | `item_total_base_calculated` (total) |
| UOM | PO line UOM or `"EA"` | PO line UOM or `"EA"` |

**Header level taxation additional handling** (up to v2.3.0): For `OrderAmountLine`, `item_net_total_coupa` = price only (no quantity multiplication). **[3.0.0]** `item_net_total_coupa` is gone; `coupa_total_calculated` computes each line as `r2(item_quantity_export × item_price_export)`, with an empty quantity counting as 1 — the same result for an amount line, whose quantity is not sent and whose price is the line total. The header fields `quantity_export` / `price_export` are used only for a document without line items (`line_items_present == 'false'`).

**[3.0.0] Credit-note lines** linked to an original line take the original's line type and UOM (and description) before the PO line's, because Coupa links a credit line by description, PO line and unit of measure; the price and quantity sent depend on `item_credit_type` (3.13).

**[3.1.0] Negative lines and zeros on invoices.** A negative line on a tax invoice (returned deposits, −296 × 0.25) was sent to Coupa positive up to v3.0.0: the quantity lost its sign and the price kept the captured one. A **quantity line** (PO-backed documents) now goes out like a credit-note line — the sign on the quantity, the unit price unsigned. An **amount line** — every line of a document that is not PO-backed — keeps the sign on the price, which is the line total: `"quantity": ""` and the signed `item_total_base_calculated`, so −296 × 0.25 is sent as price −74 with an empty quantity. On both, without a captured line total, `item_total_base_calculated` is negative when the captured price or quantity is. A captured quantity or unit price of `0` was read as missing (quantity 1, empty price); it now counts as 0. Coupa's total then equals the document's, and `Coupa Total Mismatch` no longer fires on such documents.

### UOM Precision Warning
Coupa UOMs have configurable decimal precision. If precision is 0 and quantity has decimals, Coupa truncates. Always verify UOM precision settings in Coupa.

---

## 13. Credit Note Handling

### Sign Logic

The hidden `credit_notes_amounts` field (default `"negative"`) sets the sign **Coupa receives** for a credit note — not the sign on the source document:
- `"negative"` — credit-note amounts are exported as `-abs(value)`
- `"positive"` — credit-note amounts are exported positive

Reading it as a description of the document inverts credit notes.

Up to v2.3.0 the `set_value_sign_line_items()` helper in amount formulas:
1. Checks if header total is positive or negative
2. Checks if all line values are positive or all negative
3. Applies sign correction based on `credit_notes_amounts` setting

**[3.0.0]** replaced by one rule for line net, total and tax, driven by `credit_note_lines_polarity`: uniform lines are all credits with the setting's sign; on mixed lines the ones with the header's sign are credits and the others debits, with the opposite sign (3.7). `Credit Note Total Sign (CIB)` blocks a credit note whose debits outweigh its credits.

### Credit Note Export Rules

Up to v2.3.0:
- Credit notes are **always drafted** in Coupa (`sf_submit_for_approval` always returns `"No"` for credit notes)
- `document-type` in export template: `"Credit Note"` (vs `"Invoice"`)
- `is-credit-note`: `true`
- Amounts are adjusted so Coupa receives them in correct sign convention

### Linking to the original invoice [3.0.0]

3.0.0 finds the credit note's original invoice in Coupa and, on a PO-backed original, the original line of each credit-note line, and exports the credit note so that Coupa links it. Coupa releases the goods receipt only for linked lines.

1. **Data.** The job `Coupa Master Data Import - Invoices (CIB)` replicates Coupa's invoices with their lines into `invoices_test` every 15 minutes (4.1). Until its first full load finishes — about an hour — nothing can be matched.
2. **Original invoice.** `MDH - Main` config 11 matches `original_invoice_match` on credit notes only: on the credit note's PO first, then the same supplier and chart of accounts, by number + date, number + total, number, total; failing that it lists the PO's or the supplier's newest invoices to pick from (5.2). `Credit Note Fields (CIB)` shows the field.
3. **Original lines.** Config 12 matches each line's `item_original_line_match` on the same PO line (price, then description, then a pick list); config 13 the one line of a credit note without line items (`original_line_match`).
4. **Export.** `original-invoice-number` / `original-invoice-date` take the matched original's values; a linked line takes the original's description, UOM and type, and each line is sent as a **quantity credit** (−quantity at the original price), a **price credit** (the line's own quantity at −price; without line items the original line's quantity at the credited net per original unit) or **`other`** (no original line, or a line charged back), with `adjustment-type` (`item_credit_type`; `credit_type` without line items). The gross total goes out with the credit note's sign (`amount_total_export`). `is-credit-note` is still sent; `document-type` is not. **[3.1.0]** a credit note that is not PO-backed and has no linked original lines sends amount lines (12), which carry no `adjustment-type` and which Coupa treats as price adjustments.
5. **Submission.** A credit note is submitted under the invoice conditions once the original is matched and, for a PO-backed original, every line has its original line (3.14). Pairing stays optional: without it the credit note is exported as a draft.
6. **Validation.** The 14 credit-note rules in 6.5 — three of them errors, because Coupa would refuse the credit note: `Credit Note Total Sign` and the two `Original Line On Another PO Line` rules.

---

## 14. Customization Guide

### Common Customizations on Top of CIB

**Account Coding (Billing Segments)**:
- Replicate lookup values from Coupa (already done by CIB: `lookup_values_test`)
- Add segment fields to schema (e.g., `gl_account`, `cost_center`, `department`)
- Create MDH configurations to match segments
- Add segment fields to export template invoice lines
- Implement memorization for segment selections

**Remit-To / Bank Details**:
- Varies by customer: Remit-To addresses, SIM records, custom fields
- Replicate relevant data (already done for `suppliers_remit_to_addresses_test`)
- Add matching logic and validation rules
- Add to export template

**Custom Fields**:
- Add schema fields for Coupa custom fields
- Add to export template as `custom-fields: {"custom-field-name": "value"}`
- May need MDH matching for lookup-type custom fields

**Additional Tags**:
- Add formula fields for custom tag logic
- Add to export template taggings array

**Withholding Tax**:
- Not in CIB — add as custom feature
- Typically involves additional tax lines in export

### Deployment / Environment Promotion

When moving from test to production:
1. **Update Coupa API base URL** in `coupa_api_base_url` formula
2. **Update OAuth client ID** in `oauth_client_id` formula
3. **Update `MDH - Coupa Invoice Check (CIB)`** — the Coupa URL and `client_id` are hard-coded in `source.auth` and in the query URL
4. **[2.0] Update `Coupa E-Invoicing Status Sync - Inbox (CIB)`** `settings.coupa_base_url`, and the `oauth_client_id` formula on the **Inbox** schema, which has its own hard-coded client id
5. **Update OAuth client secret** in hook secrets
6. **Update dataset names** if removing `_test` suffix (affects ALL MDH configs, memorization hooks, import hooks)
7. **Update the import hooks' `settings.credentials`** (`base_api_url`, `client_id`) and their secrets
8. **Update import schedules** if different for production
9. **Verify OAuth scopes** match production Coupa setup

Miss 3 or 4 and the Coupa duplicate check and the Inbox status sync keep talking to the old Coupa instance. At first deploy the deploy tool writes the configured Coupa URL and client id into all of these (schema formulas including the Inbox, import credentials, Invoice Check `source.auth` and query URL, Status Sync settings); they need updating by hand only when an existing org is re-pointed to another Coupa.

### Adding a New Import

To replicate a new Coupa object:
1. **[1.x]** create a `webhook` on `invocation.scheduled` + `invocation.manual` with `config.url` `https://<cluster gateway>/svc/scheduled-imports/api/coupa/v1/import` for the org's region (see 4.1); **[2.0]** create a `Coupa Master Data Import` `job` hook from Store template 55
2. Configure `settings.credentials` and `settings.import_config` as in 4.2: `endpoint`, `dataset_name`, `method: update`, `id_keys`, `query.fields`, `query.order_by: id`, the `updated-at[gt_or_eq]` anchor and `credentials.client_scope`
3. Set schedule (cron expression)
4. The import creates/updates the Data Storage collection automatically

### Adding a New MDH Configuration

1. Add a new configuration object to the appropriate MDH hook's `configurations` array
2. Define: dataset, queries (cascade from exact → fuzzy → fallback), mapping, result_actions
3. Set `action_condition` if the match should only run conditionally
4. Add `additional_mappings` for fields to populate beyond the main target
5. Create corresponding schema fields for target and additional mappings

### Modifying Business Rules

CIB rules are **native Rossum Rules** (`/v1/rules`), one object per rule — not entries in an extension's `checks[]` array. Each has a TxScript `trigger_condition` and an `actions[]` list. The example is the shipped `PO is Closed (CIB)`: an error with no automation blocker. Most warnings add an `add_automation_blocker` action next to the `show_message` (see 6.1):

```json
{
  "name": "PO is Closed (CIB)",
  "enabled": true,
  "trigger_condition": "not is_empty(field.order_header_status_match) and field.order_header_status_match != 'issued'",
  "actions": [
    { "type": "show_message", "event": "validation",
      "payload": { "type": "error", "content": "The PO is closed.", "schema_id": "order_item_match" } }
  ],
  "queues": ["…/queues/2766927", "…/queues/2860789"]
}
```

- The trigger fires when the condition is **true** — write the *failure* case, not the pass case.
- `show_message` with `payload.type` `error` blocks confirmation; `warning` does not.
- `add_automation_blocker` is a separate action; a warning alone does not stop automation.
- Scope is the `queues` array. Adding a queue to a CIB deployment means adding it to the 48 baseline rules (50 from v2.3.0; **[3.0.0]** 69 — the 58 common ones plus the 7 line-level or the 4 header-level ones, see 2.2); removing one means taking it out again (see [2. Scoping the Deployment](#2-scoping-the-deployment-20)).

Guard every field reference with `is_empty` / `not is_empty` — see the `business-rules-reference` and `txscript-reference` packs.

---

## 15. Hook Execution Order

### On Document Open/Update (initialize, started, updated)

Same shape in both baselines; validation is native Rules, which run after the hooks rather than as hooks.

Shipped names end in ` (CIB)` and the IDs in brackets below are source-org IDs; a deployed org has its own.

```
1. MDH - Main (CIB)                       no run_after
1. Metadata Propagator (CIB)              no run_after — initialize, started only
1. Get Barcodes - KSeF PL (CIB)           no run_after — [2.0] initialize only, PL queue only
   ├── 2. MDH - Payment Terms (CIB)       (run_after: MDH - Main)
   ├── 2. MDH - Tax Codes (CIB)           (run_after: MDH - Main) — line-level and e-invoicing country queues only
   ├── 2. MDH - Coupa Invoice Check (CIB) (run_after: MDH - Main)
   └── 2. Duplicate Handling (CIB)        (run_after: MDH - Main) — also on confirm, export, status change
--- then, on validation ---
3. Native Rules (48 baseline — 50 from v2.3.0, 69 from v3.0.0 — + [2.0] KSeF Offline on PL)
--- on status change (confirmed / exported) ---
4. Supplier / Customer / Tax Coding Memorization (CIB) — skip automated documents
5. Coupa E-Invoicing Status Sync (CIB)    [2.0] every e-invoicing country queue (not US); …- Inbox (CIB) on the Inbox
```

**[2.0]** `Coupa E-Invoicing` is not in this chain — it runs on `upload.created`, before an annotation exists. Nor are the import jobs, which run on their schedule; **[3.0.0]** credit-note matching (`MDH - Main` configs 11–13) runs inside `MDH - Main` like every other configuration.

### On Export

**[1.x]**

```
1. Export Mapping [418429 or 419136] (per queue)
2. Create Draft [418430] (run_after: both 418429 and 419136)
3. Create Draft - parse response [418431]
4a. Attach Image Scan [418432] (parallel, gated)
4b. Attach Rossum URL [418434] (parallel, gated)
5a. Attach Image Scan - parse response [418433]
5b. Attach Rossum URL - parse response [418435]
6. Submit document [418436] (lower-case d in the shipped name; waits for 5a+5b, gated)
7. Submit Document - parse response [418437]
8. Handle Coupa Responses [418438]
```

**[2.0]** — strictly serial, no parse-response hooks:

```
1. Export Mapping - Line Level [1123383] or - Header Level [1123394]  (per queue)
2. Export Pipeline - 1. Create Draft [1157241]               (run_after: both mapping hooks)
3. Export Pipeline - 2. Attach Image Scan [1342015]
4. Export Pipeline - 3. Attach Rossum URL [1342016]
5. Export Pipeline - 4. Attach Supplementary Files [1342017]
6. Export Pipeline - 5. Submit Document [1342018]            (gated on api3_status_code and sf_submit_for_approval)
7. Handle Coupa Responses [1123389]
```

---

## 16. Required OAuth Scopes

Coupa keys a scope to the API's **owning domain**, not to the object name — `tax_codes` needs `common.read`, `tax_registrations` needs `invoice.read`. Guessing `core.tax_code.read` from the endpoint name produces a credential that fails at run time.

| Scope | Unlocks |
|---|---|
| `core.accounting.read` | account_types |
| `core.common.read` | addresses, lookup_values, payment_terms, tax_codes, uoms |
| `core.contract.read` | contracts |
| `core.invoice.create` | invoice creation (Coupa draft/submit flow) |
| `core.invoice.read` | tax_registrations, invoice duplicate check, **[2.0]** e-invoicing status sync, **[3.0.0]** the invoices import |
| `core.invoice.write` | invoice export (`POST api/invoices`), **[2.0]** e-invoicing status sync |
| `core.purchase_order.read` | purchase_orders, purchase_order_lines |
| `core.supplier.read` | suppliers, remit_to_addresses |

**[2.0]** This list ships with the release as `deploy/required_scopes.json`, generated from the hooks in that release, and the init script checks the customer's credential against it before deploying. Treat that file as authoritative over this table.

---

## 17. Troubleshooting Guide

### Export Fails with Error

1. **[1.x]** Check `api1_status_code` — if not 201, draft creation failed; read `api1_response_body` for the Coupa error.
   **[2.0]** Those fields no longer exist. Read the response from `document_relations`, or from the `Export Pipeline - 1. Create Draft` hook log.
2. **[2.0]** If *no* export hook ran at all, check the pipeline hooks exist: a deploy into an organisation group with `maximum_hook_timeout` < 360s rejects all five and still reports success (see 7.1).
3. Common causes:
   - Missing required fields (supplier, currency, at least one line item)
   - Invalid field values (wrong tax code, invalid date format)
   - Coupa validation errors (duplicate invoice number for supplier)
   - A description longer than 1550 characters. Up to v2.2.x it fails the export. **[2.3.0]** the export formulas cut it, and the `Description Too Long` rules block a longer value entered by hand
   - A contract-backed invoice failing on the contract: up to v2.2.x the export mappings send `contract.number`, **[2.3.0]** `contract.id`. Check which one the org's mapping sends. "Unable to find valid Contract record" means Coupa does not accept that contract on an invoice line (not published, not used for buying, an amendment or master contract, or outside its dates); **[3.0.0]** config 9 matches only accepted contracts first, but see the `backing_document` caveat in 3.11
   - **[3.0.0]** A line on another supplier's PO line: Coupa refuses it even as a draft ("must have the same supplier as the invoice") — `PO Line Supplier Mismatch (Line Items)` blocks it before export
   - **[3.0.0]** A failed export that Coupa nonetheless created: up to v2.3.0 `Handle Coupa Responses` itself could fail on a nested error list and fail the export (7.6)

### Matching Not Working

1. Verify the Data Storage collection has data: use `data_storage_find` or `data_storage_aggregate` with `[{"$sample": {"size": 1}}]`
2. Check the import hook is running (cron schedule active, no errors in hook logs). A run that ends `completed` with no `Imported N records` line imported nothing — usually an MDH operation-log watermark left by an earlier deploy into the same org; see 4.1
3. Verify field values being sent to MDH queries (check the `{field_id}` placeholders)
4. For fuzzy search: ensure Atlas Search indexes exist on the collection
5. For memorization: check the memorization collection has records

### Document Always Drafted

Check submission conditions:
1. `enforce_draft` must be `"No"`
2. `document_type` must not be `"credit_note"` (up to v2.3.0). **[3.0.0]** a credit note is submitted only with `original_invoice_match` set and, when the original is PO-backed, an original line on every line (`item_original_line_match`, or `original_line_match` without line items)
3. Must be PO-backed (`po_backed == "true"`) or contract-backed (`backing_document == "contract"`)
4. For line-level and PO-backed: `fully_tax_coded` must be `"true"`. Up to v2.3.0 the formula is (`po_backed` and `fully_tax_coded`) or contract, so contract-backed documents skip the tax-coding check. **[3.0.0]** (`po_backed` or contract) and `fully_tax_coded` — a contract-backed document needs tax codes too, and with line items only the line codes count
5. Automation blockers do not affect submission. **[2.0]** Check `api3_status_code` instead: a failed Attach Rossum URL stage blocks submit (see 7.2) — silently up to v2.3.0, with a "Coupa backlink" warning from 3.0.0

### Coupa Total Mismatch

The `Coupa Total Mismatch` rule fires when `coupa_total_calculated != amount_total` (up to v2.3.0 also the `inv_total_issue_tag` flag; **[3.0.0]** both values rounded to 2 decimals, and the rule shows `coupa_total_calculated`). This means Coupa's backward calculation from exported data produces a different total than the document. Common causes:
- Rounding differences on line items
- Charges calculation differences
- Tax calculation differences (especially with multiple tax rates)

**[3.0.0]** `coupa_total_calculated` rounds each line's net and tax half-up to 2 decimals as Coupa does, so a mismatch that remains is real. When it is a tax-rounding difference, `Header Tax Not Equal to Sum of Line Taxes and Charges` fires with it and shows `line_taxes_rounded_total`. Spreading the cents onto the lines so that Coupa lands on the document's total is not in 3.0.0. A negative charge on a credit note is a known cause (3.9). Up to v3.0.0 so was a negative line on a tax invoice, or a captured quantity or unit price of 0; **[3.1.0]** fixed (12).

---

## 18. Quick Reference — All Datasets

| Dataset | Source | Used By | Records |
|---------|--------|---------|---------|
| `suppliers_test` | Coupa Import | MDH Supplier matching | Suppliers |
| `account_types_test` | Coupa Import | MDH Customer matching, PO line account resolution | Entities/CoA |
| `purchase_orders_test` | Coupa Import | MDH PO Header matching, Blanket PO | PO headers |
| `purchase_order_lines_test` | Coupa Import | MDH PO Line matching, Blanket PO | PO lines |
| `lookup_values_test` | Coupa Import | Not used in CIB (for custom account coding) | Billing segments |
| `tax_codes_test` | Coupa Import | MDH Tax Code matching | Tax codes |
| `uoms_test` | Coupa Import | Nothing reads it — `MDH - Main` uses the `uom` object embedded in the PO lines | Units of measure |
| `tax_registrations_test` | Coupa Import | MDH Tax Registration matching | Tax registrations |
| `addresses_test` | Coupa Import | MDH Ship-To matching | Addresses |
| `payment_terms_test` | Coupa Import | MDH Payment Terms matching, EPD matching | Payment terms |
| `suppliers_remit_to_addresses_test` | Coupa Import | Not used in CIB (for custom Remit-To) | Remit-to addresses |
| `contracts_test` | Coupa Import | MDH Contract matching | Contracts |
| `invoices_test` **[3.0.0]** | Coupa Import | MDH Original Invoice and Original Line matching (credit notes, configs 11–13) | Coupa invoices with their lines, full history |
| `_supplier_memorization_test` | Memorization hook | MDH Supplier matching (query 2) | Supplier selections |
| `_customer_memorization_test` | Memorization hook | MDH Customer matching (query 2) | Customer selections |
| `_tax_code_memorization` | Memorization hook | MDH Tax Code matching (memorization stage) | Tax code selections |
| `_cib_deploy_manifest` (optional) | Deployment tooling, not the release or the deploy tool | Identifying the deployed release (`cib_version`, run id, created objects) | 1 document |

---

## 19. Quick Reference — All Hooks

Both release trees hold **33 hook objects** (**[3.0.0]** 34, with `Coupa Master Data Import - Invoices (CIB)`). The 1.x tree's 33rd is the inactive `Export Pipeline - Request Processor` [1090218], an early draft of the 2.0 pipeline, which the deploy tool does not create: a deployed 1.x org has **32** hooks, all active. All 33 are active in 2.0, all 34 in 3.0.0. **[3.1.0]** still 34, all active — no hook added or removed.

The IDs below are **source-org IDs** of the release; a deployed organisation gets new ones. Find hooks by name.

### 19.1 CIB 2.0

| ID | Name | Type | Event | Queues |
|----|------|------|-------|--------|
| 1341764 | Coupa Master Data Import - Suppliers (CIB) | job | scheduled/manual | all AP |
| 1341765 | Coupa Master Data Import - Account Types (CIB) | job | scheduled/manual | all AP |
| 1341766 | Coupa Master Data Import - Lookup values (CIB) | job | scheduled/manual | all AP |
| 1341767 | Coupa Master Data Import - Purchase Orders (CIB) | job | scheduled/manual | — |
| 1341768 | Coupa Master Data Import - Tax Codes (CIB) | job | scheduled/manual | all AP |
| 1341769 | Coupa Master Data Import - Tax Registrations (CIB) | job | scheduled/manual | all AP |
| 1341770 | Coupa Master Data Import - Purchase Order Lines (CIB) | job | scheduled/manual | — |
| 1341771 | Coupa Master Data Import - Addresses (CIB) | job | scheduled/manual | all AP |
| 1341772 | Coupa Master Data Import - Payment Terms (CIB) | job | scheduled/manual | all AP |
| 1341773 | Coupa Master Data Import - Remit To Addresses (CIB) | job | scheduled/manual | all AP |
| 1341774 | Coupa Master Data Import - Contracts (CIB) | job | scheduled/manual | — |
| 1341763 | Coupa Master Data Import - Units of Measure (CIB) | job | scheduled/manual | all AP |
| 1509666 | Coupa Master Data Import - Invoices (CIB) **[3.0.0]** | job | scheduled/manual | — |
| 1123384 | MDH - Main (CIB) | webhook | init/started/updated | all AP |
| 1123400 | MDH - Payment Terms (CIB) | webhook | init/started/updated | all AP |
| 1123401 | MDH - Tax Codes (CIB) | webhook | init/started/updated | line-level + every e-invoicing country queue (not header, not US) |
| 1123402 | MDH - Coupa Invoice Check (CIB) | webhook | init/started/updated | all AP |
| 1123399 | Duplicate Handling (CIB) | webhook | init/started/updated/confirm/export, status changed | all AP |
| 1123391 | Metadata Propagator (CIB) | function | init/started | all AP |
| 1123404 | Supplier memorization (CIB) | function | annotation_status.changed | all AP |
| 1123405 | Customer memorization (CIB) | function | annotation_status.changed | all AP |
| 1123407 | Tax Coding Memorization (CIB) | function | annotation_status.changed | all AP |
| 1123383 | Export Mapping - LIne Level Taxation (CIB) | webhook | export | line-level + every e-invoicing country queue |
| 1123394 | Export Mapping - Header Level Taxation (CIB) | webhook | export | header-level (**[3.0.0]** + US) |
| 1157241 | Export Pipeline - 1. Create Draft (CIB) | function | export | all AP |
| 1342015 | Export Pipeline - 2. Attach Image Scan (CIB) | function | export | all AP |
| 1342016 | Export Pipeline - 3. Attach Rossum URL (CIB) | function | export | all AP |
| 1342017 | Export Pipeline - 4. Attach Supplementary Files (CIB) | function | export | all AP |
| 1342018 | Export Pipeline - 5. Submit Document (CIB) | function | export | all AP |
| 1123389 | Handle Coupa Responses (CIB) | function | export | all AP |
| 1170832 | Coupa E-Invoicing | webhook | upload.created | E-invoicing Inbox |
| 1309898 | Coupa E-Invoicing Status Sync (CIB) | function | annotation_status.changed | every e-invoicing country queue (4; 6 on v2.1.0; 7 from v2.2.0; 11 from v3.1.0; not US) |
| 1309899 | Coupa E-Invoicing Status Sync - Inbox (CIB) | function | annotation_status.changed | E-invoicing Inbox |
| 1157629 | Get Barcodes - KSeF PL (CIB) | function | init | AP Documents - PL |

"all AP" = every AP queue — the baseline line-level and header-level queues plus BE / PL / FR / DE (six), **[2.1.0]** IT / MX (eight), **[2.2.0]** RO (nine), **[3.0.0]** US (ten) and **[3.1.0]** RS / NO / DK / AE (fourteen) — never the Inbox. No release from v2.1.0 to v2.3.0 adds a hook: the 33 hooks are the same objects, with IT, MX and RO added to their `queues`. **[3.0.0]** adds one, the unbound Invoices import, and binds the US queue to the 24 hooks of the header-level queue. It also replaces the code of the five `Export Pipeline` hooks (7.1) and the three memorization hooks (9.1) with the current Store-template code, and rewrites `Handle Coupa Responses (CIB)` (7.6). **[3.1.0]** adds no hook either: RS, NO, DK and AE are added to the `queues` of the 26 hooks bound to RO (the line-level and e-invoicing ones; 14 queues for "all AP", 12 for `MDH - Tax Codes` and the line-level Export Mapping, 11 for the status sync). The code changes are comments and descriptions only (`Coupa E-Invoicing Status Sync`, `Metadata Propagator`, the `Export Pipeline - 4` / `- 5` descriptions, `MDH - Main` / `MDH - Tax Codes` notes); the behavioural ones are the `Coupa E-Invoicing` configurations (8.4) and the two Export Mapping templates (7.3). The three imports (**[3.0.0]** four, with `- Invoices`) with no queue binding write only to Data Storage; that is not a fault.

**Note the misspelling** in `Export Mapping - LIne Level Taxation (CIB)` — it is in the shipped object name, so match on it when searching.

### 19.2 CIB 1.x

Events and queue bindings. The imports subscribe to `invocation.scheduled` + `invocation.manual`; Contracts, Purchase Orders and Purchase Order Lines are bound to no queue, the other nine to both.

| ID | Name | Type | Event | Queues |
|----|------|------|-------|--------|
| 339158 | Coupa Webhook Import - Suppliers (CIB) | webhook | scheduled/manual | Both |
| 339902 | Coupa Webhook Import - Account Types (CIB) | webhook | scheduled/manual | Both |
| 339970 | Coupa Webhook Import - Purchase Orders (CIB) | webhook | scheduled/manual | — |
| 340003 | Coupa Webhook Import - Tax Codes (CIB) | webhook | scheduled/manual | Both |
| 342923 | Coupa Webhook Import - Lookup values (CIB) | webhook | scheduled/manual | Both |
| 342955 | Coupa Webhook Import - Units of Measure (CIB) | webhook | scheduled/manual | Both |
| 421929 | Coupa Webhook Import - Tax Registrations (CIB) | webhook | scheduled/manual | Both |
| 421930 | Coupa Webhook Import - Addresses (CIB) | webhook | scheduled/manual | Both |
| 421931 | Coupa Webhook Import - Purchase Order Lines (CIB) | webhook | scheduled/manual | — |
| 422850 | Coupa Webhook Import - Payment Terms (CIB) | webhook | scheduled/manual | Both |
| 694975 | Coupa Webhook Import - Remit To Addresses (CIB) | webhook | scheduled/manual | Both |
| 784911 | Coupa Webhook Import - Contracts (CIB) | webhook | scheduled/manual | — |
| 343051 | MDH - Main (CIB) | webhook | init/started/updated | Both |
| 453520 | MDH - Payment Terms (CIB) | webhook | init/started/updated | Both |
| 540278 | MDH - Tax Codes (CIB) | webhook | init/started/updated | Line Level only |
| 735955 | MDH - Coupa Invoice Check (CIB) | webhook | init/started/updated | Both |
| 444021 | Duplicate Handling (CIB) | webhook | init/started/updated/confirm/export, status changed | Both |
| 735954 | Metadata Propagator (CIB) | function | init/started | Both |
| 693315 | Supplier memorization (CIB) | function | annotation_status.changed | Both |
| 693316 | Customer memorization (CIB) | function | annotation_status.changed | Both |
| 747526 | Tax Coding Memorization (CIB) | function | annotation_status.changed | Both |
| 418429 | Export Mapping - LIne Level Taxation (CIB) | webhook | export | Line Level only |
| 419136 | Export Mapping - Header Level Taxation (CIB) | webhook | export | Header Level only |
| 418430 | Create Draft (CIB) | webhook | export | Both |
| 418431 | Create Draft - parse response (CIB) | webhook | export | Both |
| 418432 | Attach Image Scan (CIB) | webhook | export | Both |
| 418433 | Attach Image Scan - parse response (CIB) | webhook | export | Both |
| 418434 | Attach Rossum URL (CIB) | webhook | export | Both |
| 418435 | Attach Rossum URL - parse response (CIB) | webhook | export | Both |
| 418436 | Submit document (CIB) | webhook | export | Both |
| 418437 | Submit Document - parse response (CIB) | webhook | export | Both |
| 418438 | Handle Coupa Responses (CIB) | function | export | Both |
| 1090218 | Export Pipeline - Request Processor | function | export | **inactive; release tree only, not deployed** |

There are **no** `Business Rules - …` or `ShowHide Fields` hooks in any released CIB. Validation and field visibility are native Rules in both baselines (see 6 and 9.2); a deployment that has such hooks predates the public release or is a customer customization.
