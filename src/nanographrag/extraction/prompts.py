"""Central prompt and ontology definitions for knowledge extraction."""

from __future__ import annotations

from dataclasses import dataclass

from nanographrag.models import TextChunk


@dataclass(frozen=True)
class Ontology:
    """Allowed graph labels supplied to both the prompt and validator."""

    entity_types: tuple[str, ...]
    relationship_types: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.entity_types or not self.relationship_types:
            raise ValueError("ontology types must not be empty")
        if len(set(self.entity_types)) != len(self.entity_types):
            raise ValueError("ontology entity types must be unique")
        if len(set(self.relationship_types)) != len(self.relationship_types):
            raise ValueError("ontology relationship types must be unique")


AI_COPYRIGHT_ONTOLOGY = Ontology(
    entity_types=(
        "组织",
        "人物",
        "法律法规",
        "法律案件",
        "概念",
        "政府机构",
        "人工智能系统",
    ),
    relationship_types=(
        "提起诉讼",
        "作为被告",
        "监管",
        "支持",
        "训练使用",
        "隶属于",
        "引用",
        "反对",
    ),
)


EXTRACTION_SYSTEM_PROMPT = """你是知识图谱信息抽取器。严格依据输入文本返回 JSON，\
不得补充外部事实，也不得输出 JSON 之外的内容。"""


def build_extraction_prompt(
    chunk: TextChunk,
    ontology: Ontology = AI_COPYRIGHT_ONTOLOGY,
    max_relationships: int = 20,
) -> str:
    """Render the single source of truth for structured extraction."""

    entity_types = "、".join(ontology.entity_types)
    relationship_types = "、".join(ontology.relationship_types)
    return f"""从以下人工智能版权、治理或知识产权文本中抽取实体和关系。

约束：
1. 实体类型只能是：{entity_types}
2. 关系类型只能是：{relationship_types}
3. 最多返回 {max_relationships} 条关系。
4. 关系的 source 和 target 必须精确使用 entities 中的 name。
5. 没有明确证据时返回空数组，不要猜测。

只返回以下 JSON 对象：
{{
  "entities": [{{"name": "...", "type": "...", "description": "..."}}],
  "relationships": [
    {{"source": "...", "target": "...", "type": "...", "description": "..."}}
  ]
}}

文本：
--------------------
{chunk.text}
--------------------"""


QUERY_ENTITY_SYSTEM_PROMPT = """识别问题中用于查询知识图谱的实体名称。\
只返回 JSON 对象，不补充解释。"""


def build_query_entity_prompt(question: str) -> str:
    return (
        "从问题中提取明确出现的机构、人物、法律、案件、概念或 AI 系统名称。"
        '只返回格式 {"entities": ["名称"]}；无法识别时返回空数组。\n\n'
        f"问题：{question.strip()}"
    )
