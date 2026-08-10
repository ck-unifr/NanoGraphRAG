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
| `web/` | Map HTTP and RQ transports to existing use cases | FastAPI, Valkey/RQ |
| `frontend/` | Render question, graph, readiness, and build states | Same-origin HTTP only |
| `docker/`, `compose.yaml` | Package and connect four least-privilege services | Docker runtime |

Business modules depend on small `Protocol` contracts. Concrete HTTP, database, and
queue clients are created only in `application.py`, `cli.py`, or `web/dependencies.py`.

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

## Web request boundaries

Nginx is the only published service. It serves immutable Vite assets and proxies
same-origin `/api/` requests to one Uvicorn process. FastAPI validates strict
Pydantic schemas, attaches a request ID, and maps expected failures to a stable
error envelope. Synchronous question answering runs through a bounded AnyIO thread
bridge; capacity exhaustion fails immediately rather than creating an unbounded queue.

Graph builds are fixed RQ jobs, never user-selected functions or paths. The API
acquires an owner-token Valkey lock before enqueueing. One worker listens only to
`graph-build` with `JSONSerializer`; terminal status releases only the matching lock.
If the worker dies, the lock TTL provides eventual recovery.

For JSON, the worker builds an unpredictable same-directory staging graph, validates
it, flushes it, and publishes with `os.replace`. A failed build deletes staging and
preserves the previous target bytes. API requests create a fresh store so a published
snapshot becomes visible without restarting the process. Neo4j retains transactional
upsert semantics. The Web stack rejects `memory` because API and worker are separate
processes.

The committed `frontend/openapi.json` must equal FastAPI's generated schema.
`openapi-typescript` derives frontend declarations, while the runtime client still
validates untrusted JSON before returning typed values.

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
