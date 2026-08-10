"""Opt-in Neo4j adapter smoke test with targeted cleanup."""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import pytest

from nanographrag.application import create_graph_store
from nanographrag.config import AppConfig, find_project_root
from nanographrag.models import Entity, ExtractionResult, Relationship

pytestmark = pytest.mark.integration


def test_neo4j_round_trip() -> None:
    if os.getenv("RUN_NEO4J_INTEGRATION") != "1":
        pytest.skip("set RUN_NEO4J_INTEGRATION=1 to use the configured Neo4j database")
    pytest.importorskip("neo4j")
    root = find_project_root(Path(__file__).resolve())
    config = AppConfig.from_env(env_file=root / ".env", project_root=root)
    suffix = uuid4().hex
    source = Entity(name=f"NanoGraphRAG source {suffix}", type="组织")
    target = Entity(name=f"NanoGraphRAG target {suffix}", type="概念")
    store = create_graph_store(config, backend="neo4j")

    try:
        store.write(
            ExtractionResult(
                entities=(source, target),
                relationships=(Relationship(source=source.name, target=target.name, type="引用"),),
            )
        )
        restored = store.get_entity(source.id)
        assert restored is not None
        assert restored.name == source.name
    finally:
        # Integration cleanup targets only IDs created by this test.
        with store.driver.session(database=store.database) as session:  # type: ignore[attr-defined]
            session.run(
                "MATCH (entity:Entity) WHERE entity.id IN $ids DETACH DELETE entity",
                ids=[source.id, target.id],
            )
        store.close()
