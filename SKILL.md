---
name: onto-builder
description: "Build a formal domain ontology (OWL 2 DL / Turtle) from a glossary, standard, terminology table, textbook, reference spreadsheet, or an existing RDF/OWL file using a domain-agnostic pipeline: ingest CSV/JSON/coded tables or import Turtle/RDF-XML/JSON-LD/N-Triples (with owl:imports), then scope and competency questions, corpus grounding, TBox construction (multiple inheritance, existential/universal/negated-existential/cardinality/hasValue restrictions, coverage axioms, equivalent defined classes, oneOf nominals, hasKey, property axioms: subPropertyOf/inverse/symmetric/transitive/chains/functional, class and property disjointness), external DL-safe rules materialization, uniqueness/key constraints, reasoning-based consistency validation and repair, OWL 2 profile boundary lint, ABox population, DL inference, competency-question acceptance, export to Turtle/RDF-XML/JSON-LD/N-Triples/Manchester/SHACL, third-party reasoner verification (owlready2 + HermiT/Pellet), domain-exporter plugins, and a self-contained HTML report. Use when asked to create an ontology, knowledge graph schema, event/process ontology (Allen interval algebra, process modeling), or formal domain model from reference materials, a terminology table, or existing RDF/OWL; to turn ontology engineering into a repeatable method; or when the user mentions ontology, OWL, RDF(S), description logic, SROIQ, DL-safe rules, SHACL, or competency questions and wants a runnable, verifiable result."
agent_created: true
---

# Onto Builder — 领域本体工程流水线

## Purpose

Build a verifiable, formal domain ontology from authoritative reference material,
following a domain-agnostic methodology. The core paradigm is **LLM proposes,
formal tools judge**: generate candidate ontology from source corpus, then let a
description-logic reasoner check consistency and expose counterexamples. The skill
ships a pure-standard-library engine (no third-party dependencies), so results run
offline and stay auditable. All domain knowledge lives in a `data.json` package;
the engine contains none.

## When to use

- The user provides a glossary / standard / terminology table / textbook / reference
  spreadsheet and asks for an ontology or knowledge-graph schema from it.
- The user wants an **event / process ontology** (e.g. order-fulfillment process
  modeling: atomic events, event ordering, Allen interval algebra, rule layer on top
  of a pure-DL ontology) built with a verifiable pipeline.
- The user wants to productize the ontology-engineering *method* (not a specific domain).
- The user mentions OWL / RDF(S) / 描述逻辑 / SROIQ / DL-safe 规则 / 能力问题 / 领域本体
  and wants a runnable, verifiable deliverable rather than prose.
- The user asks to extend an existing ontology built with this skill.

Do NOT use for: pure philosophy-of-ontology discussion, or a one-off chat answer with
no artifact requested.

## Quick start

**If the user gives you a terminology table / standard / glossary** (CSV, JSON, or a
coded enumeration), start with the ingest front-end (Step 0) to auto-generate the
data package, then run the engine. Only hand-author `data.json` when there is no
structured table to ingest.

### Step 0 — ingest a terminology table into a data package

```bash
# A) simple two-column CSV (term, parent[, code, definition, source]) — zero config
python scripts/ingest.py simple IN.csv DATA.json \
  --domain "..." --ns "http://example.org/x#" \
  --code-col code --def-col definition --verify

# B) coded / standard terminology via a declarative spec
python scripts/ingest.py spec SPEC.json DATA.json --source SRC.json --verify
```
`--verify` runs the reasoner + CQ acceptance immediately; exit code 0 means all CQ
pass and the ontology is consistent. See `references/ingest_guide.md` for spec
fields and expression syntax. The ingest engine contains NO domain constants —
everything is driven by the spec.

### Step 0b — import an existing RDF/OWL ontology

```bash
# Turtle / RDF-XML / JSON-LD / N-Triples → data.json（支持本地 owl:imports 合并）
python scripts/import_rdf.py ontology.ttl data.json --follow-imports --verify
```
Maps classes (multiple parents), restrictions (some/only/notSome/min/max/hasValue),
`equivalent`, `cover`, `oneOf`, `hasKey`, disjointness, property axioms, individuals and
assertions. Unsupported constructs are skipped with a `[warn] skipped ...` line — never
silently. See `references/data_contract.md` "从已有本体迁移".

### Steps 1–7 — run the engine on the data package

1. (Optional) Review/adjust the generated `DATA.json`; or copy
   `assets/data_template.json` and fill it by hand for non-table sources; or start
   from the worked examples: `examples/order-fulfillment/data.json` (event/process
   ontology with Allen interval algebra and DL-safe rules) or
   `examples/library/data.json` (a non-event library-loan ontology).
2. Run the full pipeline:
   ```bash
   python scripts/run.py DATA.json OUTPUT_DIR [report.html]
   # worked example:
   python scripts/run.py examples/order-fulfillment/data.json out_order report.html
   ```
   This produces `ontology.ttl`, `run_summary.json`, and a self-contained HTML report.
3. Verify: all CQ must show PASS, `verify.consistent` must be true and
   `validation.errors` / `validation.lint` should be empty in `run_summary.json`.
   Open-world hints live in `verify.warnings` and do not break consistency.
   If any CQ fails, fix the data package (see troubleshooting).

To inspect/check only, the engine modules are importable:
`onto_engine.py` (Ontology, Reasoner, sparql_select, to_turtle, build_from_data,
accept, injection_check), `build.py` (orchestrator), `render_report.py` (HTML).

## Building the data package

Follow `references/data_contract.md` for every field. In brief:

- `meta`: domain name, namespace IRI, source_label, description, optional `profile`
  (`DL` default / `EL` / `QL` / `RL` — advisory OWL 2 profile boundary lint).
- `classes`: `{id,parent,label,desc}` tree; top-level `parent:null`. Optional DL axioms:
  `parents:[...]` (multiple inheritance `C ⊑ A ⊓ B`), `restrictions:[...]`
  (`some` = ∃, `only` = ∀, `notSome` = ¬∃, `min`/`max`, `hasValue`), `cover:[A,B]`
  (`C ⊑ A ⊔ B`), `disjoint_with:[...]`, `equivalent:[...]` (defined class `C ≡ ⊓ restrictions`),
  `oneOf:[...]` (nominal class `C ≡ {a,b,…}`), `hasKey:[...]` (key constraint).
- `object_properties`: `{id,domain,range,label}` + optional `transitive`,
  `subPropertyOf`, `inverse`, `symmetric`, `asymmetric`, `irreflexive`,
  `functional`, `inverseFunctional`, `chains` (property chains).
- `data_properties`: `{id,domain,datatype,label}` + optional `functional`.
- `disjoint`: `[[a,b],...]` semantically exclusive class pairs — essential for error detection.
- Optional top-level layers: `disjoint_properties` (`[[p,q],...]`),
  `exclusive_property_groups` (e.g. Allen 13 instead of 78 pairwise axioms),
  `rules` (external DL-safe forward rules), `uniqueness_constraints` (key/value
  uniqueness, e.g. one position per object per time), `reasoning`
  (`unique_names` = UNA switch, `domain_range`, `all_value`).
- `instances`: `{id,class,label,data}`; `class` may be a **list** for multi-type
  assertions (or use `classes`); add `hasSource` to each where possible.
- `relations`: `[[prop,subject,object],...]`.
- `competency_questions`: `{id,zh,meaning,sparql,expect,inference}`.
- Optional `demo_injection`: demonstrates the validate-and-repair loop.
- Optional `display.timeline`: renders a phase timeline for process-type ontologies.

Hard conflicts (`verify.violations`, unsatisfiable classes) make `consistent=false`
and must be fixed. Open-world warnings (`verify.warnings`, e.g. an unwitnessed `∃`)
are **not** contradictions — they only report missing ABox evidence. See
`references/methodology.md` for the reasoning behind each step, the seven-step closed
loop (mapped onto the six-stage ontology-engineering flow), and common pitfalls.

## Workflow

0. **Ingest (when a terminology table is provided)** — run `ingest.py` (simple CSV or
   declarative spec) to auto-extract classes/instances/relations from the source
   corpus; choose a sensible slice and `cap_per_group_class`; verify CQ pass. Then
   review the generated data package before formal build.
1. **Scope & CQ first** — clarify domain boundary and granularity; write 8–15
   competency questions with SPARQL and expected answers.
2. **Ground corpus + normalize terms** — extract terminology with sources; build the
   allowed vocabulary; keep one label per concept (the validator reports
   same-label-different-id conflicts); never invent terms absent from the corpus.
3. **Build TBox** — class hierarchy (single or multiple parents), restrictions
   (∃/∀/¬∃/cardinality/hasValue), coverage axioms, property axioms (subPropertyOf /
   inverse / symmetric / transitive / chains / functional), disjointness; optional
   DL-safe rules and uniqueness constraints. Keep within OWL 2 DL (SROIQ(D)):
   cardinality, property disjointness and asymmetric/irreflexive/
   functional/inverseFunctional axioms only on **simple** roles — never on a
   transitive or chained role (validator lints; put them on the simple sub-role).
4. **Validate & repair** — the pipeline first runs `validate_data` (structural errors,
   term/lexical warnings, decidable-fragment lint) and then reasons. Use
   `demo_injection` to exercise the detect→repair→re-verify loop; require consistency
   and zero hard conflicts before continuing.
5. **Populate ABox** — instances (multiple types allowed) and relations with `hasSource`;
   keep the graph connected so existential restrictions get witnessed.
6. **Infer & accept** — run CQ; all must pass. The closure is computed once and reused
   (subclass, subproperty, inverse, symmetric, chains, transitivity, domain/range,
   ∀ propagation, rules). For "direct relation" questions set `inference:false` to
   avoid transitive-closure pollution (subproperty/inverse/rules still apply).
7. **Export & report** — Turtle OWL 2 DL (restrictions, equivalent classes, oneOf, hasKey,
   chains, union coverage, typed literals) + external layers as comments; self-contained
   HTML report with a validation-detail section (hard conflicts, open-world hints,
   decidable-fragment lint, rule table). For other formats run
   `python scripts/export_formats.py DATA.json OUT_DIR` (RDF/XML, JSON-LD, N-Triples,
   Manchester, SHACL shapes). Verify with a third-party reasoner:
   `python scripts/verify_external.py OUT_DIR/ontology.ttl --summary OUT_DIR/run_summary.json`
   (owlready2 + HermiT/Pellet; needs Java; degrades gracefully when unavailable).
   Domain-specific exporters belong in `plugins/` (`python scripts/plugin_api.py list`).

## Troubleshooting

- CQ fails → check the `missing`/`extra` diagnostics in the summary/report; check
  domain/range definitions and whether ABox relations are connected.
- "direct neighbor" question returns all successors → set `inference:false` on that CQ.
- Injected conflict not detected → ensure injection uses a class disjoint with the
  instance's correct class; the engine stacks it via `extra_classes` and keeps other
  declared classes when repairing.
- Unsatisfiable class → a class inherits from two disjoint classes, or has `some` and
  `notSome` on the same property/filler, or `min > max`; fix the hierarchy.
- Many open-world warnings (some/min/cover not witnessed) → add the missing relations
  or type the individual into a cover branch; these do not break consistency.
- `simple_role_violation` lint → a cardinality restriction or property disjointness is
  attached to a transitive/chained role; introduce a non-transitive "direct" role
  (e.g. `immediatelyBefore` under transitive `before`).
- `rule_not_dl_safe` lint → a rule variable only occurs in class atoms; add a relation
  atom binding it (or keep the rule out of materialization).
- `profile_violation` lint → a construct lies outside the declared `meta.profile`
  (EL/QL/RL); relax the profile to `DL` or simplify the axiom.
- `nominal_violation` / `key_violation` → an individual typed into a `oneOf` class is
  not in its enumeration, or two distinct individuals of a `hasKey` class share the same
  key values (both rely on UNA: `reasoning.unique_names`).
- Need full OWL DL reasoning → run `scripts/verify_external.py` (owlready2 + HermiT/Pellet);
  if Java/owlready2 is missing it reports `status=unavailable` and exits 2. Respect SROIQ
  constraints (simple-role lint).

## Resources

- `scripts/ingest.py` — **Step 0 front-end**: terminology table → data.json (simple CSV or spec mode).
- `scripts/import_rdf.py` — **Step 0b front-end**: RDF/OWL file (Turtle/RDF-XML/JSON-LD/NT,
  local `owl:imports`) → data.json.
- `scripts/onto_engine.py` — domain-agnostic DL engine (Ontology, Closure, Reasoner,
  validate_data, SPARQL, Turtle, accept, injection_check).
- `scripts/build.py` — pipeline orchestrator (validate → build → reason → accept → export).
- `scripts/export_formats.py` — multi-format export (Turtle/RDF-XML/JSON-LD/NT/Manchester/SHACL).
- `scripts/verify_external.py` — third-party reasoner verification (owlready2 + HermiT/Pellet).
- `scripts/plugin_api.py` + `plugins/` — domain-exporter plugin protocol + sample `csv_tables`.
- `scripts/render_report.py` — self-contained HTML report generator.
- `scripts/run.py` — one-command entry point (build + report).
- `references/ingest_guide.md` — ingest modes, spec fields, expression syntax.
- `references/methodology.md` — seven-step methodology, principles, pitfalls, DL mapping.
- `references/data_contract.md` — complete data.json field specification.
- `assets/data_template.json` — minimal starter template (backward compatible).
- `examples/order-fulfillment/data.json` — full event/process example (DL constructors,
  property axioms, Allen 13 exclusive group, DL-safe rules, uniqueness constraint, 12 CQ).
- `examples/library/data.json` — simple non-event example (library loan: class hierarchy,
  inverse/transitive/functional properties, 6 CQ).
- `tests/` — regression suites: `python -m unittest discover -s tests -v`
  (engine, advanced DL features, RDF import/export, external verify/plugins).
