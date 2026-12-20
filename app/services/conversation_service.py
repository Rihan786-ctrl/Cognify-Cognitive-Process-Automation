from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Conversation, ConversationMessage, MessageRole


def create_conversation(db: Session, customer_id: int) -> Conversation:
    conversation = Conversation(customer_id=customer_id)
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    return conversation


def get_conversation(
    db: Session,
    conversation_id: str,
    customer_id: int,
) -> Conversation | None:
    statement = select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.customer_id == customer_id,
    )
    return db.scalar(statement)


def save_message(
    db: Session,
    conversation_id: str,
    role: MessageRole,
    content: str,
) -> ConversationMessage:
    message = ConversationMessage(
        conversation_id=conversation_id,
        role=role,
        content=content,
    )
    db.add(message)
    db.commit()
    db.refresh(message)
    return message


def get_recent_messages(
    db: Session,
    conversation_id: str,
    limit: int = 10,
) -> list[ConversationMessage]:
    if limit < 1:
        raise ValueError("limit must be at least 1")

    statement = (
        select(ConversationMessage)
        .where(ConversationMessage.conversation_id == conversation_id)
        .order_by(ConversationMessage.id.desc())
        .limit(limit)
    )
    return list(reversed(db.scalars(statement).all()))
