---
name: coupa-baseline-reference
description: "Coupa Integration Baseline (CIB), also called AP Base — Complete Reference & Working Guide. Pre-configured Rossum-to-Coupa AP invoice processing solution, covering both baselines in production — CIB 1.x (one workspace, two taxation queues) and CIB 2.0 and later (two baseline queues, an E-invoicing Inbox and country queues: BE/PL/FR/DE in v2.0; + IT (FatturaPA) and MX (CFDI 4.0) from v2.1.0; + RO (RO-CIUS) from v2.2.0; + US (header-level taxation) from v3.0.0; + RS/NO/DK/AE from v3.1.0 — 14 workspaces, 15 queues; documented through v3.1.0). Covers schema structure, data imports, MDH matching, native business rules, credit notes linked to their original invoice, the export pipeline, e-invoice ingestion and routing, Coupa status sync, and how to scope a 2.0 deployment down by removing unused country queues or e-invoicing entirely. Use when building, adjusting, scoping, troubleshooting, or explaining any aspect of a Coupa integration built on the CIB baseline, including when it is referred to as AP Base."
user-invocable: false
---

# Coupa Integration Baseline (CIB) Reference

This skill contains the complete knowledge of the Coupa Integration Baseline (CIB) — the pre-configured Rossum solution for Coupa AP invoice processing. For complete details, see [reference.md](reference.md).

**CIB and AP Base are the same thing.** The baseline is now also called **AP Base** (also written "AP base"), and the two names are used interchangeably. Treat anything said about AP Base as being about CIB. The shipped objects keep the CIB name: hook and rule names end in ` (CIB)`, and the release repository and the deploy tool say CIB. So search a live org or a pulled tree for `CIB`, never for `AP Base`.

**Two baselines are in production and an organisation runs one or the other** — CIB 2.0 is a fresh install only, with no in-place upgrade path from 1.x. **Establish which one you are looking at before answering anything about a live org**; section 0 of the reference gives the detection table. v3.0.0 renamed the baseline workspace and queues (`Queue Templates`, `Line level taxation template`, `Header level taxation template`) and changed behaviour a customisation can depend on; v3.1.0 dropped the order numbers from the workspace names (`Belgium`, not `2. Belgium`) — section 0 lists the renames. Content tagged `[1.x]` or `[2.0]` applies to that baseline only; untagged content — the schema, the MDH cascades, the formula logic — applies to both.

**The released baseline lives in the public repo [rossumai/rossum-coupa-integration](https://github.com/rossumai/rossum-coupa-integration)** — branch `master`, a prd2 tree under `cib-org/default/` (its `CHANGELOG.md` lists changes per version; from v3.0.0 its `docs/` folder is published as the AP Base documentation at [rossumai.github.io/rossum-coupa-integration](https://rossumai.github.io/rossum-coupa-integration/)). Read it there when the question is about the baseline itself: a CIB-shaped tree in the working directory is only as current as its last `prd2 pull` — a customer project carries customizations on top of whichever version it installed, and an old pull of a baseline org may predate the latest release. Files are named after the objects this reference names, in the standard prd2 layout (see `prd-reference`), so list the tree and pick by name — `gh api "repos/rossumai/rossum-coupa-integration/git/trees/master?recursive=1" --jq '.tree[].path'` — then read one with `gh api "repos/rossumai/rossum-coupa-integration/contents/<path>?ref=master" -H "Accept: application/vnd.github.raw"`, or pull a local clone first. For a specific customer's implementation, that customer's project files are the source of truth.

Use this knowledge when:
- Building a new Coupa integration from the CIB baseline
- Scoping a CIB 2.0 deployment to what the customer actually uses — removing unused country queues, or e-invoicing altogether (section 2)
- Adjusting or extending an existing CIB implementation
- Troubleshooting matching, export, e-invoice routing, or validation issues
- Explaining CIB architecture, data flow, or field logic
- Reviewing CIB configuration for correctness
