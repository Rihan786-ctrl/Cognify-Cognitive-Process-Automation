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
  status, and conversation history. It handles presentation and keeps the JWT
  in server-side Streamlit session state; it calls the backend rather than
  accessing the database or business logic directly.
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
- **Authentication and authorization:** registration and login issue bearer
  tokens for customer accounts. Customer-owned endpoints derive identity from
  the token and enforce record ownership. Agent and administrator permissions
  are granted by an operator, not through a public role-change endpoint.
- **Audit and escalation services:** record tool executions, payment checks,
  ticket creation/reuse, and escalation status changes without storing raw
  tool arguments or conversation text in audit details. Escalation management
  is staff-only, and audit-log access is administrator-only.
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

- `POST /auth/register`, `POST /auth/token`, and authenticated
  `GET /auth/me` provide account registration, OAuth2 password login, and the
  current account profile.
- Customer resources are protected: customers can access their own records,
  while staff access is role-gated. `POST /customers` is retired with `410
  Gone`; accounts are created through registration. Customer deletion is
  administrator-only.
- `GET /customers/{customer_id}/payments`,
  `GET /customers/{customer_id}/payments/latest`, and
  `GET /customers/{customer_id}/payment-verification`,
  `POST /payments` (staff-only simulated local payment), and
  `GET /payments/{payment_id}` (read-only sample payment records)
- Authenticated customers can create tickets and access their own tickets.
  `GET /customers/me/tickets` always derives its owner from the token, including
  for staff sessions; the cross-customer `GET /tickets` listing and ticket
  updates are staff-only.
- `POST /conversations`, customer-scoped and paginated
  `GET /conversations`, `GET /conversations/{conversation_id}`,
  `POST /conversations/{conversation_id}/messages`, and
  `DELETE /conversations/{conversation_id}` are authenticated and enforce
  conversation ownership; only administrators may delete another customer's
  conversation.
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
  unresolved   case to a human. Customer identity comes from the bearer token, not request
  data. Supplied ticket IDs are checked against the authenticated customer and
  unresolved ticket state. An escalation creates or reuses
  a high-priority ticket and an idempotently reused pending escalation.
  Payment status is labeled as local sample data; it is not live provider
  verification.   `action_taken` is `null` when the agent does not request a
  business action. Conversation IDs are checked against the authenticated
  customer.
- `GET /escalations` is staff-only;
  `PATCH /escalations/{escalation_id}/status` supports pending, assigned, and
  resolved status updates for staff. Assignment requires an `assigned_to`
  value. `GET /automation-logs` exposes paginated audit events to
  administrators only.

### Local authentication setup

Copy `.env.example` to `.env`, then set `JWT_SECRET_KEY` to a unique random
secret containing at least 32 characters. Generate one locally with
`python -c "import secrets; print(secrets.token_urlsafe(48))"`. `.env` is
git-ignored; never commit or share the generated secret. The API fails at
startup when the secret is missing or invalid. `JWT_ALGORITHM` is restricted
to `HS256`; `ACCESS_TOKEN_EXPIRE_MINUTES` defaults to 30.

Register with `POST /api/v1/auth/register`, then authenticate in Swagger UI
using `POST /api/v1/auth/token` and the registered email/password. The token
is a bearer credential; customer identity is not accepted from protected
request bodies. For local operator provisioning, register the account first,
then run `python -m app.manage_roles --email agent@example.com --role agent`
or use `--role admin`. There is deliberately no public role-grant endpoint.
Run `alembic upgrade head` before using the role command or seeding demo data.
This prototype's JWT configuration and local operator command are not a
substitute for a production identity provider, secret manager, or audited
administrative access process.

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

## Streamlit customer interface

The presentation-only frontend lives in `frontend/` and uses the FastAPI
authentication, chat, ticket, and conversation endpoints. Configure
`COGNIFY_API_URL` in the root `.env` file if the API is not at
`http://127.0.0.1:8000/api/v1`; the value must include the `/api/v1` prefix.
Install dependencies with `pip install -r requirements.txt`, then start the
backend and frontend in separate terminals:

```powershell
python -m alembic upgrade head
uvicorn app.main:app --reload
streamlit run frontend/app.py
```

The browser session keeps the access token in Streamlit's server-side session
state, not in a URL or browser local storage. Passwords are submitted directly
to FastAPI and the forms clear after submission; the frontend does not persist
them in its own session keys. The API client uses request timeouts and renders
safe errors when the API is unavailable. The UI is a local-development
prototype; use HTTPS and stronger server-side session/CSRF controls before
public deployment. Session state survives normal Streamlit reruns, but this
prototype does not guarantee that authentication survives a full browser
reload; durable login sessions require a separate secure cookie/session design.
The chat UI displays action outcomes, ticket/escalation identifiers, and
retrieved source names only when the authenticated `/chat` response provides
them. "Clear visible chat" resets the active view without deleting the stored
conversation; the History page remains the source for saved conversations.

The knowledge corpus is stored as UTF-8 `.txt` files in
`data/knowledge_base/`. Results are ranked with scikit-learn's TF-IDF vectorizer
and cosine similarity. The optional Groq-backed RAG endpoint uses those local
results as context for answer generation. TF-IDF matches by token overlap and
is not semantic embedding search.

### Observability and failure responses

The API writes structured JSON logs with UTC timestamps, severity, logger name,
and a per-request ID. Request logs include the method, URL path (not its query
string), response status, and duration; request bodies, passwords, bearer
tokens, provider credentials, payment amounts, and customer message text are
not logged. Business-operation logs use a small allowlist of identifiers and
outcomes. Every response includes the corresponding `X-Request-ID` header.

`GET /api/v1/health` remains a lightweight process health check.
`GET /api/v1/health/database` performs a read-only `SELECT 1` connectivity
check and returns `503` when the database cannot be reached. Validation errors
omit raw input values, database/provider outages return safe generic details,
and unexpected exceptions return a generic `500` response while retaining
diagnostic error types in the server logs. Groq `APIError` failures are mapped
to `503`; no Mistral or embedding-provider integration is configured.

Run `alembic upgrade head` from the project root before starting the API; the
application does not create or upgrade database tables during startup. Start
the API with `uvicorn app.main:app --reload`. Install test dependencies with
`pip install -r requirements-dev.txt`, then run `python -m pytest`.
