# Data licence

The files in this folder are not covered by the repository's MIT licence, which covers its code.

`methanol-synthesis-pre1966.json.gz` is derived from the methanol synthesis pre-1966 knowledge graph
(`graphs/methanol-synthesis-pre1966`) of [SCALE](https://github.com/trace-ai-org/scale), by SCALE contributors,
licensed under the Creative Commons Attribution 4.0 International licence (CC-BY-4.0,
https://creativecommons.org/licenses/by/4.0/), as SCALE's `REUSE.toml` declares for its graphs.

Changes: only the graph's structure is kept (record IDs and labels, link IDs, ends and types, the schema's
hierarchies and vocabularies, and a few categorical fields), converted to GRAPH's terms by
`benchmarks/methanol-synthesis-pre1966/export.py`. Names, statements, quotes and measured values are left out. The
record IDs are SCALE's own and name the publications they come from; the data is not anonymized. The snapshot's
`origin` field names the SCALE commit it was made from.

`expected.json` holds SCALE's query engine's answers to the benchmark's patterns (row counts and digests), computed
from the same graph, under the same licence.

Attribution: SCALE contributors, methanol synthesis pre-1966 knowledge graph, https://github.com/trace-ai-org/scale,
CC-BY-4.0.
