"""Grounded answer generation from an explicit graph context."""

from __future__ import annotations

from typing import Protocol

from nanographrag.llm import CompletionClient
from nanographrag.models import Answer, GraphContext

NO_CONTEXT_ANSWER = "知识图谱中没有找到足够的信息来回答该问题。"

ANSWER_SYSTEM_PROMPT = """你是严谨的图谱问答助手。只能依据给定图谱上下文回答；
不得使用外部知识或编造事实。上下文不足时应明确说明。"""


class AnswerGenerator(Protocol):
    def generate(self, question: str, context: GraphContext) -> Answer:
        """Generate an answer grounded in the supplied context."""


class GroundedAnswerGenerator:
    """Generate one concise answer with GLM's reasoning mode enabled."""

    def __init__(
        self,
        client: CompletionClient,
        no_context_answer: str = NO_CONTEXT_ANSWER,
    ) -> None:
        if not no_context_answer.strip():
            raise ValueError("no_context_answer must not be empty")
        self.client = client
        self.no_context_answer = no_context_answer.strip()

    def generate(self, question: str, context: GraphContext) -> Answer:
        question = question.strip()
        if not question:
            raise ValueError("question must not be empty")
        if context.is_empty:
            return Answer(
                question=question,
                text=self.no_context_answer,
                context=context,
            )
        prompt = f"""问题：
{question}

知识图谱上下文：
{context.to_prompt_text()}

请用清晰、准确的中文回答问题。合并重复信息，说明主体及关系；
只使用上述上下文，不补充外部事实。"""
        text = self.client.complete(
            prompt,
            system=ANSWER_SYSTEM_PROMPT,
            thinking="enabled",
        )
        return Answer(question=question, text=text, context=context)
