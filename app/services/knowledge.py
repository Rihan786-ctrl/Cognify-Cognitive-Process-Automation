import json
import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from app.services.intents import SupportIntent


STOP_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "can",
    "do",
    "for",
    "from",
    "have",
    "i",
    "in",
    "is",
    "it",
    "me",
    "my",
    "of",
    "on",
    "or",
    "please",
    "the",
    "this",
    "to",
    "you",
    "your",
}


class KnowledgeArticle(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    intent: SupportIntent
    keywords: list[str]
    answer: str


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", text.lower().replace("wi-fi", "wifi"))
        if token not in STOP_WORDS
    }


class KnowledgeBase:
    def __init__(self, path: Path | None = None) -> None:
        knowledge_path = path or (
            Path(__file__).resolve().parents[2]
            / "data"
            / "knowledge_base"
            / "faqs.json"
        )
        with knowledge_path.open(encoding="utf-8") as file:
            records = json.load(file)
        if not isinstance(records, list):
            raise ValueError(f"Knowledge base must contain a JSON list: {knowledge_path}")
        self.articles = [KnowledgeArticle.model_validate(record) for record in records]

    def search(self, query: str, intents: list[SupportIntent]) -> list[KnowledgeArticle]:
        query_terms = _tokens(query)
        ranked: list[tuple[int, str, KnowledgeArticle]] = []
        for article in self.articles:
            keyword_terms = set().union(*(_tokens(keyword) for keyword in article.keywords))
            title_terms = _tokens(article.title)
            answer_terms = _tokens(article.answer)
            score = (
                3 * len(query_terms.intersection(keyword_terms))
                + 2 * len(query_terms.intersection(title_terms))
                + len(query_terms.intersection(answer_terms))
            )
            if article.intent in intents:
                score += 2
            if score:
                ranked.append((score, article.id, article))

        ranked.sort(key=lambda result: (-result[0], result[1]))
        return [article for _, _, article in ranked]
