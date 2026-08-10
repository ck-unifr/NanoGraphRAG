# Extending NanoGraphRAG

Extensions implement a small protocol and are passed to a pipeline. No registry,
global setting, or framework subclass is required.

## Add a loader

```python
from nanographrag.models import Document


class ApiLoader:
    def load(self) -> list[Document]:
        records = fetch_records()
        return [
            Document(text=record["body"], metadata={"url": record["url"]})
            for record in records
        ]
```

Pass it as `loader=` to `GraphBuildPipeline`. A loader should validate its source,
return stable metadata, skip unusable records, and never call an LLM.

## Change the ontology or prompt

```python
from nanographrag.extraction import LLMKnowledgeExtractor, Ontology

ontology = Ontology(
    entity_types=("产品", "公司"),
    relationship_types=("生产", "收购"),
)
extractor = LLMKnowledgeExtractor(client, ontology=ontology)
```

`build_extraction_prompt()` is centralized in `extraction/prompts.py`. Keep prompt
labels and `Ontology` labels synchronized; the extractor rejects unknown labels
before they reach storage.

## Replace the model provider

Implement the `CompletionClient` method:

```python
class LocalClient:
    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        json_mode: bool = False,
        thinking: str | None = None,
    ) -> str:
        return local_model.generate(system=system, prompt=prompt, json=json_mode)
```

Extraction and query models are separate objects, so a fast structured-output model
can be used for extraction and a stronger model for final answer generation.

## Add a graph backend

Implement `GraphStore` from `graph/store.py`: `write`, `get_entity`,
`find_entities`, `neighborhood`, `stats`, `clear`, and `close`. Required behavior:

1. Treat a fragment write atomically.
2. Preserve deterministic IDs and reject missing relationship endpoints.
3. Parameterize all database queries.
4. Enforce retrieval limits before returning `GraphContext`.
5. Add contract tests modeled on `tests/unit/test_graph_store.py`.

Add backend construction to `application.create_graph_store`; business modules do
not need to change.

## Replace retrieval or generation

`QuestionAnsweringPipeline` accepts any object with `retrieve(question)` and any
object with `generate(question, context)`. This supports vector-plus-graph retrieval,
community summaries, reranking, answer citations, or deterministic evaluation while
keeping storage and ingestion unchanged.

## Add configuration

Define and parse a typed field in `config.py`, document it in `.env.example`, and
pass it from the CLI or application factory into the owning module. Avoid reading
environment variables inside business logic; this is what makes unit tests isolated.
