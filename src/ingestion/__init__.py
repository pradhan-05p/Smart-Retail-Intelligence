"""
Universal CSV ingestion, data-quality auditing, dataset registry and DuckDB
star-schema warehouse for the Smart Retail Intelligence Engine.

Lifecycle (see README "Data ingestion"):
    upload (streamed, size-limited)  ->  inspection (encoding, delimiter, header,
    sample, proposed column-role mapping)  ->  explicit ingest request (mapping +
    options)  ->  background job: parse -> validate -> optional cleaning ->
    profile -> star schema -> verification  ->  atomic publication of a new
    dataset version in the registry.

Modules are imported lazily by callers; this package has no import-time side effects.
"""
