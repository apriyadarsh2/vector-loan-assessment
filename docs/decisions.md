# Architecture Decision Record

Owner: P1. One entry per decision that would be expensive to reverse.

---

### ADR-001 — TypedDict for LangGraph state, Pydantic for domain objects

**Context.** The brief asks for Pydantic v2 validation and a LangGraph state with reducers. LangGraph supports a Pydantic model as the state schema, but then every superstep revalidates and reserialises the whole model, and reducers on a Pydantic root model are awkward.

**Decision.** `LoanState` is a `TypedDict` with `Annotated[..., reducer]` fields. The objects inside it (`Applicant`, `AffordabilityResult`, `EvidenceSummary`, `RecommendationPackage`) are Pydantic v2 models.

**Consequence.** Real validation at the boundaries where data enters, cheap merging in between. A malformed fixture fails at load time rather than halfway through a run.

---

### ADR-002 — Reducers only where concurrent writes are possible

**Context.** Over-applying reducers hides genuine ownership conflicts; under-applying them causes `InvalidUpdateError`.

**Decision.** Reducers on `node_trace`, `timestamps`, `branch_status` (written concurrently by the two branches) and on `decision_reasons`, `required_actions` (accumulated across sequential nodes). Every other key is written by exactly one node and carries no reducer.

**Consequence.** If a future change makes two nodes write the same unreduced key, LangGraph raises immediately instead of silently dropping a write.

---

### ADR-003 — The router decides; the edge only reads

**Context.** Routing logic could live in the conditional-edge function.

**Decision.** `risk_router` is a real node that writes `route` and a reason to state. `route_after_risk` is a two-line lookup.

**Consequence.** The routing decision appears in the trace, in the logs and in the recommendation package, and is unit-testable without executing the graph. Costs one extra superstep.

---

### ADR-004 — `defer=True` on `merge_evidence`

**Context.** Both branches are currently one node each, so a plain fan-in already runs the merger exactly once.

**Decision.** Set `defer=True` anyway.

**Consequence.** The join stays correct when P3 or P4 later expand a branch into several nodes of unequal length — a change neither of them should have to coordinate with P1.

---

### ADR-005 — Failures are state, not exceptions

**Context.** A raised exception inside a node aborts the run and produces no output package.

**Decision.** No node raises. Each reports a status and an explicit reason; `merge_evidence` and `risk_router` route on it.

**Consequence.** Every scenario, including every failure mode, reaches `package_output` and produces an explainable result. The cost is that node authors must handle their own errors rather than letting them propagate.

---

### ADR-006 — `risk_score` stays `None` when evidence is incomplete

**Context.** It is tempting to score whatever evidence arrived and flag it as low-confidence.

**Decision.** Incomplete evidence produces `risk_band = "INCOMPLETE"` and `risk_score = None`.

**Consequence.** A partial analysis can never be mistaken for a whole one downstream, and the absence of a score is visible in the package. This is the single most important safety property of the design.

---

### ADR-007 — Evidence quality outranks the risk band in routing

**Context.** An application could look low-risk on the half of the analysis that succeeded.

**Decision.** The router checks conflicts, branch availability and extraction confidence **before** it looks at the band.

**Consequence.** A degraded run is never auto-recommended. Asserted by `test_routing.py` for every failure mode.

---

### ADR-008 — Policy lives in YAML, not in Python

**Context.** Thresholds are P5's to own and will be re-tuned repeatedly.

**Decision.** All thresholds in `policy/policy.yaml`, read through `load_policy()`, which returns `Decimal` and rejects YAML floats.

**Consequence.** P5 re-tunes without a Python change, no lending threshold is hard-coded in the orchestration layer, and the policy version travels in every output package. One more file to keep in sync.

---

### ADR-009 — The diagram is generated, never drawn

**Context.** A hand-maintained diagram drifts from the code within weeks.

**Decision.** `scripts/export_diagram.py` renders Mermaid from the compiled graph; CI runs it with `--check` and fails on a stale file.

**Consequence.** `docs/stategraph.mmd` is a generated artifact and must not be hand-edited.

---

### ADR-010 — Failure injection through state, not monkey-patching

**Context.** The failure paths need test coverage without patching internals, which would stop working the moment P2–P6 replace the stubs.

**Decision.** `state["failure_injection"]` carries entries shaped `"<node>"` or `"<node>:timeout"`; every node honours it, and the integration contract asks real implementations to keep honouring it.

**Consequence.** The failure-path tests keep working against real modules. The field is empty on every production run.

---

### ADR-011 — Node overrides instead of editing the graph

**Context.** Five people replacing stubs in one file is a merge-conflict generator.

**Decision.** `compile_graph(overrides)` takes `{node_name: callable}`; an unknown name raises `KeyError`. Merging is a one-line change to `DEFAULT_NODES`.

**Consequence.** P2–P6 develop and test against the real graph without touching `graph.py`, so the topology has a single author.

---

### ADR-012 — Colab notebook is a runner, not a second copy of the code

**Context.** A notebook containing its own copy of the logic drifts from the repository immediately.

**Decision.** `notebooks/vector_f1_colab.ipynb` clones the repository, installs `requirements.txt` and imports `f1`. It contains no business logic.

**Consequence.** The notebook cannot go stale, and a team member can point it at their own feature branch by changing one variable.

---

### ADR-013 — The recommendation package carries assumptions, evidence and trace

**Author:** P6. **Status:** additive schema change — needs P1 sign-off at merge (label `schema-change`). **Date:** 2026-12-21.

**Context.** The P6 package schema the brief asks for is *route, decision reasons, evidence summary, assumptions, policy version, node trace, disclaimer*. The `RecommendationPackage` model (defined in `state.py`, commented `OWNER: P6`) already carried route, reasons, policy version and disclaimer, but not the illustrative **assumptions**, a projection of the merged **evidence**, or the node **trace**.

**Decision.** Add three fields to `RecommendationPackage`, all defaulted so the change is backward-compatible:
`assumptions: tuple[str, ...] = ()`, `evidence: Optional[dict] = None`, `trace: tuple[str, ...] = ()`. `package_output` populates them: assumptions are read from `policy.yaml` (so they cannot drift from the thresholds actually used), evidence is `evidence_summary.model_dump()` (Decimals already stringified by the merger, so no float enters the package), and trace is the ordered node names from `node_trace`.

**Consequence.** The package now contains the full schema the rubric lists, and the demo renders it directly. Because the fields are additive and defaulted, every existing construction of the model and all prior tests stay valid (191 tests pass). As this model lives in `state.py`, the change is flagged `schema-change` for P1's review per the integration process, even though the model is P6-owned.
