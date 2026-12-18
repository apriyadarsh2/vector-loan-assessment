<!--
GENERATED FILE - DO NOT EDIT BY HAND.
Produced by `python scripts/export_diagram.py` from the compiled LangGraph.
-->

# Vector F1 - StateGraph

Generated directly from the compiled graph, so it always matches the code.

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	validate_intake(validate_intake)
	extract_documents(extract_documents)
	affordability_analysis(affordability_analysis)
	credit_history_analysis(credit_history_analysis)
	merge_evidence(merge_evidence<hr/><small><em>defer = True</em></small>)
	risk_scorer(risk_scorer)
	risk_router(risk_router)
	auto_recommendation(auto_recommendation)
	additional_checks(additional_checks)
	human_review(human_review)
	request_documents(request_documents)
	package_output(package_output)
	__end__([<p>__end__</p>]):::last
	__start__ --> validate_intake;
	additional_checks --> package_output;
	affordability_analysis --> merge_evidence;
	auto_recommendation --> package_output;
	credit_history_analysis --> merge_evidence;
	extract_documents --> affordability_analysis;
	extract_documents --> credit_history_analysis;
	human_review --> package_output;
	merge_evidence --> risk_scorer;
	request_documents --> package_output;
	risk_router -.-> additional_checks;
	risk_router -.-> auto_recommendation;
	risk_router -.-> human_review;
	risk_router -.-> request_documents;
	risk_scorer --> risk_router;
	validate_intake -.-> extract_documents;
	validate_intake -.-> request_documents;
	package_output --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

Legend: solid arrows are unconditional edges, dotted arrows are conditional
edges. `merge_evidence` is marked `defer = True`, which holds the fan-in until
both analysis branches have settled.
