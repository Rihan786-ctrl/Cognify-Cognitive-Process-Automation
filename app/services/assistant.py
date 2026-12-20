import re
from dataclasses import dataclass

from app.services.intents import SupportIntent
from app.services.knowledge import KnowledgeArticle, KnowledgeBase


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
    sources: list[KnowledgeArticle]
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
    def __init__(self, knowledge_base: KnowledgeBase | None = None) -> None:
        self.knowledge_base = knowledge_base or KnowledgeBase()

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

        sources = self.knowledge_base.search(query, intents)[:MAX_KNOWLEDGE_RESULTS]
        if sources:
            answer = "\n\n".join(article.answer for article in sources)
            if used_context:
                answer = f"Using the earlier details you shared:\n\n{answer}"
        else:
            answer = (
                "I couldn't find a matching answer in the local support FAQs. "
                "Could you tell me whether this is mainly a connectivity, payment, "
                "or account issue?"
            )

        limitation = (
            "Note: This local prototype uses FAQs only. It has not checked live "
            "account, payment, or network data, and it has not created a support ticket."
        )
        return AssistantResult(
            reply=f"{answer}\n\n{limitation}",
            intents=intents,
            sources=sources,
            used_context=used_context,
        )
