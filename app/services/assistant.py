import re
from dataclasses import dataclass

from app.services.intents import SupportIntent
from app.services.knowledge_service import KnowledgeSearchResult, search_knowledge_base


INTENT_TERMS: dict[SupportIntent, set[str]] = {
    SupportIntent.CONNECTIVITY: {
        "internet",
        "wifi",
        "router",
        "modem",
        "connection",
        "disconnect",
        "disconnected",
        "offline",
        "outage",
        "signal",
        "down",
        "slow",
    },
    SupportIntent.PAYMENT: {
        "payment",
        "paid",
        "bill",
        "billing",
        "charge",
        "charged",
        "refund",
        "invoice",
        "due",
        "receipt",
        "transaction",
    },
    SupportIntent.ACCOUNT: {
        "account",
        "login",
        "password",
        "username",
        "profile",
        "email",
        "sign in",
    },
}
FOLLOW_UP_TERMS = {"it", "that", "same", "still", "also", "there", "they", "those"}
MAX_KNOWLEDGE_RESULTS = 3


@dataclass(frozen=True)
class AssistantResult:
    reply: str
    intents: list[SupportIntent]
    sources: list[KnowledgeSearchResult]
    used_context: bool

    @property
    def primary_intent(self) -> SupportIntent:
        return self.intents[0] if self.intents else SupportIntent.OTHER


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower().replace("wi-fi", "wifi")))


def classify_intents(message: str) -> list[SupportIntent]:
    tokens = _tokens(message)
    scores = {
        intent: len(tokens.intersection(terms))
        for intent, terms in INTENT_TERMS.items()
    }
    detected = [intent for intent, score in scores.items() if score > 0]
    return sorted(detected, key=lambda intent: (-scores[intent], intent.value))


def _is_contextual_follow_up(message: str) -> bool:
    tokens = _tokens(message)
    return len(tokens) <= 6 and bool(tokens.intersection(FOLLOW_UP_TERMS))


class LocalAssistant:
    def respond(self, message: str, previous_customer_messages: list[str]) -> AssistantResult:
        intents = classify_intents(message)
        used_context = False
        query = message

        if not intents and previous_customer_messages and _is_contextual_follow_up(message):
            previous_message = previous_customer_messages[-1]
            intents = classify_intents(previous_message)
            if intents:
                used_context = True
                query = f"{previous_message} {message}"

        sources = search_knowledge_base(query, top_k=MAX_KNOWLEDGE_RESULTS)
        if sources:
            answer = "\n\n".join(article.content for article in sources)
            if used_context:
                answer = f"Using the earlier details you shared:\n\n{answer}"
        else:
            answer = (
                "I couldn't find a matching answer in the local support documents. "
                "Could you tell me whether this is mainly a connectivity, payment, "
                "or account issue?"
            )

        limitation = (
            "Note: This local prototype uses TF-IDF document retrieval only. It has not checked live "
            "account, payment, or network data, and it has not created a support ticket."
        )
        return AssistantResult(
            reply=f"{answer}\n\n{limitation}",
            intents=intents,
            sources=sources,
            used_context=used_context,
        )
