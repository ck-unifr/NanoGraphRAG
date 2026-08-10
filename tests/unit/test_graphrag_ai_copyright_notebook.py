"""人工智能版权 GraphRAG 笔记本回归测试。"""

from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

pydantic = pytest.importorskip("pydantic")
llama_index_core = pytest.importorskip("llama_index.core")
graph_store_types = pytest.importorskip("llama_index.core.graph_stores.types")
llama_index_llms = pytest.importorskip("llama_index.core.llms")
pytest.importorskip("pyvis")

PrivateAttr = pydantic.PrivateAttr
Document = llama_index_core.Document
EntityNode = graph_store_types.EntityNode
MockLLM = llama_index_llms.MockLLM


PROJECT_ROOT = Path(__file__).resolve().parents[2]
NOTEBOOK_FILE = PROJECT_ROOT / "notebooks" / "graphrag_ai_copyright.ipynb"


def test_notebook_starts_with_complete_graphrag_learning_guide() -> None:
    """首个代码单元前应完整说明架构、构图流程和查询时序。"""
    notebook = json.loads(NOTEBOOK_FILE.read_text(encoding="utf-8"))
    cells = notebook["cells"]
    first_code_index = next(
        index for index, cell in enumerate(cells) if cell["cell_type"] == "code"
    )
    introduction = "\n".join(
        "".join(cell["source"])
        for cell in cells[:first_code_index]
        if cell["cell_type"] == "markdown"
    )

    assert first_code_index >= 5
    assert "## Graph RAG 问答方法" in introduction
    assert "### 系统结构图" in introduction
    assert "### 构图流程图" in introduction
    assert "### 问答时序图" in introduction
    assert introduction.count("```mermaid") == 3
    assert "flowchart TB" in introduction
    assert "flowchart TD" in introduction
    assert "sequenceDiagram" in introduction
    for component in (
        "PropertyGraphIndex",
        "GraphRAGExtractor",
        "hierarchical_leiden",
        "GraphRAGStore",
        "GraphRAGQueryEngine",
    ):
        assert component in introduction


def _load_cells() -> dict[str, str]:
    """按单元标识读取笔记本代码。"""
    notebook = json.loads(NOTEBOOK_FILE.read_text(encoding="utf-8"))
    return {
        cell["id"]: "".join(cell["source"])
        for cell in notebook["cells"]
        if cell["cell_type"] == "code"
    }


def _execute_definitions(source: str, namespace: dict[str, Any]) -> None:
    """只执行代码单元中的类和函数定义。"""
    tree = ast.parse(source)
    definitions = [
        node
        for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    module = ast.Module(body=definitions, type_ignores=[])
    exec(
        compile(module, str(NOTEBOOK_FILE), "exec", dont_inherit=True),
        namespace,
    )


def _execute(source: str, namespace: dict[str, Any]) -> None:
    """按独立笔记本单元的语义执行代码。"""
    exec(
        compile(source, str(NOTEBOOK_FILE), "exec", dont_inherit=True),
        namespace,
    )


@pytest.fixture(scope="module")
def notebook_symbols() -> dict[str, Any]:
    """加载测试需要的笔记本定义，不执行数据和 API 单元。"""
    cells = _load_cells()
    namespace: dict[str, Any] = {
        "__name__": "graphrag_notebook_test",
        "OUTPUT_DIR": PROJECT_ROOT / "data" / "output",
        "GLM_API_KEY": "test-glm-api-key",
        "GLM_API_BASE": "https://open.bigmodel.cn/api/paas/v4/",
    }

    _execute(cells["ebf73ecc"], namespace)
    _execute(cells["3b3d8ab3"], namespace)
    _execute(cells["8b3ea872"], namespace)
    _execute(cells["5bf5fe0c"], namespace)
    _execute(cells["f0aa63ce"], namespace)
    _execute(cells["bc21785d"], namespace)
    _execute(cells["7d708ebd"], namespace)
    _execute(cells["1828e559"], namespace)
    _execute_definitions(cells["11f175a6"], namespace)
    _execute_definitions(cells["5da8e4ea"], namespace)
    _execute_definitions(cells["0ff2562b"], namespace)
    return namespace


def test_glm_model_configuration(notebook_symbols: dict[str, Any]) -> None:
    """模型名称、端点和思考模式应符合 GLM API 配置。"""
    extraction_llm = notebook_symbols["EXTRACTION_LLM"]
    query_llm = notebook_symbols["QUERY_LLM"]

    assert notebook_symbols["EXTRACTION_MODEL"] == "glm-4.7-flash"
    assert notebook_symbols["QUERY_MODEL"] == "glm-4.7"
    assert isinstance(extraction_llm, notebook_symbols["OpenAILike"])
    assert extraction_llm.api_base == "https://open.bigmodel.cn/api/paas/v4/"
    assert extraction_llm.metadata.context_window == 200_000
    assert extraction_llm.metadata.is_chat_model is True
    assert extraction_llm.metadata.is_function_calling_model is True
    assert extraction_llm.additional_kwargs == {
        "extra_body": {"thinking": {"type": "disabled"}}
    }
    assert query_llm.additional_kwargs == {
        "extra_body": {"thinking": {"type": "enabled"}}
    }


class ScenarioLLM(MockLLM):
    """为知识抽取测试提供确定性结果。"""

    _scenario: str = PrivateAttr()

    def __init__(self, scenario: str) -> None:
        super().__init__()
        self._scenario = scenario

    async def astructured_predict(
        self,
        output_cls,
        prompt,
        llm_kwargs=None,
        **prompt_args,
    ):
        del prompt, llm_kwargs
        text = prompt_args["text"]

        if self._scenario == "failure" or (
            self._scenario == "partial" and "失败正文" in text
        ):
            raise RuntimeError("Error code: 402 - Insufficient Balance")

        if self._scenario == "empty":
            return output_cls()

        return output_cls(
            entities=[
                {
                    "name": "甲公司",
                    "type": "组织",
                    "description": "发布人工智能系统",
                },
                {
                    "name": "乙法案",
                    "type": "法律法规",
                    "description": "规范训练数据使用",
                },
            ],
            relationships=[
                {
                    "source": "甲公司",
                    "target": "乙法案",
                    "relation": "引用",
                    "description": "文章明确说明甲公司引用乙法案",
                }
            ],
        )


def _make_extractor(symbols: dict[str, Any], scenario: str):
    return symbols["GraphRAGExtractor"](
        llm=ScenarioLLM(scenario=scenario),
        extract_prompt=symbols["KG_TRIPLET_EXTRACT_TMPL"],
        max_paths_per_chunk=5,
        num_workers=1,
    )


def test_all_extraction_failures_raise_original_cause(
    notebook_symbols: dict[str, Any],
) -> None:
    """全部请求失败时，应在构图前报告真实原因。"""
    extractor = _make_extractor(notebook_symbols, "failure")
    documents = [
        Document(text="失败正文一", metadata={"title": "文章一"}),
        Document(text="失败正文二", metadata={"title": "文章二"}),
    ]

    with pytest.raises(notebook_symbols["GraphExtractionError"]) as error_info:
        notebook_symbols["build_graph"](documents, extractor)

    message = str(error_info.value)
    assert "知识抽取全部失败（2/2）" in message
    assert "Insufficient Balance" in message
    assert "文章一" in message
    assert "账户余额" in message


def test_extraction_failure_does_not_pollute_node_metadata(
    notebook_symbols: dict[str, Any],
) -> None:
    """内部失败诊断不应成为输入节点或后续实体的业务属性。"""
    extractor = _make_extractor(notebook_symbols, "failure")
    document = Document(text="失败正文", metadata={"title": "失败文章"})

    with pytest.raises(notebook_symbols["GraphExtractionError"]):
        asyncio.run(extractor.acall([document]))

    assert document.metadata == {
        "title": "失败文章",
        graph_store_types.KG_NODES_KEY: [],
        graph_store_types.KG_RELATIONS_KEY: [],
    }


def test_partial_extraction_failure_keeps_successful_graph(
    notebook_symbols: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """部分失败时，应保留成功文章的实体和关系。"""
    extractor = _make_extractor(notebook_symbols, "partial")
    documents = [
        Document(text="失败正文", metadata={"title": "失败文章"}),
        Document(text="成功正文", metadata={"title": "成功文章"}),
    ]

    _, store = notebook_symbols["build_graph"](documents, extractor)
    entity_count, relation_count, _ = notebook_symbols["graph_statistics"](store)

    assert entity_count == 2
    assert relation_count == 1
    assert {
        node.properties.get("title")
        for node in store.graph.nodes.values()
        if isinstance(node, EntityNode)
    } == {"成功文章"}
    output = capsys.readouterr().out
    assert "知识抽取部分失败（1/2）" in output
    assert "Insufficient Balance" in output


def test_successful_empty_extraction_is_reported_separately(
    notebook_symbols: dict[str, Any],
) -> None:
    """模型正常返回空结果时，不应伪装成可视化错误。"""
    extractor = _make_extractor(notebook_symbols, "empty")
    documents = [Document(text="没有领域实体", metadata={"title": "空文章"})]

    with pytest.raises(
        notebook_symbols["EmptyKnowledgeGraphError"],
        match="未生成任何实体",
    ):
        notebook_symbols["build_graph"](documents, extractor)


def test_successful_extraction_preserves_graph_behavior(
    notebook_symbols: dict[str, Any],
) -> None:
    """正常抽取仍应生成原有实体和关系。"""
    extractor = _make_extractor(notebook_symbols, "success")
    documents = [Document(text="甲公司引用乙法案", metadata={"title": "文章"})]

    _, store = notebook_symbols["build_graph"](documents, extractor)
    entity_count, relation_count, statistics = notebook_symbols["graph_statistics"](
        store
    )

    assert entity_count == 2
    assert relation_count == 1
    assert set(statistics["实体类型"]) == {"法律法规", "组织"}


def test_visualization_still_generates_standalone_html(
    notebook_symbols: dict[str, Any],
    tmp_path: Path,
) -> None:
    """有效图谱仍应生成可独立打开的交互页面。"""
    extractor = _make_extractor(notebook_symbols, "success")
    _, store = notebook_symbols["build_graph"](
        [Document(text="甲公司引用乙法案")],
        extractor,
    )

    output_file = notebook_symbols["visualize_graph"](
        store,
        tmp_path / "graph.html",
    )
    page = output_file.read_text(encoding="utf-8")
    entity_names = {
        node.name
        for node in store.graph.nodes.values()
        if isinstance(node, EntityNode)
    }

    assert output_file.exists()
    assert "new vis.DataSet" in page
    assert entity_names == {"甲公司", "乙法案"}


def test_visualization_rejects_empty_graph(
    notebook_symbols: dict[str, Any],
    tmp_path: Path,
) -> None:
    """空图保护应保持原有行为。"""
    store = notebook_symbols["GraphRAGStore"]()

    with pytest.raises(ValueError, match="图谱没有可视化实体"):
        notebook_symbols["visualize_graph"](store, tmp_path / "empty.html")
