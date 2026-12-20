import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from groq.types.chat import ChatCompletionToolParam

from app.main import create_app
from app.services.llm_service import AgentProtocolError, AgentRunResult


@pytest.fixture
def client() -> Iterator[TestClient]:
    application = create_app("sqlite://")
    with TestClient(application) as test_client:
        yield test_client


def create_customer(client: TestClient, suffix: str) -> dict[str, Any]:
    response = client.post(
        "/api/v1/customers",
        json={
            "customer_number": f"CHAT-{suffix}",
            "name": f"Chat Customer {suffix}",
            "email": f"chat.{suffix}@example.test",
        },
    )
    assert response.status_code == 201
    return response.json()


def create_paid_payment(client: TestClient, customer_id: int) -> None:
    response = client.post(
        "/api/v1/payments",
        json={"customer_id": customer_id, "amount_cents": 8500, "status": "paid"},
    )
    assert response.status_code == 201


def test_chat_uses_verified_payment_ticket_facts_and_saves_history(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = create_customer(client, "1001")
    create_paid_payment(client, customer["id"])
    captured: list[dict[str, Any]] = []

    def fake_agent(
        *,
        question: str,
        conversation_history: list[tuple[str, str]] | None,
        tools: list[ChatCompletionToolParam],
        execute_tool: Callable[[str, str], str],
    ) -> AgentRunResult:
        assert len(tools) == 4
        tool_names = (
            "search_support_knowledge",
            "check_payment_status",
            "request_support_action",
        )
        execute_tool(
            tool_names[0],
            json.dumps({"query": question}),
        )
        execute_tool(tool_names[1], "{}")
        execute_tool(tool_names[2], "{}")
        captured.append(
            {
                "question": question,
                "conversation_history": conversation_history,
            }
        )
        return AgentRunResult(
            answer=f"Support response {len(captured)}",
            tool_names=tool_names,
        )

    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.run_tool_calling_agent",
        fake_agent,
    )
    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.require_groq_api_key",
        lambda: None,
    )

    message = "I paid my bill yesterday, but my internet is disconnected."
    first = client.post(
        "/api/v1/chat",
        json={"customer_id": customer["id"], "message": message},
    )

    assert first.status_code == 200
    first_result = first.json()
    assert first_result["intent"] == "billing_connectivity"
    assert first_result["action_taken"] == "ticket_created"
    assert first_result["ticket_id"]
    assert first_result["answer"].startswith("The latest local payment record is paid.")
    assert first_result["answer"].endswith("Support response 1")
    assert any(source["source"] == "payment_policy.txt" for source in first_result["sources"])
    assert captured[0]["conversation_history"] == []

    follow_up = client.post(
        "/api/v1/chat",
        json={
            "customer_id": customer["id"],
            "conversation_id": first_result["conversation_id"],
            "message": "Same issue still.",
        },
    )
    history = client.get(
        f"/api/v1/conversations/{first_result['conversation_id']}"
    ).json()["messages"]

    assert follow_up.status_code == 200
    assert captured[1]["conversation_history"] == [
        ("customer", message),
        ("assistant", first_result["answer"]),
    ]
    assert [item["role"] for item in history] == [
        "customer",
        "assistant",
        "customer",
        "assistant",
    ]


def test_agent_tool_arguments_cannot_select_another_customer_or_duplicate_a_ticket(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = create_customer(client, "1007")
    create_paid_payment(client, customer["id"])
    tool_results: list[dict[str, Any]] = []

    def fake_agent(
        *,
        question: str,
        conversation_history: list[tuple[str, str]] | None,
        tools: list[ChatCompletionToolParam],
        execute_tool: Callable[[str, str], str],
    ) -> AgentRunResult:
        assert "disconnected" in question
        assert not conversation_history
        assert len(tools) == 4
        tool_results.append(
            json.loads(
                execute_tool(
                    "request_support_action",
                    json.dumps({"customer_id": customer["id"] + 1}),
                )
            )
        )
        tool_results.append(json.loads(execute_tool("request_support_action", "{}")))
        tool_results.append(json.loads(execute_tool("request_support_action", "{}")))
        return AgentRunResult(
            answer="I checked the support options.",
            tool_names=("request_support_action",) * 3,
        )

    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.require_groq_api_key",
        lambda: None,
    )
    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.run_tool_calling_agent",
        fake_agent,
    )

    response = client.post(
        "/api/v1/chat",
        json={
            "customer_id": customer["id"],
            "message": "I paid my bill but internet remains disconnected.",
        },
    )

    assert response.status_code == 200
    assert tool_results[0] == {"error": "This tool accepts no arguments"}
    assert tool_results[1]["ticket_id"] == tool_results[2]["ticket_id"]
    assert response.json()["ticket_id"] == tool_results[1]["ticket_id"]
    assert len(client.get("/api/v1/tickets").json()) == 1


def test_agent_ticket_tool_still_rejects_unpaid_payment(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = create_customer(client, "1008")
    payment = client.post(
        "/api/v1/payments",
        json={"customer_id": customer["id"], "amount_cents": 8500, "status": "pending"},
    )
    assert payment.status_code == 201
    payment_tool_result: list[dict[str, Any]] = []

    def fake_agent(
        *,
        question: str,
        conversation_history: list[tuple[str, str]] | None,
        tools: list[ChatCompletionToolParam],
        execute_tool: Callable[[str, str], str],
    ) -> AgentRunResult:
        assert "disconnected" in question
        assert not conversation_history
        assert len(tools) == 4
        payment_tool_result.append(
            json.loads(execute_tool("check_payment_status", "{}"))
        )
        execute_tool("request_support_action", "{}")
        return AgentRunResult(
            answer="I reviewed the support information.",
            tool_names=("check_payment_status", "request_support_action"),
        )

    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.require_groq_api_key",
        lambda: None,
    )
    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.run_tool_calling_agent",
        fake_agent,
    )

    response = client.post(
        "/api/v1/chat",
        json={
            "customer_id": customer["id"],
            "message": "I paid my bill but internet remains disconnected.",
        },
    )

    assert response.status_code == 200
    assert payment_tool_result == [
        {"status": "pending", "source": "local_sample_data"}
    ]
    assert response.json()["action_taken"] == "payment_review_required"
    assert response.json()["payment_status"] == "pending"
    assert response.json()["ticket_id"] is None
    assert client.get("/api/v1/tickets").json() == []


def test_agent_can_check_payment_without_requesting_a_ticket(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = create_customer(client, "1010")

    def fake_agent(
        *,
        question: str,
        conversation_history: list[tuple[str, str]] | None,
        tools: list[ChatCompletionToolParam],
        execute_tool: Callable[[str, str], str],
    ) -> AgentRunResult:
        assert question == "Can you check my latest bill payment?"
        assert not conversation_history
        assert len(tools) == 4
        result = json.loads(execute_tool("check_payment_status", "{}"))
        assert result == {"status": "not_found", "source": "local_sample_data"}
        return AgentRunResult(
            answer="I could not find a payment record.",
            tool_names=("check_payment_status",),
        )

    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.require_groq_api_key",
        lambda: None,
    )
    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.run_tool_calling_agent",
        fake_agent,
    )

    response = client.post(
        "/api/v1/chat",
        json={
            "customer_id": customer["id"],
            "message": "Can you check my latest bill payment?",
        },
    )

    assert response.status_code == 200
    assert response.json()["action_taken"] is None
    assert response.json()["payment_status"] == "not_found"
    assert "No local sample payment record was found" in response.json()["answer"]
    assert client.get("/api/v1/tickets").json() == []


def test_chat_rejects_unknown_customer_and_other_customers_conversation(
    client: TestClient,
) -> None:
    owner = create_customer(client, "1002")
    other_customer = create_customer(client, "1003")
    conversation = client.post(
        "/api/v1/conversations",
        json={"customer_id": owner["id"]},
    ).json()
    unknown_customer = client.post(
        "/api/v1/chat",
        json={"customer_id": 999, "message": "My internet is disconnected."},
    )
    wrong_owner = client.post(
        "/api/v1/chat",
        json={
            "customer_id": other_customer["id"],
            "conversation_id": conversation["id"],
            "message": "My internet is disconnected.",
        },
    )

    assert unknown_customer.status_code == 404
    assert wrong_owner.status_code == 404


def test_chat_conversation_persists_after_app_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'cognify.db'}"
    captured_history: list[list[tuple[str, str]]] = []

    def fake_agent(
        *,
        question: str,
        conversation_history: list[tuple[str, str]] | None,
        tools: list[ChatCompletionToolParam],
        execute_tool: Callable[[str, str], str],
    ) -> AgentRunResult:
        assert question
        assert len(tools) == 4
        assert callable(execute_tool)
        captured_history.append(conversation_history or [])
        return AgentRunResult(
            answer="Check the router status lights.",
            tool_names=(),
        )

    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.require_groq_api_key",
        lambda: None,
    )
    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.run_tool_calling_agent",
        fake_agent,
    )

    with TestClient(create_app(database_url)) as client:
        customer = create_customer(client, "PERSIST")
        first_message = "I paid my internet bill, but my internet is disconnected."
        first_response = client.post(
            "/api/v1/chat",
            json={"customer_id": customer["id"], "message": first_message},
        )
        assert first_response.status_code == 200
        first_result = first_response.json()
        conversation_id = first_result["conversation_id"]
        customer_id = customer["id"]

    follow_up_message = (
        "I already restarted my router, but I still have a bill question "
        "and my internet is disconnected."
    )
    with TestClient(create_app(database_url)) as restarted_client:
        follow_up = restarted_client.post(
            "/api/v1/chat",
            json={
                "customer_id": customer_id,
                "conversation_id": conversation_id,
                "message": follow_up_message,
            },
        )
        saved_conversation = restarted_client.get(
            f"/api/v1/conversations/{conversation_id}"
        ).json()

    assert follow_up.status_code == 200
    assert follow_up.json()["conversation_id"] == conversation_id
    assert captured_history == [
        [],
        [
            ("customer", first_message),
            ("assistant", first_result["answer"]),
        ],
    ]
    assert [message["content"] for message in saved_conversation["messages"]] == [
        first_message,
        first_result["answer"],
        follow_up_message,
        follow_up.json()["answer"],
    ]


def test_chat_requires_groq_key_before_creating_ticket_or_conversation(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = create_customer(client, "1004")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    response = client.post(
        "/api/v1/chat",
        json={
            "customer_id": customer["id"],
            "message": "I paid my bill but my internet is disconnected.",
        },
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "GROQ_API_KEY is not configured"
    assert client.get("/api/v1/tickets").json() == []


def test_chat_reports_invalid_agent_tool_protocol(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = create_customer(client, "1009")
    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.require_groq_api_key",
        lambda: None,
    )

    def fail_agent(**kwargs: object) -> AgentRunResult:
        assert kwargs["question"] == "Please help with my internet."
        raise AgentProtocolError("Groq returned invalid tool calls")

    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.run_tool_calling_agent",
        fail_agent,
    )

    response = client.post(
        "/api/v1/chat",
        json={
            "customer_id": customer["id"],
            "message": "Please help with my internet.",
        },
    )

    assert response.status_code == 502
    assert response.json()["detail"] == "The Groq agent returned an invalid response"
    assert client.get("/api/v1/tickets").json() == []


def test_chat_omits_generated_unverified_payment_and_follow_up_claims(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = create_customer(client, "1005")
    create_paid_payment(client, customer["id"])
    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.require_groq_api_key",
        lambda: None,
    )

    def fake_agent(
        *,
        question: str,
        conversation_history: list[tuple[str, str]] | None,
        tools: list[ChatCompletionToolParam],
        execute_tool: Callable[[str, str], str],
    ) -> AgentRunResult:
        assert "internet" in question
        assert not conversation_history
        assert len(tools) == 4
        execute_tool("request_support_action", "{}")
        return AgentRunResult(
            answer=(
                "Your payment was received and the ticket team will call you.\n"
                "1. Check the router WAN light.\n"
                "2. Restart the router."
            ),
            tool_names=("request_support_action",),
        )

    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.run_tool_calling_agent",
        fake_agent,
    )

    response = client.post(
        "/api/v1/chat",
        json={
            "customer_id": customer["id"],
            "message": "I paid my bill but my internet is disconnected.",
        },
    )
    answer = response.json()["answer"].lower()

    assert response.status_code == 200
    assert "latest local payment record is paid" in answer
    assert "ticket" in answer
    assert "some ai-generated text was omitted" in answer
    assert "check the router wan light" in answer
    assert "your payment was received" not in answer
    assert "will call you" not in answer


def test_chat_limits_history_to_the_ten_most_recent_messages(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = create_customer(client, "1006")
    conversation = client.post(
        "/api/v1/conversations",
        json={"customer_id": customer["id"]},
    ).json()
    prior_messages: list[tuple[str, str]] = []
    for index in range(12):
        role = "customer" if index % 2 == 0 else "assistant"
        content = f"prior message {index}"
        prior_messages.append((role, content))
        saved = client.post(
            f"/api/v1/conversations/{conversation['id']}/messages",
            json={"role": role, "content": content},
        )
        assert saved.status_code == 201

    captured_history: list[list[tuple[str, str]]] = []

    def fake_agent(
        *,
        question: str,
        conversation_history: list[tuple[str, str]] | None,
        tools: list[ChatCompletionToolParam],
        execute_tool: Callable[[str, str], str],
    ) -> AgentRunResult:
        assert question == "My internet is disconnected."
        assert len(tools) == 4
        assert callable(execute_tool)
        captured_history.append(conversation_history or [])
        return AgentRunResult(
            answer="Try restarting the router.",
            tool_names=(),
        )

    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.require_groq_api_key",
        lambda: None,
    )
    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.run_tool_calling_agent",
        fake_agent,
    )

    response = client.post(
        "/api/v1/chat",
        json={
            "customer_id": customer["id"],
            "conversation_id": conversation["id"],
            "message": "My internet is disconnected.",
        },
    )

    assert response.status_code == 200
    assert response.json()["action_taken"] is None
    assert captured_history[0] == prior_messages[-10:]


def test_chat_route_is_registered_in_openapi(client: TestClient) -> None:
    openapi = client.get("/openapi.json").json()

    assert "/api/v1/chat" in openapi["paths"]
    assert "post" in openapi["paths"]["/api/v1/chat"]


def test_human_escalation_reuses_ticket_and_supports_agent_status_updates(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = create_customer(client, "ESCALATE")
    ticket_response = client.post(
        "/api/v1/tickets",
        json={
            "customer_id": customer["id"],
            "subject": "Internet outage",
            "description": "Internet service is still disconnected.",
            "priority": "medium",
        },
    )
    assert ticket_response.status_code == 201
    ticket_id = ticket_response.json()["id"]
    tool_results: list[dict[str, Any]] = []
    request_message = "Please connect me with a human agent."

    def fake_agent(
        *,
        question: str,
        conversation_history: list[tuple[str, str]] | None,
        tools: list[ChatCompletionToolParam],
        execute_tool: Callable[[str, str], str],
    ) -> AgentRunResult:
        assert question == request_message
        assert not conversation_history
        assert len(tools) == 4
        arguments = json.dumps(
            {
                "reason": "The customer explicitly requested human support.",
                "ticket_id": ticket_id,
            }
        )
        tool_results.append(
            json.loads(execute_tool("escalate_to_human", arguments))
        )
        tool_results.append(
            json.loads(execute_tool("escalate_to_human", arguments))
        )
        return AgentRunResult(
            answer="A human agent will contact you shortly.",
            tool_names=("escalate_to_human", "escalate_to_human"),
        )

    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.require_groq_api_key",
        lambda: None,
    )
    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.run_tool_calling_agent",
        fake_agent,
    )

    response = client.post(
        "/api/v1/chat",
        json={"customer_id": customer["id"], "message": request_message},
    )

    assert response.status_code == 200
    result = response.json()
    assert result["action_taken"] == "human_escalation_pending"
    assert result["escalation_status"] == "pending"
    assert result["ticket_id"] == ticket_id
    assert "awaiting human support assignment" in result["answer"]
    assert "no agent has accepted it" in result["answer"]
    assert tool_results[0]["created"] is True
    assert tool_results[1]["created"] is False
    assert tool_results[0]["escalation_id"] == tool_results[1]["escalation_id"]
    assert client.get("/api/v1/tickets").json()[0]["priority"] == "high"
    assert len(client.get("/api/v1/escalations").json()) == 1

    escalation_id = result["escalation_id"]
    assigned = client.patch(
        f"/api/v1/escalations/{escalation_id}/status",
        json={"status": "assigned", "assigned_to": "Agent A"},
    )
    resolved = client.patch(
        f"/api/v1/escalations/{escalation_id}/status",
        json={"status": "resolved"},
    )
    logs = client.get("/api/v1/automation-logs").json()

    assert assigned.status_code == 200
    assert assigned.json()["status"] == "assigned"
    assert assigned.json()["assigned_to"] == "Agent A"
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["assigned_to"] == "Agent A"
    assert any(
        log["action"] == "agent_tool_execution"
        and log["tool_name"] == "escalate_to_human"
        for log in logs
    )
    assert any(log["action"] == "update_ticket_priority" for log in logs)
    assert any(log["action"] == "update_escalation" for log in logs)
    assert all(request_message not in (log["details"] or "") for log in logs)


def test_human_escalation_rejects_ticket_owned_by_another_customer(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = create_customer(client, "ESCALATE-OWNER")
    other_customer = create_customer(client, "ESCALATE-OTHER")
    ticket = client.post(
        "/api/v1/tickets",
        json={
            "customer_id": other_customer["id"],
            "subject": "Other customer's issue",
            "description": "The other customer's internet is disconnected.",
            "priority": "normal",
        },
    ).json()
    tool_result: list[dict[str, Any]] = []

    def fake_agent(
        *,
        question: str,
        conversation_history: list[tuple[str, str]] | None,
        tools: list[ChatCompletionToolParam],
        execute_tool: Callable[[str, str], str],
    ) -> AgentRunResult:
        assert question == "Please connect me with a human."
        assert not conversation_history
        assert len(tools) == 4
        tool_result.append(
            json.loads(
                execute_tool(
                    "escalate_to_human",
                    json.dumps(
                        {
                            "reason": "The customer requested human assistance.",
                            "ticket_id": ticket["id"],
                        }
                    ),
                )
            )
        )
        return AgentRunResult(
            answer="I could not link that ticket.",
            tool_names=("escalate_to_human",),
        )

    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.require_groq_api_key",
        lambda: None,
    )
    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.run_tool_calling_agent",
        fake_agent,
    )

    response = client.post(
        "/api/v1/chat",
        json={
            "customer_id": customer["id"],
            "message": "Please connect me with a human.",
        },
    )

    assert response.status_code == 200
    assert tool_result == [{"error": "Ticket not found for this customer"}]
    assert response.json()["action_taken"] is None
    assert client.get("/api/v1/escalations").json() == []
    assert client.get(f"/api/v1/tickets/{ticket['id']}").json()["priority"] == "normal"


def test_escalation_status_requires_assignee_and_reports_missing_records(
    client: TestClient,
) -> None:
    missing_assignee = client.patch(
        "/api/v1/escalations/1/status",
        json={"status": "assigned"},
    )
    pending_with_assignee = client.patch(
        "/api/v1/escalations/1/status",
        json={"status": "pending", "assigned_to": "Agent A"},
    )
    missing_escalation = client.patch(
        "/api/v1/escalations/999/status",
        json={"status": "resolved"},
    )

    assert missing_assignee.status_code == 422
    assert pending_with_assignee.status_code == 422
    assert missing_escalation.status_code == 404


def test_human_escalation_does_not_attach_an_unrelated_open_ticket(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = create_customer(client, "ESCALATE-UNRELATED")
    unrelated_ticket = client.post(
        "/api/v1/tickets",
        json={
            "customer_id": customer["id"],
            "subject": "Router noise",
            "description": "My router is making unusual noises.",
            "priority": "medium",
        },
    ).json()
    request_message = "Please connect me with a human about my service outage."

    def fake_agent(
        *,
        question: str,
        conversation_history: list[tuple[str, str]] | None,
        tools: list[ChatCompletionToolParam],
        execute_tool: Callable[[str, str], str],
    ) -> AgentRunResult:
        assert question == request_message
        assert not conversation_history
        assert len(tools) == 4
        tool_result = json.loads(
            execute_tool(
                "escalate_to_human",
                json.dumps({"reason": "The customer requested human support."}),
            )
        )
        assert tool_result["ticket_id"] != unrelated_ticket["id"]
        return AgentRunResult(
            answer="This complaint has been sent for human review.",
            tool_names=("escalate_to_human",),
        )

    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.require_groq_api_key",
        lambda: None,
    )
    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.run_tool_calling_agent",
        fake_agent,
    )

    response = client.post(
        "/api/v1/chat",
        json={"customer_id": customer["id"], "message": request_message},
    )
    tickets = client.get(f"/api/v1/customers/{customer['id']}/tickets").json()

    assert response.status_code == 200
    assert len(tickets) == 2
    assert next(
        ticket for ticket in tickets if ticket["id"] == unrelated_ticket["id"]
    )["priority"] == "medium"
    assert next(
        ticket for ticket in tickets if ticket["id"] == response.json()["ticket_id"]
    )["priority"] == "high"


def test_human_escalation_preserves_urgent_ticket_priority(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = create_customer(client, "ESCALATE-URGENT")
    ticket = client.post(
        "/api/v1/tickets",
        json={
            "customer_id": customer["id"],
            "subject": "Critical outage",
            "description": "A critical service outage is affecting this customer.",
            "priority": "urgent",
        },
    ).json()

    def fake_agent(
        *,
        question: str,
        conversation_history: list[tuple[str, str]] | None,
        tools: list[ChatCompletionToolParam],
        execute_tool: Callable[[str, str], str],
    ) -> AgentRunResult:
        assert question == "Please escalate this to a human."
        assert not conversation_history
        assert len(tools) == 4
        execute_tool(
            "escalate_to_human",
            json.dumps(
                {
                    "reason": "The customer explicitly requested human support.",
                    "ticket_id": ticket["id"],
                }
            ),
        )
        return AgentRunResult(
            answer="The case is now queued for support.",
            tool_names=("escalate_to_human",),
        )

    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.require_groq_api_key",
        lambda: None,
    )
    monkeypatch.setattr(
        "app.workflows.conversational_support_workflow.run_tool_calling_agent",
        fake_agent,
    )

    response = client.post(
        "/api/v1/chat",
        json={
            "customer_id": customer["id"],
            "message": "Please escalate this to a human.",
        },
    )

    assert response.status_code == 200
    assert client.get(f"/api/v1/tickets/{ticket['id']}").json()["priority"] == "urgent"
