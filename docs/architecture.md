# Architecture

NanoGraphRAG keeps the Graph RAG path explicit:

```text
Search -> clean CSV -> Document -> TextChunk -> ExtractionResult
       -> GraphStore -> GraphContext -> Answer
```

## Module boundaries

| Module | Responsibility | External I/O |
|---|---|---|
| `collection.py` | Search, fetch, deduplicate, export CSV | SerpAPI, web pages, YouTube |
| `ingestion/` | Validate CSV/text input and split documents | Local files |
| `extraction/` | Build prompts and validate model JSON | `CompletionClient` only |
| `graph/` | Upsert and retrieve graph data | Memory, JSON, or Neo4j |
| `rag/` | Resolve seed entities and generate grounded answers | Graph store and LLM ports |
| `pipeline.py` | Orchestrate modules and define batch failure rules | No direct external I/O |
| `application.py` | Select concrete adapters from configuration | Adapter construction |
| `cli.py` | Parse arguments and present results | Terminal |

Business modules depend on small `Protocol` contracts. Concrete HTTP and database
clients are created only in `application.py` or the CLI composition boundary.

## Domain invariants

- A `Document` and `TextChunk` cannot contain empty text.
- Document, chunk, entity, and relationship IDs are deterministic.
- Entity identity is the normalized, case-insensitive name, matching the notebooks.
- A relationship cannot be created unless both endpoint entities exist.
- Graph writes are idempotent; richer descriptions and new metadata are merged.
- Provenance URLs are accumulated and de-duplicated when entities merge.
- Retrieval is bounded by seed count, depth, and context entity count.
- Answer generation receives the exact `GraphContext` returned to the caller.

## Failure semantics

Collection records a status per URL so one failed page does not discard the batch.
CSV loading includes only successful, non-empty, de-duplicated rows.

Graph construction extracts every chunk before writing. With the default partial
mode, successful chunks are committed and failures are returned in `BuildReport`.
If all chunks fail, strict mode is enabled, or extraction succeeds without any
entities, no graph fragment is written and a specific exception is raised.

## Storage choices

`memory` is intended for tests and one-process experiments. `json` is the default
and persists an atomically replaced, versioned local graph without infrastructure.
`neo4j` uses parameterized Cypher and a single transaction per extracted fragment;
the driver is an optional dependency and is imported lazily.

JSON storage is not a concurrent database. Use Neo4j when multiple processes write
the graph, the dataset is large, or operational querying and indexing are required.

## Notebook relationship

The notebooks remain executable learning artifacts. Their reusable behavior is now
represented by production modules:

- `scrape_info.ipynb` maps to `collection.py` and `CsvDocumentLoader`.
- `graphrag_ai_copyright.ipynb` supplies the ontology, GLM model roles, structured
  extraction constraints, empty-graph checks, and grounded query behavior.

Notebook-specific community visualization remains an experiment. The package's
default retrieval path performs bounded subgraph retrieval and can use JSON or Neo4j.
