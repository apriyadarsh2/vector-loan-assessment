# Deliverable H — Why Single-Pattern Designs Are Weaker for F1

**Project:** Vector · F1 — AI-Powered Loan Application Credit Assessment
**Author:** P6 — Outcomes, Packaging and Demo Owner
**Policy version at time of writing:** `0.1.0-educational`

> Educational prototype. Synthetic data only. No binding loan approval or rejection is produced.

---

## 1. The claim

F1 is a **hybrid** workflow — sequential intake, parallel analysis, router decision — with **Router as the primary pattern** (see [Deliverable A](deliverable_A.md)). This deliverable argues the converse: that each *single* pattern, used alone, fails to express something F1 genuinely requires, and that the failure is not cosmetic — in each case a single-pattern design would lose one of the safety properties the system exists to guarantee.

F1 has three irreducible requirements:

- **R1 — Validation must gate analysis.** An application missing mandatory fields or documents must never reach financial analysis. (A control, not an optimisation.)
- **R2 — The two analyses are independent.** Affordability and credit history read disjoint inputs and write disjoint outputs; neither consumes the other.
- **R3 — The result is one of four mutually exclusive next steps**, and *the choice must account for how complete the evidence is* — "looks low-risk" and "looks low-risk but half the analysis failed" must route differently.

Each pattern below satisfies some of R1–R3 and structurally cannot satisfy the rest.

---

## 2. Sequential only

**What it is.** One node after another: `validate → extract → affordability → credit → score → route → outcome → package`.

**What it gets right.** R1 is natural — validation simply precedes extraction.

**Where it fails for F1.**

- **R2 is misrepresented.** Affordability and credit history have no data dependency, but a sequential graph forces an order on them. That is not just the latency cost (in production these are the two slowest steps — one parses statements, the other calls a bureau). The worse cost is a *false contract*: an engineer reading `affordability → credit_history` reasonably assumes the second consumes the first, and a future change could make that true by accident. The parallel edge documents the independence structurally; a sequential edge actively lies about it.
- **No clean fan-in.** Without a parallel stage there is no `merge_evidence` join, which is the exact place the system decides whether *both* analyses actually delivered. Collapsing that into the sequential chain means the completeness check has no natural home — and R3's "account for evidence completeness" is where the system's most important safety property lives.

**Safety property lost:** the structural guarantee that a degraded run is visibly degraded before it is scored.

---

## 3. Parallel only

**What it is.** Fan every step out and merge at the end — run validation, extraction, affordability and credit history concurrently, then combine.

**What it gets right.** R2 is trivially satisfied.

**Where it fails for F1.**

- **R1 is impossible.** Parallelism cannot express "do not start analysis until validation passes". If validation runs *concurrently* with extraction and the branches, then financial analysis of an application missing its mandatory documents has already happened by the time validation reports the problem. The sequential gate is a **safety control**; a parallel-only design removes it. In our implementation the conditional edge out of `validate_intake` fails closed — only an explicit `intake_valid is True` proceeds — and that gate cannot exist without a sequential ordering.
- **No notion of "stop and ask".** Parallel-only has no way to short-circuit to `request_documents`; every stage runs on every application regardless of whether the inputs make sense.
- **R3's dispatch is unexpressed.** Merging is not the same as choosing one of four exclusive outcomes. A fan-in produces a combined object; it does not *decide*.

**Safety property lost:** validation-gates-analysis. Incomplete applications would be analysed anyway.

---

## 4. Router only

**What it is.** A single classifier dispatches each application directly to one of several handlers.

**What it gets right.** R3's "four exclusive outcomes" is the router's home ground.

**Where it fails for F1.**

- **It models no dependency and no fan-out.** A router dispatches; it does not sequence validation before extraction (R1) and does not run two independent analyses and recombine them (R2). With router alone there is no `merge_evidence`, so the router would be classifying on evidence whose *completeness it cannot verify*.
- **This breaks R3 specifically.** R3 is not merely "pick one of four" — it is "pick one of four *in a way that accounts for evidence completeness*". The merge step is precisely what lets the router distinguish **LOW** from **looks-low-but-a-branch-failed**, and those must route to `AUTO_RECOMMENDATION` and `HUMAN_REVIEW` respectively. A bare router has no merged evidence to read, so it would auto-recommend a half-failed run. That is the single most dangerous failure mode in a credit workflow, and router-only reintroduces it.

**Safety property lost:** evidence quality outranking the risk band. A degraded run could be auto-recommended.

---

## 5. Side-by-side

| Requirement | Sequential | Parallel | Router | **Hybrid (chosen)** |
|---|---|---|---|---|
| R1 — validation gates analysis | yes | **no** | **no** | **yes** |
| R2 — independent analyses run concurrently | **no** | yes | **no** | **yes** |
| R2 — independence is documented structurally | **no** | yes | n/a | **yes** |
| R3 — four mutually exclusive outcomes | **no** | **no** | yes | **yes** |
| R3 — completeness checked before routing | partial | **no** | **no** | **yes** |
| Failed branch cannot be auto-recommended | no | no | **partial** | **yes** |
| Every path reaches a controlled terminal state | partial | **no** | partial | **yes** |

No single column is all "yes". The hybrid is the only design where every requirement and every safety property holds, because each pattern is used *only* where it is the right tool: sequential for the dependency-and-gate, parallel for the independent analyses, router for the exclusive decision.

---

## 6. Why Router is nonetheless the *primary* pattern

Among the three, Router is primary because the business question F1 exists to answer is *"what should happen to this application next?"*, and that answer is one of four mutually exclusive actions. The sequential and parallel stages exist to make that one choice **defensible**: validation so the router never classifies an incomplete file, and parallel analysis plus `merge_evidence` so the router can tell a complete low-risk picture from a half-failed one. Everything upstream serves the decision — which is exactly what makes the router the structural centre and the other two patterns its support.

This is also why the four outcome nodes and `package_output` (P6's components) sit where they do: they are the controlled terminal state the router dispatches into, and they are what turns "four exclusive outcomes" from a routing abstraction into four concrete, explainable, non-committal results — see [Deliverable G](deliverable_G.md).

---

## 7. Trade-offs the hybrid accepts

- **Orchestration complexity.** Reducers and fan-in semantics are the price of real parallelism. Mitigated by keeping the reducer set to the few keys written concurrently and covering each with a test that fails loudly if a reducer is removed.
- **More nodes than a single parameterised handler.** Four outcome nodes rather than one, but each produces genuinely different required actions, and the graph diagram becomes self-documenting.
- **An extra superstep for the router node.** The router is a real node that writes `route` and a reason, rather than logic hidden in an edge ([ADR-003](decisions.md)). The cost is one superstep; the gain is that every decision is traced, logged and unit-testable without running the graph.

These costs are deliberate and bounded. The single-pattern alternatives are cheaper to draw and strictly weaker to run.
