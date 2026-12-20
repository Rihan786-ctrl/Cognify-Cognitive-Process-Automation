from app.schemas import RAGResponse, RAGSource
from app.services.llm_service import generate_answer, validate_generated_guidance
from app.services.knowledge_service import search_knowledge_base


def ask_knowledge_base(question: str, top_k: int = 3) -> RAGResponse:
    results = search_knowledge_base(query=question, top_k=top_k)
    if not results:
        return RAGResponse(
            answer="I could not find relevant support information.",
            sources=[],
        )

    context = "\n\n".join(
        f"Source: {result.source}\nContent:\n{result.content}"
        for result in results
    )
    generated_answer = generate_answer(
        question=question,
        context=context,
        trusted_facts="No payment verification, ticket creation, or network action was performed.",
    )
    answer, _ = validate_generated_guidance(generated_answer, context)
    return RAGResponse(
        answer=answer,
        sources=[
            RAGSource(source=result.source, similarity=result.score)
            for result in results
        ],
    )
