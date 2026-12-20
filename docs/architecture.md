# Cognify Architecture

## Local-first architecture

```text
Customer
  |
  v
Streamlit interface
  |
  v
FastAPI application
  |-- Conversation and support workflow
  |-- Customer and payment service interfaces
  |-- Knowledge retrieval service
  |-- Ticket and audit services
  |
  +--> SQLite
  |
  +--> Local sample-data adapters (initial implementation)
  |
  +--> Optional IBM watsonx Assistant / Orchestrate adapters
       (only after account, service access, and credentials are configured)
```

## Component responsibilities

- **Streamlit:** collects customer messages and displays guidance, ticket
  status, and conversation history. It calls the backend rather than accessing
  the database directly.
- **FastAPI:** validates requests, exposes REST endpoints, and coordinates the
  support workflow.
- **Workflow and services:** classify the request, retrieve knowledge, check
  customer/payment data, and decide whether to answer or escalate.
- **Adapters:** isolate local sample data and future external services behind
  stable interfaces. A local adapter is not represented as a live enterprise
  integration.
- **SQLite:** persists customers, sample payment records, conversations,
  tickets, and workflow audit events for local development.
- **Knowledge base:** retrieves local text documents with TF-IDF and cosine
  similarity. The optional `/rag/ask` endpoint combines this local retrieval
  with Groq chat completion; it requires a configured Groq API key and does not
  replace the local assistant. Groq chat completion does not provide the
  embedding endpoint required for semantic vector search.
- **Conversational support:** `/chat` combines recent persisted conversation
  history, Groq local tool calling, local knowledge retrieval, and the
  deterministic support workflow. Tool calls use the current customer's
  backend context rather than model-supplied customer IDs. Ticket requests are
  still validated by the backend payment and ticket rules. Explicit human
  requests and repeated unresolved issues can create or reuse a high-priority
  ticket and a pending escalation. Pending means awaiting assignment, not that
  an agent has accepted the case. Generated text is filtered for potentially
  unsupported business claims and selected technical details.
- **Audit and escalation services:** record tool executions, payment checks,
  ticket creation/reuse, and escalation status changes without storing raw
  tool arguments or conversation text in audit details. The demo management
  routes are not authenticated and must not be exposed as production APIs.
- **IBM integration:** is an optional later integration. Secrets belong in
  environment configuration and must not be committed. When IBM services are
  enabled, the application should report their actual availability and errors.

## Request flow

1. The interface sends a message and conversation identifier to the backend.
2. The backend validates the request and stores the customer turn.
3. The workflow identifies request categories and searches local guidance.
4. It uses customer and payment adapters when the request needs account
   context.
5. It returns a grounded response when the issue is sufficiently addressed;
   otherwise, deterministic support policy or an explicit escalation tool can
   create or reuse a ticket. Human escalations remain pending until an operator
   assigns them.
6. The backend persists the assistant response, ticket, and workflow events.
7. The interface displays the result and any ticket reference.

## Integration boundary

IBM products are not available in the current development environment because
the project owner does not yet have an IBM Cloud account. Initial development
therefore uses transparent local adapters and deterministic workflow behavior.
Once IBM access exists, each IBM integration will be added behind its adapter
interface and verified against the actual configured service. The app must not
silently fall back from a failed live IBM request and present a local response
as if it came from IBM.

## Initial implementation sequence

1. Define API schemas, database models, and local sample data.
2. Implement customer lookup, payment lookup, ticket creation, and conversation
   persistence in FastAPI.
3. Implement and test the escalation workflow.
4. Add the Streamlit interface.
5. Add local knowledge retrieval, then evaluate whether embeddings are useful.
6. Integrate and test IBM services when access and credentials are available.

## Backend API

The FastAPI application exposes interactive OpenAPI documentation at `/docs`.
Versioned routes are under `/api/v1`:

- `POST /customers`, `GET /customers`, `GET /customers/{customer_id}`,
  `GET /customers/by-number/{customer_number}`, `PATCH /customers/{customer_id}`,
  and `DELETE /customers/{customer_id}`
- `GET /customers/{customer_id}/payments`,
  `GET /customers/{customer_id}/payments/latest`, and
  `GET /customers/{customer_id}/payment-verification`,
  `POST /payments` (simulated local payment only), and
  `GET /payments/{payment_id}` (read-only sample payment records)
- `POST /tickets`, `GET /tickets`, `GET /tickets/{ticket_id}`,
  `PATCH /tickets/{ticket_id}`, `PATCH /tickets/{ticket_id}/status`, and
  `GET /customers/{customer_id}/tickets`
- `POST /conversations`, `GET /conversations/{conversation_id}`,
  `POST /conversations/{conversation_id}/messages`, and
  `DELETE /conversations/{conversation_id}`
- `POST /assistant/chat` classifies intents, retrieves local FAQ entries, and
  stores both turns in the associated conversation. The response identifies
  `mode: local_faq`; it does not check live account/payment/network data or
  create tickets.
- `POST /support/process` runs a deterministic local workflow: billing
  complaints check the newest sample payment. A paid billing/connectivity
  complaint creates a high-priority ticket; a pending/failed payment requests
  payment review without creating a ticket; no payment record requests
  verification. Connectivity-only and general complaints create
  medium-priority tickets. An exact normalized repeat reuses its open ticket;
  after resolution or closure, a new request can create another ticket.
  Outcomes are recorded in application logs.
- `POST /knowledge/search` returns matching local text documents with TF-IDF
  scores. The support workflow includes its top two matches as
  `suggested_steps`.
- `POST /rag/ask` retrieves local TF-IDF matches and returns a
  Groq-generated answer with source filenames and similarity scores. This
  endpoint sends the question and retrieved knowledge snippets to Groq and
  omits generated lines containing potentially unsupported business claims or
  technical details. Without a configured API key, it returns `503`.
- `POST /chat` verifies a customer and conversation, then uses a bounded Groq
  local-tool loop with up to ten prior messages. The agent can search local
  support documents, check the latest local sample payment, request a
  deterministic support action, or escalate an explicitly requested/repeated
  unresolved case to a human. Supplied ticket IDs are checked against the
  current customer and unresolved ticket state. An escalation creates or reuses
  a high-priority ticket and an idempotently reused pending escalation.
  Payment status is labeled as local sample data; it is not live provider
  verification. `action_taken` is `null` when the agent does not request a
  business action. Conversation IDs are checked against the supplied customer
  ID. This is not authentication; customer identity must be secured when
  authentication is added.
- `GET /escalations` lists escalation records;
  `PATCH /escalations/{escalation_id}/status` supports pending, assigned, and
  resolved status updates. Assignment requires an `assigned_to` value.
  `GET /automation-logs` exposes paginated audit events. These demonstration
  management routes have no authentication or authorization.

The local database defaults to `data/cognify.db`. Set
`COGNIFY_DATABASE_URL` to use another SQLAlchemy database URL. Sample records
can be created with `python -m app.seed`; the command is safe to rerun.
Customer deletion is rejected with `409 Conflict` when payment, ticket, or
conversation records reference that customer, preventing accidental orphaning
or removal of conversation history.
Payment verification uses the newest local sample payment and reports
`payment_confirmed: true` only for a `paid` record. Its response labels the
source as `local_sample_data`; it does not contact a payment provider.
`POST /payments` adds a simulated record only; it never charges a payment
method. Payment and ticket database operations are kept in service modules so
future workflows can reuse them without calling HTTP routes.
The knowledge corpus is stored as UTF-8 `.txt` files in
`data/knowledge_base/`. Results are ranked with scikit-learn's TF-IDF vectorizer
and cosine similarity. The optional Groq-backed RAG endpoint uses those local
results as context for answer generation. TF-IDF matches by token overlap and
is not semantic embedding search.

Run the API from the project root with `uvicorn app.main:app --reload`. Install
test dependencies with `pip install -r requirements-dev.txt`, then run
`python -m pytest`.
