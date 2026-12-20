# Cognify Requirements

## Purpose

Cognify is a customer-support prototype for an internet service provider. It
helps a customer report a problem, checks account and payment information,
searches troubleshooting guidance, and creates a support ticket when the issue
cannot be resolved automatically.

The prototype demonstrates API development, workflow automation, knowledge
retrieval, conversation history, and human escalation. It is not a production
customer-service system.

## Users

- **Customer:** describes a billing or connectivity problem and receives
  troubleshooting guidance or a ticket reference.
- **Support agent:** reviews escalated tickets and conversation history.
- **Project operator:** runs the local application and configures integrations.

## MVP scope

1. Accept a customer message through a Streamlit interface.
2. Keep conversation turns associated with a conversation identifier.
3. Identify the initial request categories: connectivity, payment, and other.
4. Retrieve relevant guidance from a small local knowledge base.
5. Look up a sample customer and payment status through backend APIs.
6. Create a support ticket when guidance does not resolve the issue, required
   information is missing, or a request needs human review.
7. Record ticket state and key workflow events in SQLite.
8. Expose backend operations through documented REST endpoints.
9. Keep external IBM services optional until credentials and service access are
   available. Local behavior must be clearly identified as a prototype, not as
   watsonx behavior.
10. Create or reuse a high-priority ticket and a pending escalation when a
    customer explicitly requests human support or reports an unresolved issue.
    Pending means awaiting assignment, not accepted by an agent.
11. Authenticate customers with short-lived JWT bearer tokens, restrict
    customer-owned records to their owner, and restrict staff operations to
    operator-provisioned agent/admin roles.
12. Track database schema changes with reviewed Alembic migrations; application
    startup must not create or alter tables implicitly.

## Example acceptance scenario

Given a sample customer reports, "My internet has been disconnected for two
days. I already paid my bill. Please fix this":

- The system classifies the request as a connectivity issue with a payment
  concern.
- It retrieves relevant connectivity guidance and checks the sample payment
  record.
- It creates a ticket if the connection remains unresolved or requires an
  agent.
- It gives the customer the ticket reference and accurately states whether the
  escalation is awaiting assignment or has been assigned. It must not promise
  that an agent has accepted or will contact the customer.
- The conversation and ticket remain available after the app restarts.

## Reliability and safety requirements

- An unavailable external integration must produce an explicit error or a
  clearly labeled local-mode response; it must not imply that a real payment
  provider or IBM service was contacted.
- The workflow must not change payment or network service state in the MVP.
- Customer-facing responses must not expose another customer's data; protected
  APIs must enforce ownership based on authenticated identity.
- Public registration must not grant staff roles. Privileged roles are
  provisioned through the local operator command.
- Ticket creation must preserve enough context for an agent to understand the
  issue.
- API inputs must be validated, and failures must use meaningful HTTP errors.
- Tests must cover successful ticket creation, escalation, and missing or
  unknown customer data.
- Audit events must not include raw customer messages, raw tool arguments,
  payment details, or credentials.

## Out of scope for the MVP

- Real payment collection, refunds, or network-control actions.
- Production identity-provider integration, deployment hardening, or
  regulatory certification. The local JWT implementation is a prototype and
  is not production-ready.
- Training or fine-tuning a language model.
- Claiming IBM watsonx Assistant or Orchestrate functionality before those
  services are configured and invoked.
