from dataclasses import dataclass
from pathlib import Path

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


BASE_DIR = Path(__file__).resolve().parents[2]
KNOWLEDGE_DIR = BASE_DIR / "data" / "knowledge_base"


@dataclass(frozen=True)
class KnowledgeDocument:
    source: str
    content: str

    @property
    def title(self) -> str:
        for line in self.content.splitlines():
            if line.lower().startswith("title:"):
                return line.partition(":")[2].strip()
        return Path(self.source).stem.replace("_", " ").title()


@dataclass(frozen=True)
class KnowledgeSearchResult:
    source: str
    content: str
    score: float

    @property
    def title(self) -> str:
        return KnowledgeDocument(self.source, self.content).title


def load_documents(knowledge_dir: Path = KNOWLEDGE_DIR) -> list[KnowledgeDocument]:
    documents = []
    for file_path in sorted(knowledge_dir.glob("*.txt")):
        content = file_path.read_text(encoding="utf-8")
        if content.strip():
            documents.append(KnowledgeDocument(source=file_path.name, content=content))
    return documents


def search_knowledge_base(query: str, top_k: int = 3) -> list[KnowledgeSearchResult]:
    if top_k < 1:
        raise ValueError("top_k must be at least 1")

    documents = load_documents()
    if not documents:
        return []

    contents = [document.content for document in documents]
    vectorizer = TfidfVectorizer(
        lowercase=True,
        stop_words="english",
        ngram_range=(1, 2),
    )
    document_vectors = vectorizer.fit_transform(contents)
    query_vector = vectorizer.transform([query])
    if query_vector.nnz == 0:
        return []

    scores = cosine_similarity(query_vector, document_vectors).flatten()
    ranked_indices = sorted(
        (index for index, score in enumerate(scores) if score > 0),
        key=lambda index: (-scores[index], documents[index].source),
    )[:top_k]
    return [
        KnowledgeSearchResult(
            source=documents[index].source,
            content=documents[index].content,
            score=float(scores[index]),
        )
        for index in ranked_indices
    ]
