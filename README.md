# 🧰 Rossum toolkit for Claude Code

Turn Claude into a Rossum implementation partner — audit hooks, analyze schemas, query Data Storage, upgrade extensions, and generate SOWs, all from your terminal.

20 skills · 19 reference packs · 95 MCP tools — [Claude Code plugin marketplace](https://code.claude.com/docs/en/plugin-marketplaces) for Rossum.ai.

<!-- TODO: add a terminal demo GIF here (e.g. invoice extraction or hook audit) -->


## Recipes

`plugins/rossum-sa/recipes/` ships ordered, checkable build plans — what runs in which order, what an
SA must decide per customer, and how each phase is proven. Recipes reference parts by name and carry
no customer data; `tests/test_recipes.py` enforces the tier rules (provenance is a count, n>=5 before
publishing, no worked recipe). `recipes/tools/shape_extract.py` turns one pulled `prd2` tree into a
shape record for clustering.

## 🚀 Quick start

You need the [Claude Code CLI](https://code.claude.com/) and a Rossum account.

```bash
/plugin marketplace add rossumai/claude-marketplace
/plugin install rossum-sa@rossumai-claude-marketplace
```

> **Note:** Auto-updates are off by default for third-party marketplaces. Enable them in `/plugin` → **Marketplaces** tab.

**Optional:** For a better experience when developing and implementing projects, install the [superpowers](https://github.com/obra/superpowers) plugin — it adds structured planning, TDD workflows, and code review skills that pair well with `rossum-sa`:

```bash
/plugin install superpowers@claude-plugins-official
```

## 🧭 Two ways in

- **Explore a live org** — connect to a running Rossum environment and ask questions about it. Anyone with a Rossum login can do this; it's the lowest-barrier way to start.
- **Work on an implementation** — pull a project to a local checkout with `prd2` and use the skills to audit, document, upgrade, and build. The day-to-day SA loop.

## 🔍 Explore a live org

```
Connect to Rossum and map out the entire org — workspaces, queues, hooks,
schemas — and draw an ASCII architecture diagram. Add emoji health
indicators next to each component (🟢 healthy, 🟡 warning, 🔴 broken).
```

Claude prompts for your credentials when it connects, so nothing sensitive goes into the chat:

- **Rossum staff / admins** — paste a connection string (the `curl` snippet from the Rossum admin UI), or an API token.
- **Implementation partners** — your Rossum username + password.
- Either way, give the **base URL** (`https://elis.rossum.ai`, or `https://<your-org>.rossum.app`). No organization ID needed — the base URL identifies the org.

See **What can you do with this?** below for more live-org prompts.

### Sessions with nobody to prompt

That prompt needs someone to answer it, so a session running unattended — `claude -p`,
an `--agent` run, a scheduled or cloud agent — cannot connect that way. Put the
credentials in the environment instead and the server connects on its first tool call:

```bash
export ROSSUM_TOKEN=<api-token>          # or ROSSUM_API_TOKEN
export ROSSUM_API_URL=https://elis.rossum.ai   # or ROSSUM_BASE_URL; a /api/v1 suffix is fine
```

Every MCP server the CLI spawns inherits these, so per-project settings work too
(`.claude/settings.json` → `env`). Details:

- **Interactive sessions do not need this.** With nothing set, behaviour is exactly as
  before: the first tool call asks for credentials.
- The token is **probed once**. If it is rejected the reason goes to stderr
  (`claude --debug`) and the session falls back to asking. A connection that *did* come
  from the environment may re-probe once if it is later invalidated by a 401 — a 401 on
  a single object is not proof the token expired — and latches shut if that fails.
- **`rossum_set_token` wins.** Connecting explicitly retires the environment path for the
  rest of the session, so a 401 surfaces as an error instead of quietly failing over to
  whatever org the environment names.
- **No variables set? The project folder is used** — see the next section.
- Only Rossum hosts (`*.rossum.ai`, `*.rossum.app`) are accepted from the environment,
  since nobody sees that URL before the token is sent to it. Use `rossum_set_token` for
  anything else.

### Connect from a project folder (Cowork, or no token in chat)

Some chat clients (Claude Cowork included) refuse a token pasted into the conversation.
For those, keep the token in an **rdc or prd2 project folder** and open Claude on that
folder. The MCP server reads the org URL and token from the project itself; nothing
goes into the chat and Claude never opens the credential file.

**1. Install one of the two tools** (one is enough):

- **rdc** — `rdc --version` should answer; keep it current with `rdc upgrade`.
- **prd2** — `pipx install project-rossum-deploy`, then `prd2 --version`.

**2. Set up the folder — once per org:**

| | Folder is new | Folder already has the project (e.g. cloned from git) |
|---|---|---|
| **rdc** | `rdc init` — asks for the env name, API URL, org ID and then the token (or `rdc init --env prod=https://<org>.rossum.app/api/v1:<org_id>`) | `rdc auth <env>` |
| **prd2** | `prd2 init`, then put `token: <token>` in `<org-folder>/credentials.yaml` | put `token: <token>` in `<org-folder>/credentials.yaml` |

`rdc init` offers a first sync at the end; decline it if you only need the connection.
The URL comes from `rdc.toml` (`api_base`) or `prd_config.yaml`; no other setting is
needed. Tokens live in `secrets/` (rdc) or `credentials.yaml` (prd2), which are
gitignored — every person sets up their own, on their own machine.

**3. Open Claude on the folder** and ask it to run `whoami`. With one env holding a
token it connects on its own; with several, say which: *"connect to `dev`"* (the rdc env
name, or the prd2 org folder).

**In Cowork**, the app runs one shared MCP server that does not know which folder a
session opened, so Claude passes it: *"connect to Rossum using the project folder"*
makes it call `rossum_set_token` with `project_dir` = the folder's path on your Mac.

**4. When the token expires**, refresh it in the same place: `rdc auth <env>`, or a new
`token:` line in `credentials.yaml`. Then start a new Claude session.

Why not just a `token.json` in the folder? The token already *is* a file on disk — this
reuses the two files the deployment tools manage, instead of adding a third that has no
`.gitignore` rule, no file permissions (rdc writes its file `0600`), and no refresh
command, and that a later `git add .` would happily commit. The server also sends the
token only to the `api_base` the project names, and only if that is a Rossum host.

## 🛠️ Work on an implementation

For real implementation work, pull a project to a local checkout with `prd2`, then let Claude work on the files:

```bash
prd2 pull <org-dir>          # needs prd2 + admin-role credentials (Rossum staff: a service token)
```

```
/rossum-sa:init-project-context    # teach Claude this checkout is a Rossum project
/rossum-sa:analyze           # find configuration errors
/rossum-sa:dead-code         # prune unused hooks, formulas, and rules
/rossum-sa:document          # generate a reference doc for the project
```

From here the full skill set applies — see **Skills** below. New to `prd2`? The autoloaded `prd-reference` knowledge covers install, config, and credentials — just ask Claude how to set it up.

## ⚡ Skills

### `rossum-sa`

| Skill | Description |
|-------|-------------|
| `/rossum-sa:write-sow` | Generate a Statement of Work from project requirements |
| `/rossum-sa:peer-review [document] [focus]` | Peer-review a SOW, solution design, effort estimate or project plan — main problems by deliverable on top, minor points listed below; re-review ("did they fix it?") and reply-to-author modes |
| `/rossum-sa:analyze [path]` | Check an implementation for configuration errors |
| `/rossum-sa:document [path]` | Produce a queue-focused reference document |
| `/rossum-sa:implement` | Plan and execute an integration project end-to-end |
| `/rossum-sa:refine-deployment [deploy-file] [impl-path]` | Enhance prd2 deploy files with target IDs and attribute overrides |
| `/rossum-sa:upgrade [path]` | Upgrade deprecated extensions to formula fields and bump old Python runtimes on function hooks to `python3.12` |
| `/rossum-sa:iterate [annotation-id]` | Prove a deliverable works — re-fire a hook/formula/rule against one annotation (a real one, or a generated test invoice) and check the result until the goal is met |
| `/rossum-sa:generate-test-invoice [case]` | Build a test invoice PDF from real Master Data Hub records that hits one exact case, upload it to a sandbox queue, and hand it to `iterate` |
| `/rossum-sa:test-behavioral-equivalence [path]` | Heavyweight, rarely needed: snapshot-replay-diff a whole implementation against a baseline env after a large upgrade. For one fix or feature, use `iterate` |
| `/rossum-sa:dead-code [path]` | Find unused hooks, formulas, rules, labels, and engines with a deterministic detector |
| `/rossum-sa:queue-engine-binding [mode] [queue-id]` | Bind queues to custom extraction engines — convert from generic, create engine-bound queues, attach to an existing engine, or revert |
| `/rossum-sa:evaluate-namings [path]` | Audit naming conventions across workspaces, queues, hooks, schema fields, and MDH datasets |
| `/rossum-sa:coding-best-practices [path]` | Review serverless hook functions (custom Python extensions) for code quality, security, and correctness |
| `/rossum-sa:init-project-context [path]` | Formerly `/rossum-sa:init-claude-md`. Generate a project-specific `CLAUDE.md` for a pulled prd2 project so future Claude Code sessions recognize it as a Rossum implementation |
| `/rossum-sa:coupa-bulk-replication [dataset]` | Bulk-replicate Coupa master data into Data Storage when import-hook timeouts block standard sync — resumable, sync writes, automatic token refresh |
| `/rossum-sa:render-export-template [hook-id] [annotation-id]` | Render a Custom Format Templating export hook against a real annotation to preview the exact file it outputs, then extract/edit/generate the Jinja2 template — legacy template export, not the Request Processor |
| `/rossum-sa:automation-report [queue-id-or-url]` | Diagnose what blocks queue automation and produce an actionable report with threshold, schema, and rule recommendations |
| `/rossum-sa:plugin-feedback [description]` | Report friction with this plugin as a sanitized, human-confirmed report — a GitHub issue, or an anonymous submission to the maintainers' private review queue (optionally with a contact email) |
| `/rossum-sa:b2brouter-reconciliation` | Prove whether every e-invoice B2Brouter handed to an importer hook actually landed in Rossum, exactly once — read-only, self-discovers scope from the org's own hooks |

## 📚 Autoloaded references

When `rossum-sa` is enabled, Claude automatically gets domain knowledge for:

- **Rossum platform** — queues, schemas, hooks, annotations, workflows
- **MongoDB** — query syntax, aggregation pipelines
- **Master Data Hub (MDH)** — matching, scoring, collections
- **Data Storage API** — CRUD, indexing, search
- **TxScript & Serverless Functions** — formula fields, extension development
- **SAP Integration** — connector setup, mapping
- **Workday Integration** — the Rossum-hosted SOAP connector: export/import hook wiring, the mapping DSL (`@{…}`, `$IF_SCHEMA_ID$`, `$FOR_EACH_SCHEMA_ID$`, `$DATAPOINT_MAPPING$`, `$FETCH_DOCUMENT_CONTENT$`), goods-vs-service line projection, master-data sync into MDH datasets
- **NetSuite Integration** — the SOAP connector (`svc/netsuite-v3`: search/getAll imports, upsert + File Cabinet export) and the new REST import (SuiteQL job hooks, Store template 56) with its current gaps, dataset shapes, SOAP-to-REST migration and Oracle's SOAP removal timeline
- **Export Pipeline (Request Processor)** — multi-stage API integration engine, SFTP export, auth, response handling
- **Coupa Integration Baseline (CIB)** — both baselines, through v3.1.0: schema, MDH matching, export pipeline, business rules, credit notes linked to their original invoice, e-invoicing queues and deployment scoping
- **prd2 CLI** — deployment and management commands
- **rdc CLI** — Rossum Deployment as Code, the newer prd2 alternative: points Claude at rdc's own `--help` and generated `CLAUDE.md`, plus the prd2 → rdc map, partial releases (`migrate --only @NAME`), per-env values and `--carry`; Claude picks rdc or prd2 from the project's root marker (`rdc.toml` vs `prd_config.yaml`)
- **Structured Formats Import (SFI)** — XML/JSON import setup, XPath/JMESPath selectors, e-invoicing (ZUGFeRD, X-Rechnung)
- **E-invoicing** — route chooser (B2Brouter extension, hosted upload import, plain SFI); B2Brouter importer setup, settings, mapping, validation display; French B2Brouter reporting jobs; Sproom intake
- **Approval workflows** — read-only workflow/step/run/activity API + the `reset` action, step modes & conditions, approver assignees (a paid, Rossum-configured feature)
- **Business rules & validation** — native Rules vs. the legacy Business Rules Validation extension, conditions, actions, automation blocking
- **Email Body Converter** — hosted webhook that turns email HTML bodies (and HTML/TXT attachments or uploads) into PDF documents for extraction — setup, full settings schema, regional availability, body-only email recipes
- **Delayed Document Confirmation** — the two Store hooks (templates 51/52) that re-run matching and automation on `to_review` documents once missing master data arrives: prerequisites (`reautomate` flag, `_last_modified_date`), settings and placeholders, the service collection, defects in older template copies
- **Parts library** — vetted, parameterized, composable building blocks (master-data import, matching, routing & export) the SA and Claude compose from instead of rebuilding; indexed by the `parts-index` pack

## 💡 What can you do with this?

More read-only prompts to run against a connected org:

**🕵️ Who's been busy?** — Pull a year of audit logs and surface suspicious activity patterns.
```
Connect to Rossum, pull all audit logs for the last year, and print a histogram
of user activity. Highlight suspicious patterns.
```

**🔗 Find broken hooks** — Audit your hook chains across all queues.
```
Connect to Rossum and list all hooks. Group them by queue and flag any that are inactive,
have no queues attached, or have a broken run_after chain.
```

**📊 Spot missing indexes** — Catch Data Storage performance problems before they bite.
```
Connect to Rossum and check all Data Storage collections. List their indexes and search
indexes, flag any missing __dynamic_index or duplicate/redundant indexes.
```

**🎯 Tune fuzzy matching** — Optimize MDH search scores with real data.
```
Connect to Rossum and find the $search query in the MDH matching extension. Verify and
calibrate the score thresholds against real data in the collection. Use at least 1000 samples.
```

**🔀 Detect schema drift** — Find fields that diverged across queues.
```
Connect to Rossum and compare schemas across all active queues. List fields that exist in
one schema but not another.
```

## 🔌 MCP tools (`rossum-api`)

The MCP server starts automatically when `rossum-sa` is enabled. Write and destructive tools require explicit user approval.

#### Connection

| Tool | Description |
|------|-------------|
| `rossum_set_token` | Authenticate with a Rossum environment (API token, username+password, or pasted curl connection string) |
| `rossum_whoami` | Show authenticated user, organization, and role |
| `rossum_get` | Read-only GET of any API resource without a dedicated tool (engines, labels, automation_blockers, …) |

#### Rossum API

| Tool | Description |
|------|-------------|
| `rossum_list_workspaces` | List workspaces |
| `rossum_get_workspace` | Get full workspace details |
| `rossum_list_queues` | List queues (filter by workspace, status) |
| `rossum_get_queue` | Get full queue details |
| `rossum_create_queue_from_template` | ✏️ Provision a self-contained queue from a queue template (creates a fresh schema and inbox with it, plus a fresh engine in the default next-gen mode) |
| `rossum_duplicate_queue` | ✏️ Clone a queue (deep-copies the schema, fresh inbox, shares the source's engine; `copy_*` switches for hooks/rules/permissions/…) |
| `rossum_patch_queue` | ✏️ Update a queue (name, automation settings, UI settings, workflow bindings, workspace/schema/hooks/users/engine references) |
| `rossum_delete_queue` | ⚠️ Delete a queue immediately (skips the 24h grace window), poll until gone, then cascade-delete its now-orphaned schema/inbox/engine unless shared with another queue |
| `rossum_get_automation_insights` | Queue automation analytics: rates, blockers, per-field statistics (compact digest by default, full payload cached) |
| `rossum_get_automation_projections` | Simulate automation at recalibrated confidence thresholds; degrades gracefully when the queue has too little reviewed data |
| `rossum_get_schema` | Get queue schema (datapoints, sections, tables); `out_file_path` writes the whole object to a local file and returns an envelope instead of the tree |
| `rossum_patch_schema` | ✏️ Update a schema (name, content, metadata); `content_file_path` reads the tree from a file (bare array or whole object) and every content write returns a `content_integrity` sent-vs-landed readback |
| `rossum_validate_schema` | Dry-run schema content validation (`POST /schemas/validate` — non-mutating despite being a POST; pass `schema_id` to enable engine-binding checks); accepts `content_file_path`; does **not** catch unknown keys — the API drops them silently on write |
| `rossum_list_schemas` | List all schemas |
| `rossum_create_engine_field` | ✏️ Create an engine field on a custom extraction engine — create it BEFORE adding the matching captured datapoint to the schema |
| `rossum_patch_engine_field` | ✏️ Update an engine field (label, type, subtype, pretrained seeding; `name` is immutable) |
| `rossum_delete_engine_field` | ⚠️ Delete an engine field — remove the matching schema datapoint first (the API 409s while referenced; the tool reports which schemas to edit) |
| `rossum_list_hooks` | List hooks/extensions (filter by queue, active) |
| `rossum_get_hook` | Get full hook details including code and config; `out_file_path` writes the whole object to a local file and returns an envelope (settings key count + sha256, code digest) instead of an object that can run to tens of thousands of tokens |
| `rossum_create_hook` | ✏️ Create a new hook (serverless function or webhook) incl. description, settings, and `secrets_schema` (declares secret key names — values are entered by a human in the UI). Pass hook source via `code_file_path` and settings via `settings_file_path` instead of inlining them; the response verifies what landed (`code_integrity`, `settings_integrity`) |
| `rossum_create_hook_from_template` | ✏️ Create a hook from a hook template (catalog) — template supplies the base, you supply name/queues/settings |
| `rossum_duplicate_hook` | ✏️ Clone an existing hook (created inactive; queues/secrets/dependencies copied only on request) |
| `rossum_delete_hook` | ⚠️ Delete a hook |
| `rossum_patch_hook` | ✏️ Update an existing hook (code, events, active, queues, settings, description, `secrets_schema` — never secret values). Pass hook source via `code_file_path` and settings via `settings_file_path` (settings object, `rossum_get_hook` dump, or prd2 `hook.json`); every settings write returns a `settings_integrity` sent-vs-landed readback with the settings stripped from the echo |
| `rossum_extract_export_template` | Pull a Custom Format Templating export template out of a hook's `export_configs` into editable text |
| `rossum_generate_export_settings` | Turn a local Jinja2 template into the `export_configs` settings block to push back |
| `rossum_generate_export_payload` | Generate an annotation's export payload (feeds the local render preview) |
| `rossum_generate_hook_payload` | Show the payload the platform would send a hook for any event/action, without executing it (credentials redacted) — answers "is field X actually in the payload?" instead of guessing |
| `rossum_list_hook_logs` | List hook execution logs (filter by hook, annotation, queue, status); `include_output=true` adds the hook's `print()` output and failure tracebacks, which are absent from `message` |
| `rossum_test_hook` | ✏️ Test a hook in isolation: auto-generate a payload (event/action) and execute it (dry-run; optional config override, which may come from `code_file_path`). Returns the payload alongside the result, whose `log` is the proof the code ran |
| `rossum_invoke_hook` | ⚠️ Invoke a hook for REAL with a custom payload (live execution — irreversible external side effects; not a dry-run like test) |
| `rossum_list_rules` | List business rules (filter by queue) |
| `rossum_get_rule` | Get full rule details (trigger_condition, actions, queues) |
| `rossum_create_rule` | ✏️ Create a new business rule (trigger_condition + actions) |
| `rossum_patch_rule` | ✏️ Update an existing rule (trigger_condition, enabled, actions, queues) |
| `rossum_delete_rule` | ⚠️ Delete a business rule |
| `rossum_list_rule_execution_logs` | List rule execution logs (filter by rule, queue, annotation, event, result, time) |
| `rossum_list_annotations` | List annotations in a queue (filter by status) |
| `rossum_search_annotations` | Search annotations across queues (filter by status, date range, workspace) |
| `rossum_search_annotations_advanced` | Content/field-value + full-text search via `POST /annotations/search` (MongoDB-subset `query` + `query_string`); read-only despite being a POST |
| `rossum_get_annotation` | Compact merged view: metadata + extracted fields + tables + resolved automation_blocker items + recent hook logs in one call. Caches raw payload to `.rossum-cache/annotations/<id>.json`. |
| `rossum_get_annotation_meta` | Raw annotation metadata only (status, timestamps, URLs) — use when you want the unprojected resource |
| `rossum_get_annotation_content` | Raw content tree (extracted data) — use when you need the unprojected nested structure; `schema_ids` returns only the named datapoints/tables |
| `rossum_patch_annotation` | ✏️ Update annotation status, metadata or `training_enabled` (confirm, reject, export, exclude from training). `metadata` is read-modify-write merged at the top level by default (the API itself replaces the whole dict) — pass `merge=false` for a raw replace |
| `rossum_copy_annotation` | ✏️ Copy an annotation (`POST /copy`) into a queue (`target_queue` required) — training copies, throwaway probes, duplicate handling. Carries metadata, content, positions, image and `confirmed_at`/`confirmed_by`; drops relations, document_relations and labels. Cross-queue you get the target schema (`target_status=importing`, which re-extracts) or the original content, not both — warns when it detects the hybrid |
| `rossum_move_annotation` | ✏️ Move an annotation to another queue (id or URL) — resolves and sends the target queue's schema, refuses `reviewing`/`importing`, needs `allow_unusual_status` for confirmed/exported/rejected. Plain move keeps content (formulas not re-evaluated); `reimport=true` re-extracts in the target queue, discarding content and human edits |
| `rossum_start_annotation` | ✏️ Start a review session (transitions to `reviewing`, locks to caller) |
| `rossum_cancel_annotation` | ✏️ Cancel a review session (releases the lock) |
| `rossum_confirm_annotation` | ⚠️ Confirm an annotation (`POST /confirm`) — transitions to exported/exporting/confirmed and FIRES THE EXPORT |
| `rossum_validate_content` | ✏️ Fire the hook chain via `content/validate` with specified actions |
| `rossum_upload_document` | ✏️ Upload a local document (PDF/image/etc.) into a queue via the modern async `/uploads` API; polls task→upload→annotation and returns the new annotation id |
| `rossum_refire_annotation` | ✏️ Inner-loop re-fire primitive (`mode=validate\|toggle\|reextract\|reupload`) with try/finally cancel, dedup auto-restore, and merged compact response; `reextract` re-imports in place (same annotation id) and is the preferred way to re-fire `initialize` hooks |
| `rossum_get_task` | 👁️ Retrieve an async task object (uses `?no_redirect=true` to read status instead of following the /tasks 303 to its result) |
| `rossum_delete_annotation` | ⚠️ Delete annotations (reversible soft-delete; optional irreversible purge with poll-to-purged) — cleanup for test/iteration loops |
| `rossum_update_annotation_content` | ✏️ Write field values via bulk content-operations (replace/add/remove); direct write, no review lock (best-effort status guard: refuses annotations past review and foreign reviewing sessions); compact result by default (`fields`/`view` params like `rossum_get_annotation`) |
| `rossum_apply_labels` | ✏️ Bulk add/remove labels across annotations in one call (label definitions must already exist — created in the UI or via raw `POST /labels`; list them via `rossum_get` path `/api/v1/labels`) |
| `rossum_get_document` | Get document metadata (filename, MIME type) |
| `rossum_list_connectors` | List export connectors (filter by queue) |
| `rossum_list_emails` | List emails (filter by queue, type) |
| `rossum_get_email` | Get full email details (subject, body, attachments) |
| `rossum_import_email` | ✏️ Simulate an inbound email via async `POST /emails/import` — imports a raw or constructed (subject/body/attachments) message into an inbox, runs the full `email.received` pipeline, and returns the created email + annotation/document ids; for testing Email Body Converter, `email_header:*`/`email_body:*` fields, and no-attachment bounce handling |
| `rossum_list_email_threads` | List email threads (filter by queue) |
| `rossum_create_email_template` | ✏️ Create an email template (rejection/custom notification subject + body, scoped to a queue) |
| `rossum_patch_email_template` | ✏️ Update an email template (subject, message, automate, recipients, queue) |
| `rossum_delete_email_template` | ⚠️ Delete an email template |
| `rossum_render_email_template` | Render a template to its final subject + body for preview (POST but read-only — renders, does not send) |
| `rossum_list_groups` | List available user roles (groups) and their IDs |
| `rossum_list_users` | List organization users |
| `rossum_create_user` | ✏️ Create a new user in the organization |
| `rossum_patch_user` | ✏️ Update a user — assign queues, change role (groups), rename, or deactivate (`is_active=false`); queue/group lists replace, not add |
| `rossum_list_audit_logs` | Query audit logs (admin only) — filter by object, action, username and time range; reports `archive_not_loaded` plainly (`recent_only=true` skips archived records) |
| `rossum_retrieve_archived_audit_logs` | ✏️ Load archived audit-log records (`POST /audit_logs/retrieve`) so the list can return them — scoped to an object or ≤31 days, polls the task; loaded records stay for 7 days and count against the org's limit |
| `rossum_list_configuration_changelog` | Config version history for hooks/schemas/queues/rules/templates/triggers/workspaces — who changed what, when (admin only) |

#### Data Storage

| Tool | Description |
|------|-------------|
| `data_storage_healthz` | Check API reachability |
| `data_storage_list_collections` | List collections |
| `data_storage_find` | Query documents with filter/projection/sort |
| `data_storage_aggregate` | Run MongoDB aggregation pipelines |
| `data_storage_list_indexes` | List collection indexes |
| `data_storage_list_search_indexes` | List Atlas Search indexes |
| `data_storage_insert` | ✏️ Insert one or more documents into a collection |
| `data_storage_update_one` | ✏️ Update first document matching a filter |
| `data_storage_update_many` | ✏️ Update all documents matching a filter |
| `data_storage_replace_one` | ✏️ Replace first document matching a filter |
| `data_storage_delete_one` | ⚠️ Delete first document matching a filter |
| `data_storage_delete_many` | ⚠️ Delete all documents matching a filter |
| `data_storage_bulk_write` | ✏️ Perform multiple write operations atomically |
| `data_storage_create_index` | ✏️ Create a database index |
| `data_storage_create_search_index` | ✏️ Create an Atlas Search index |
| `data_storage_drop_index` | ⚠️ Drop a database index |
| `data_storage_drop_collection` | ⚠️ Drop a collection and all its indexes |
| `data_storage_rename_collection` | ⚠️ Rename a collection |
| `data_storage_drop_search_index` | ⚠️ Drop an Atlas Search index |

✏️ = write (requires approval) · ⚠️ = destructive (requires approval)

## 🧪 Running from a local checkout (feature branch)

To test a feature branch before it's published to the marketplace, clone the repo and point Claude Code at the plugin directory with `--plugin-dir`.

```bash
git clone -b <feature-branch> https://github.com/rossumai/claude-marketplace.git rossum-claude-plugin

claude --plugin-dir rossum-claude-plugin/plugins/rossum-sa
```

## 📄 License

[MIT](LICENSE) © Rossum
