---
name: onto-builder
description: "Build a formal domain ontology (OWL 2 DL / Turtle) from a glossary, standard, terminology table, textbook, or reference spreadsheet using a domain-agnostic pipeline with an ingest front-end: auto-extract classes, instances and relations from CSV/JSON/coded tables, then scope and competency questions, corpus anchoring, TBox construction, reasoning-based validation and repair, ABox population, DL inference, competency-question acceptance, and export plus a self-contained HTML report. Use when asked to create an ontology, knowledge graph schema, or formal domain model from reference materials or a terminology table; to turn ontology engineering into a repeatable method; or when the user mentions ontology, OWL, RDF, description logic, or competency questions and wants a runnable, verifiable result."
agent_created: true
---

# Onto Builder — 领域本体工程流水线

## Purpose

Build a verifiable, formal domain ontology from authoritative reference material,
following a domain-agnostic methodology. The core paradigm is **LLM proposes,
formal tools judge**: generate candidate ontology from anchored corpus, then let a
description-logic reasoner check consistency and expose counterexamples. The skill
ships a pure-standard-library engine (no third-party dependencies), so results run
offline and stay auditable. All domain knowledge lives in a `data.json` package;
the engine contains none.

## When to use

- The user provides a glossary / standard / terminology table / textbook / reference
  spreadsheet and asks for an ontology or knowledge-graph schema from it.
- The user wants to productize the ontology-engineering *method* (not a specific domain).
- The user mentions OWL / RDF(S) / 描述逻辑 / 能力问题 / 领域本体 and wants a runnable,
  verifiable deliverable rather than prose.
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

### Steps 1–7 — run the engine on the data package

1. (Optional) Review/adjust the generated `DATA.json`; or copy
   `assets/data_template.json` and fill it by hand for non-table sources.
2. Run the full pipeline:
   ```bash
   python scripts/run.py DATA.json OUTPUT_DIR [report.html]
   ```
   This produces `ontology.ttl`, `run_summary.json`, and a self-contained HTML report.
3. Verify: all CQ must show PASS and `verify.consistent` must be `true` in
   `run_summary.json`. If any CQ fails, fix the data package (see troubleshooting).

To inspect/check only, the engine modules are importable:
`onto_engine.py` (Ontology, Reasoner, sparql_select, to_turtle, build_from_data,
accept, injection_check), `build.py` (orchestrator), `render_report.py` (HTML).

## Building the data package

Follow `references/data_contract.md` for every field. In brief:

- `meta`: domain name, namespace IRI, source_label, description.
- `classes`: `{id,parent,label,desc}` tree; top-level `parent:null`; single inheritance.
- `object_properties`: `{id,domain,range,label,transitive}`.
- `data_properties`: `{id,domain,datatype,label}`.
- `disjoint`: `[[a,b],...]` semantically exclusive class pairs — essential for error detection.
- `instances`: `{id,class,label,data}`; add `hasSource` to each where possible.
- `relations`: `[[prop,subject,object],...]`.
- `competency_questions`: `{id,zh,meaning,sparql,expect,inference}`.
- Optional `demo_injection`: demonstrates the validate-and-repair loop.
- Optional `display.timeline`: renders a phase timeline for process-type ontologies.

Read `references/methodology.md` for the reasoning behind each step, the seven-step
closed loop, and the common pitfalls before designing the schema.

## Workflow

0. **Ingest (when a terminology table is provided)** — run `ingest.py` (simple CSV or
   declarative spec) to auto-extract classes/instances/relations from the anchored
   corpus; choose a sensible slice and `cap_per_group_class`; verify CQ pass. Then
   review the generated data package before formal build.
1. **Scope & CQ first** — clarify domain boundary and granularity; write 8–15
   competency questions with SPARQL and expected answers.
2. **Anchor corpus** — extract terminology with sources; build the allowed vocabulary;
   never invent terms absent from the corpus.
3. **Build TBox** — class hierarchy, object/data properties with domain/range,
   disjoint axioms, transitive properties. Keep within the OWL DL decidable subset.
4. **Validate & repair** — run the reasoner; use `demo_injection` to exercise the
   detect→repair→re-verify loop; require consistency before continuing.
5. **Populate ABox** — instances and relations with `hasSource`; keep the graph connected.
6. **Infer & accept** — run CQ; all must pass. For "direct relation" questions set
   `inference:false` to avoid transitive-closure pollution.
7. **Export & report** — Turtle OWL 2 DL + self-contained HTML. State the boundary:
   the lightweight reasoner is not HermiT/Pellet; import the TTL into Protégé for full DL reasoning.

## Troubleshooting

- CQ fails → check domain/range definitions and whether ABox relations are connected.
- "direct neighbor" question returns all successors → set `inference:false` on that CQ.
- Injected conflict not detected → ensure injection uses a class disjoint with the
  instance's correct class; the engine stacks it via `extra_classes`.
- Unsatisfiable class → a class inherits from two disjoint classes; fix the hierarchy.
- Need full OWL DL reasoning → export TTL to owlready2/HermiT; respect DL subset constraints.

## Resources

- `scripts/ingest.py` — **Step 0 front-end**: terminology table → data.json (simple CSV or spec mode).
- `scripts/onto_engine.py` — domain-agnostic DL engine (Ontology, Reasoner, SPARQL, Turtle).
- `scripts/build.py` — pipeline orchestrator (build → validate → accept → export).
- `scripts/render_report.py` — self-contained HTML report generator.
- `scripts/run.py` — one-command entry point (build + report).
- `references/ingest_guide.md` — ingest modes, spec fields, expression syntax.
- `references/methodology.md` — seven-step methodology, principles, pitfalls, DL mapping.
- `references/data_contract.md` — complete data.json field specification.
- `assets/data_template.json` — blank starter template.
