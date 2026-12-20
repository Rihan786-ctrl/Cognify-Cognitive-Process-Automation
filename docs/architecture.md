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
   otherwise, it creates a ticket and marks the conversation for human review.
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
  medium-priority tickets. Outcomes are recorded in application logs.
- `POST /knowledge/search` returns matching local text documents with TF-IDF
  scores. The support workflow includes its top two matches as
  `suggested_steps`.
- `POST /rag/ask` retrieves local TF-IDF matches and returns a
  Groq-generated answer with source filenames and similarity scores. This
  endpoint sends the question and retrieved knowledge snippets to Groq; without
  a configured API key, it returns `503`.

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
