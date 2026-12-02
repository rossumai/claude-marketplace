---
name: rdc-reference
description: rdc (Rossum Deployment as Code) CLI pointer pack — the newer alternative to prd2 for keeping a Rossum org's configuration as files. Says where the authoritative rdc documentation lives (the binary's own `--help` and the CLAUDE.md that `rdc init` writes into every project), how to tell an rdc project from a prd2 project, the prd2 → rdc command map, partial releases (`rdc migrate --only` and its @NAME release files under releases/), which per-env values `migrate` keeps and how `--carry` changes that, the MCP token connection, and how the rossum-sa skills apply to an rdc tree. Use whenever the working directory has an rdc.toml, or the user mentions rdc, rdc sync, rdc migrate, a release file, overlay.toml, _index.md, or rdc:// refs.
user-invocable: false
---

# rdc (Rossum Deployment as Code) Reference

`rdc` is a single-binary CLI that keeps a Rossum org's configuration as plain files under
`envs/<env>/` and reconciles them with the remote. It replaces prd2's pull / push / deploy with
`rdc sync` and `rdc migrate`.

This pack is short on purpose: rdc documents itself, and a copy of its flags goes stale with every
release.

## Where the truth lives

- **`rdc --help` and `rdc <command> --help`.** The help is complete and written for agents (it
  has a "Without a terminal" section). Read a command's help before you use a flag you have not
  used in this session, and trust it over this page. Check the version with `rdc --version`; this
  page was checked against rdc 0.18.0.
- **The project's `CLAUDE.md`.** `rdc init` writes it, and every later `rdc init` refreshes only
  its `rdc:` marked regions. It covers the project layout, editing recipes, testing with
  `testkit/`, deletes, conflicts, what never to edit, and the env table with each env's credential
  suffix. Read it first. Text outside the `rdc:` regions belongs to the project team.

## Which tool owns this project?

Decide from the files, never from habit. Running the wrong tool against a project corrupts its
state or does nothing useful.

| Marker at the project root | Tool | Load |
|---|---|---|
| `rdc.toml` + `envs/` + `.rdc/` | **rdc** | this pack |
| `prd_config.yaml` (+ `<org>/<subdir>/` dirs with `_[<id>]` file names) | **prd2** | `prd-reference` |

Never run `prd2` in an rdc project or `rdc` in a prd2 project. If both markers exist, ask the user
which one is authoritative.

## What writes where

- **`rdc sync <env>` writes to the remote** — without flags it pulls and pushes. Run
  `rdc sync <env> --dry-run` first and ask before the real run (the plugin's MCP instructions say
  the same).
- **Read-only against the remote:** `rdc sync <env> --dry-run` and `rdc sync <env> --no-push`.
  `--no-push` still rewrites local files.
- **Never pass these on your own:** `--allow-deletes`, `--conflict`, `--allow-recreate`. Each one
  decides something the user owns. `--yes` never allows deletes.
- `rdc migrate` and `rdc doctor` make **no remote calls** but rewrite local files. Preview with
  `--dry-run` and review with `git diff`.
- **rdc enforces no promotion order.** If the project has one (for example dev → test → prod), it
  is written in the project's own docs.
- Claude's shell has no terminal, so rdc answers its own prompts: conflicts go to
  `.rdc/conflicts/<env>/` and keep the local file, and pending deletes make `sync` fail. Report
  these to the user.

## prd2 → rdc

| Task | prd2 | rdc |
|---|---|---|
| Project marker | `prd_config.yaml` | `rdc.toml` (`[envs.<env>]` with `api_base`, `org_id`) |
| Download remote state | `prd2 pull <dir>` | `rdc sync <env> --no-push` |
| Upload local edits | `prd2 push <dir>` | `rdc sync <env>` (both ways) or `--no-pull` (push only) |
| Preview | push diff prompt | `rdc sync <env> --dry-run` |
| Promote env → env | `prd2 deploy run <deploy_file>` (remote) | `rdc migrate <src> <tgt>` (local files) → `git diff` → `rdc sync <tgt>` |
| Promote part of an env | deploy file listing objects | `rdc migrate <src> <tgt> --only <selector>` (see below) |
| Per-env differences | deploy-file `attribute_override` | `envs/<tgt>/overlay.toml` + `envs/<tgt>/overlay/<relpath>` code files |
| Cross-env object pairing | deploy-file `targets` ids | automatic by slug; exceptions in `.rdc/mapping.toml` |
| File naming | `Name_[<id>].json` | `<slug>.json` (slug from the object's `name`) |
| Object references | API URLs | `rdc://<kind>/<slug>` |
| New object | `Name_[].json` placeholder | a JSON file with no lockfile entry |
| Delete object | `prd2 purge` / delete + push | delete the file, then `rdc sync <env> --allow-deletes` |
| Credentials | `credentials.yaml` / `ROSSUM_*` | `$RDC_TOKEN_<ENV>`, or `rdc auth <env>` → `secrets/<env>.secrets.json` |

## Partial releases: `migrate --only`

- `rdc migrate <src> <tgt> --only <kind>/<slug>` migrates only the matching objects. It is
  repeatable, and `*` matches within one segment (`hooks/*`, `schemas/cost-*`, `*/invoices`).
- A selector that matches nothing is an error. Related objects are **not** added: a queue's schema
  must be listed on its own.
- **`--only @<name>` reads the selectors from `releases/<name>.txt`**, one per line. Blank lines
  and lines that start with `#` are skipped. A comment after a selector on the same line breaks
  that selector (verified on 0.18.0). rdc reads only selectors from the file: flags or manual steps
  written in it are a project convention, so pass the flags yourself.
- When the project has a `releases/` folder, read its README before you prepare a release.

## Values `migrate` keeps per env

- By default the target keeps its own score thresholds, inbox `email_prefix`, and queue automation
  fields (`automation_enabled`, `automation_level`, `quality_spot_check_percentage`). A new object
  omits them, so server defaults apply.
- `--carry score-thresholds|email-prefixes|automation|all` takes them from the source instead. A
  value in the target's `overlay.toml` overrides both. Carrying `email-prefixes` changes the target
  inbox's address, and mail to the old address is no longer delivered.
- `--mirror` also deletes target objects the source lacks (as local file removals). It refuses
  when a prune would delete a live queue or engine and create a similar one. For a renamed object,
  record the rename in `.rdc/mapping.toml`; `rdc doctor` does this.

## Credentials and the MCP server

rdc looks for a token in this order: `$RDC_TOKEN_<ENV>` (the env name in upper case, every
non-alphanumeric character replaced by `_`), an unexpired token in `secrets/<env>.secrets.json`,
then `$RDC_USER_<ENV>` + `$RDC_PASS_<ENV>`. When a token is missing or expired, ask the user to run
`! rdc auth <env> --browser`, so the token never enters the conversation. Never put a token on a
command line.

The MCP server reuses the cached token when the session is opened in the project. It connects on
its own when only one env has a token; otherwise, and always in Cowork, call `rossum_set_token`
with `project_dir=<project path>` (plus `project_env=<env>` when several envs have one).

## How the rossum-sa skills apply to an rdc tree

The analysis skills read files and work on `envs/<env>/` once paths are translated: `<slug>.json`
instead of `Name_[<id>].json`, `rdc://` refs instead of URLs, ids from `_index.md` or the
lockfile. Code lives in sidecar files (`hooks/<slug>.py`, `rules/<slug>.py`,
`queues/<q>/formulas/<field_id>.py`); the JSON carries no code body.

After a direct API write (any `rossum_patch_*` / `rossum_create_*` call), the change is not in the
snapshot. `rdc sync <env> --no-push` brings it in; otherwise the next sync treats it as remote
drift.

| Skill | In an rdc project |
|---|---|
| `refine-deployment` | prd2 deploy files only. rdc's equivalents are `overlay.toml`, `.rdc/mapping.toml` and release files — edit those directly. |
| `init-project-context` | Not needed: `rdc init` writes `CLAUDE.md`. Put project notes outside its `rdc:` regions; a refresh keeps them. |
| `dead-code` | Point `detect.py` at `envs/<env>/` — hooks, rules, labels and orphan formulas work. **Engines are a false positive:** the detector matches queue → engine by the numeric id in an API URL, and rdc writes `"engine": "rdc://engines/<slug>"`, so every engine is reported unused. Check engines by hand against `_index.md`. |
| `iterate` | Works unchanged — it drives annotations through the MCP. Push code changes with `rdc sync <env>` instead of `prd2 push`. |
