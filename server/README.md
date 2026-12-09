# SupportAI FastAPI service

This is the FastAPI backend. The React client uses Supabase Auth directly; FastAPI verifies Supabase access tokens on protected routes.

## Setup

Requires Python 3.12–3.14. From this directory, create and activate a virtual environment, then install the project:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

Set `DATABASE_URL` in `.env` to the PostgreSQL connection string from Supabase Dashboard → **Connect**. For this persistent FastAPI service, use the direct connection when the host network supports IPv6 (or the project has IPv4 enabled); otherwise use the shared **Session pooler** string. Do not use the transaction pooler for this long-running service. Standard `postgresql://` URLs are adapted to the installed psycopg 3 driver, and the connection requires TLS (`sslmode=require`). Percent-encode reserved characters in the password. Never commit `.env` or put database credentials in the React client.

Set `SUPABASE_URL` to the project URL and `SUPABASE_PUBLISHABLE_KEY` to its publishable key. For asymmetric signing keys (ES256 or RS256), FastAPI verifies tokens against the project's cached JWKS endpoint and checks issuer, audience, expiry, role, and subject. If the project still uses legacy HS256 signing, FastAPI asks Supabase Auth to validate the token using `/auth/v1/user`; it does not store or use the JWT signing secret. The publishable key is not a service-role key and is safe to use for this Auth request.

After setting the URL, verify the live database connection with:

```powershell
python -m app.db.check_connection
```

The command runs `SELECT 1` and reports success or a safe error category without printing the URL or password. The API health endpoint itself does not require a database.

## Supabase pgvector extension

The repeatable Supabase-specific extension setup is in `supabase/0001_enable_pgvector.sql`. Run it with:

```powershell
python -m app.db.enable_pgvector
```

The command enables the extension in the `extensions` schema and verifies its version. It does not create application tables, vector columns, or indexes; those wait until the embedding model and dimension are selected.

## Private file storage

Knowledge base files are kept in a private Supabase Storage bucket that only the server can use. Copy the **secret** key from Supabase Dashboard > Project Settings > API Keys into `SUPABASE_SECRET_KEY` in `server/.env` (never into the client, never into git), then run:

```powershell
python -m app.services.setup_storage
```

The command creates the `knowledge-sources` bucket (or resets an existing one) as private, limited to 5 MB, and accepting only PDF, plain text, and Markdown. It then uploads a throwaway file, downloads it, opens a signed link, confirms the file is not publicly readable, and deletes it. It is safe to run again.

Files are stored at `{workspace_id}/{source_id}/{safe-file-name}`. The server builds that path from database IDs; nothing a user sends decides where a file goes. Browsers only ever receive signed download links that expire after 60 seconds.

## Background document worker

Uploaded documents are read and split into sections by a Celery worker, so uploads return at once. The queue is Redis: put your Upstash URL (it starts with `rediss://`) in `REDIS_URL` in `server/.env`. Without it, uploads are still stored, but each one is marked Failed with "Document processing isn't set up on the server yet."

Start the worker in its own terminal, from the `server` folder with the virtual environment active, next to the API:

```powershell
celery -A app.workers.celery_app worker --pool=solo --loglevel=info --without-gossip --without-mingle --without-heartbeat
```

`--pool=solo` is required on Windows. The `--without-*` options stop worker-to-worker chatter, which only matters with several workers and uses up a hosted Redis request allowance. An idle worker still makes a few Redis requests a minute, so stop it when you are not using it if you are on a free plan.

What the worker does with each document:

- Claims it (Pending to Processing). A document that is already being prepared is skipped, so a job that runs twice does no harm.
- Downloads the file from private Storage, reads its text (PDF page by page, with page numbers; Markdown with its headings), and splits it into sections of about 1,000 characters overlapping by 150.
- Replaces all of the document's sections in one transaction and marks it Ready.
- Marks it Failed, with a reason people can act on, when the file cannot be read: a scanned PDF with no text, a password-protected or damaged PDF, or text that is not UTF-8.
- Retries temporary Storage or database problems three times (after 10, 20, and 40 seconds) before marking it Failed.
- Stops after 5 minutes. A document left in Processing for 15 minutes (for example, after the worker was closed mid-job) is picked up again by the next job, and owners and admins can retry it.

The worker never logs document text.

### Who answers can come from a document

Each document is **Staff only** (`INTERNAL`, the default for new and existing documents) or shared with **Customers** (`CUSTOMERS`). Staff answers use every Ready document; customer answers use only shared ones. Owners and admins choose when uploading (form field `visibility`) or later with `PATCH /api/v1/workspaces/{id}/knowledge/sources/{sid}` and `{"visibility": "CUSTOMERS"}`; agents and customers get `403`. Keep internal notes, prices you don't publish, and anything about other customers staff only.

## AI: embeddings and answers (Gemini)

Each document section is turned into an embedding (a list of 768 numbers describing its meaning) so the assistant can find the sections that answer a question. The worker does this after splitting a document; a document shows Ready only once every section has one.

1. Create a key at Google AI Studio (Get API key) and set `GEMINI_API_KEY` in `server/.env`. On the free tier Google may use what is sent to improve its products; use a paid key before real customer documents go in.
2. Run `python -m app.services.check_gemini`. It confirms the key, that `gemini-embedding-001` returns 768 values, and that `GEMINI_CHAT_MODEL` answers. Without `GEMINI_CHAT_MODEL` it lists the models your key can use.
3. Documents that were Ready before embeddings existed need them added once. With the worker running:

   ```powershell
   python -m app.services.embed_missing          # lists the documents
   python -m app.services.embed_missing --queue  # processes them again
   ```

The vector size is fixed by the database column (migration `0008`). Every vector records the model that made it, and search only uses vectors from the configured model, so models are never mixed. To change model: set `GEMINI_EMBEDDING_MODEL` and run `embed_missing --queue`. To change the size: a new migration is needed first.

Embedding is logged in `ai_usage_logs` (operation, model, number of sections), never the text.

### Asking the assistant

Owners, admins and agents can ask; customers get `403` (they use Get help, below). Each person sees only their own conversations, and only where they started them: a conversation from the AI assistant never shows on Get help, or the other way round, even if the person's role changes later. Staff answers can use every Ready document, staff only or shared.

| Endpoint | What it does |
|---|---|
| `POST /api/v1/workspaces/{id}/assistant/ask` | `{"question": "...", "conversation_id": optional, "source_ids": optional}`. `source_ids` (1–20 Ready documents in this workspace) limits the search to those documents; any other id gives `422` before the question is counted. Returns the question and the answer with its sources. |
| `GET /api/v1/workspaces/{id}/assistant/conversations` | Your 50 most recent conversations. |
| `GET /api/v1/workspaces/{id}/assistant/conversations/{cid}` | One conversation, with every answer's sources. |
| `DELETE /api/v1/workspaces/{id}/assistant/conversations/{cid}` | Delete one of your conversations, with its messages and sources. |

How a reply is made (an agent built with LangGraph, `app/ai/agent.py`):
1. **Understand.** A short model call reads the message and the last 6 messages of the conversation. It decides whether this is a question, a greeting or thanks, too unclear to search for, or (customers only) a request for a person or about a ticket. For a question it writes a search that stands on its own, so "and for sale items?" becomes a full question.
2. **Search.** The `RAG_TOP_K` closest sections (default 6) are found. Only sections from Ready documents in this workspace, made with the configured model, are searched (customers: shared documents only). Sections below `RAG_MIN_SIMILARITY` (default 0.5) are dropped.
3. **Answer.** The model answers from those sections only and cites them as `[1]`, `[2]`. Citations to sections it wasn't given are removed. An answer is marked grounded only when it cites a section.
4. **Retry once.** If nothing was found, or the model says the sections don't answer it, the search is reworded once and tried again. A second miss says the knowledge base doesn't cover it.
5. **Check.** A last model call compares the answer with its sections. An answer with a claim the sections don't support is **not shown**; the reply says so (staff can still open the sections). An unreadable check counts as a failed one.

Greetings get a fixed reply, and unclear messages a short question back, without searching. A reply usually takes three model calls (understand, answer, check) and never more than five, each with a 30-second timeout and 60 seconds in all. Set `GEMINI_FAST_MODEL` (for example `gemini-2.5-flash-lite`) to use a cheaper model for the understand, reword, and check steps; the answer always uses `GEMINI_CHAT_MODEL`.

Each answer is saved with its `outcome` (`ANSWERED`, `NOT_FOUND`, `UNVERIFIED`, `CLARIFY`, `CHAT`, and for customers `HANDOVER` or `TICKET_STATUS`) and a short record of the steps taken (intent, searches and their best score, whether it was reworded and checked, model calls, time). The record holds no text from the person or the documents.

### Get help (customers)

Signed-in members with the Customer role ask on the Get help page. Staff get `403` here, and customers get `403` on the staff assistant.

| Endpoint | What it does |
|---|---|
| `POST /api/v1/workspaces/{id}/help/ask` | `{"question": "...", "conversation_id": optional}`. Returns the question, the reply, whether to offer the support team (`handover_offered`), and the request number if the conversation was already passed on. |
| `GET /api/v1/workspaces/{id}/help/conversations` | Your 50 most recent conversations, with their request numbers. |
| `GET /api/v1/workspaces/{id}/help/conversations/{cid}` | One conversation. |
| `DELETE /api/v1/workspaces/{id}/help/conversations/{cid}` | Delete one of your conversations. A request made from it stays. |
| `POST /api/v1/workspaces/{id}/help/conversations/{cid}/handover` | `{"message": "..."}`. Passes the conversation to the support team: see below. |

- Answers come only from documents shared with customers. Customers see which documents an answer cites (title and place), never excerpts, scores, or staff-only documents.
- **Ticket status.** "Where is my ticket 12?" is answered from the customer's own tickets only, looked up on the server; anyone else's ticket number gets "I couldn't find ticket #12 among your tickets". Without a number, it lists their open tickets.
- **Handover.** After a not-found or unconfirmed answer, or when the customer asks for a person, the page offers the support team; the customer can also choose it at any time. Nothing is created until the customer confirms with their own message. The ticket gets that message as the customer's first (public) message, plus an internal note from the AI assistant with the conversation, so staff see what was already tried. A conversation becomes at most one ticket, even if confirmed twice at once (`409` the second time).
- Each customer can ask `AI_CUSTOMER_DAILY_LIMIT` questions (default 50) in any 24 hours, and all customers of a workspace together `AI_CUSTOMER_WORKSPACE_DAILY_LIMIT` (default 500). That pool is counted apart from the team's, so customers can't use up the support team's questions.


### Tuning the threshold

`RAG_MIN_SIMILARITY` decides how close a section must be before it is used. If it is too high, real questions get "couldn't find this". If it is too low, unrelated questions get sent to the model. Measure it on your own documents:

1. Copy `eval/questions.example.json` to `eval/questions.json`. Write 15–30 questions the way customers ask them, typos and short forms included:
   - Most should be questions your documents answer. Put the document title(s) in `expect`, exactly as shown on the Knowledge base page; an unknown title stops the run.
   - Include questions that need two documents, and questions your documents only partly answer.
   - About a third should be off-topic or not covered, such as an order number or a discount you don't offer; give them `"expect": []`.

   Files in `eval/` other than the example are git-ignored, because they can quote customer documents.
2. `python -m app.services.evaluate_rag` lists workspaces and their Ready documents.
3. `python -m app.services.evaluate_rag --workspace <id>` searches only. It shows each question's best scores and, for each threshold from 0.40 to 0.80, how many real questions find their document and how many off-topic ones are refused. It then recommends a value.
4. Set `RAG_MIN_SIMILARITY` in `.env`, restart the API, and check the answers with `python -m app.services.evaluate_rag --workspace <id> --answers`. Each question goes through the agent, as a new conversation, and the report shows its outcome. Add `--threshold 0.55` to try a value before setting it, and `--audience CUSTOMER` to see what customers get (only shared documents are searched; expected titles must be shared documents).

The command uses the API's restricted login and Row Level Security, so it sees what the assistant sees. It saves only its Gemini usage, in `ai_usage_logs` with no user (people's questions always have one), so the cost is visible and counts towards the workspace's daily limit. Each question costs one embedding call, plus the agent's calls with `--answers` (usually three, at most five). When Google asks it to slow down, it waits 20 seconds and tries again, up to three times.

With `gemini-embedding-001`, unrelated text still scores about 0.45–0.55, and real questions usually score 0.58 or more. So the threshold alone can't separate them, and the model is the second filter: it is told to give partial answers whenever a source is relevant, and to refuse only when none is. On the first set of test questions, 0.5 answered every real question and refused every off-topic one.

**Search index.** Migration `0010` adds an HNSW index on the vectors, for cosine distance. PostgreSQL uses it only when it expects it to be faster, so small workspaces keep the exact search. An HNSW index applies the workspace and Ready filters after finding the nearest vectors, which could return too few sections. The search therefore turns on pgvector's iterative scan (`hnsw.iterative_scan = strict_order`, pgvector 0.8 or later) for its own transaction, so it keeps reading until enough sections pass the filters. A PostgreSQL test (it needs pgvector) checks that the indexed search returns the same sections as an exact one.

**Short sections.** When a document is split, sections under 80 characters (a heading on its own, a page footer) are joined to a neighbour from the same page or heading. To apply a change in splitting to documents that are already Ready, run `python -m app.services.embed_missing --all --queue` with the worker running.

**Privacy.** People can delete their own conversations. When a document is deleted, the text its answers quoted is cleared; the answers keep the document's title and show "Document deleted". Usage rows are kept, because they record cost, not content.

Document text is treated as untrusted: it is wrapped in tags it cannot close (look-alike and invisible characters are normalised first, so disguised tags are caught too), and the model is told that nothing inside a source is an instruction. Every section that was given to the model is saved with the answer, marked cited or not; if the document is deleted later, it keeps its title but its excerpt is cleared. Limits: each person can ask 20 questions a minute, each customer `AI_CUSTOMER_DAILY_LIMIT` questions (default 50) a day, and each workspace `AI_DAILY_QUESTION_LIMIT` questions (default 500) in any 24 hours for its support team, plus `AI_CUSTOMER_WORKSPACE_DAILY_LIMIT` (default 500) for its customers. Each usage row records who it answered (STAFF or CUSTOMER; rows from before migration 0011 count as the team's). Going over any of them returns `429`. Each question is counted before Gemini is called, in one step under a lock for the workspace. So requests sent at the same moment can't all get under the limit, and failed attempts count too. When Gemini fails, the response is `503` with a plain message; the attempt is counted and the model calls already made are logged, but no conversation or message is saved.

Every model call is logged in `ai_usage_logs` with its tokens: `EMBED_QUERY` (one per question; the limits count these), `UNDERSTAND`, `GENERATE_ANSWER`, `REWRITE`, `EMBED_REWRITE` (the reworded search), and `VERIFY`.

## Run the API

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Check `GET http://127.0.0.1:8000/api/v1/health`. Interactive OpenAPI docs are at `http://127.0.0.1:8000/docs`.

The protected `GET /api/v1/auth/me` endpoint requires `Authorization: Bearer <access-token>` and returns the verified user's ID and email. `POST /api/v1/profiles/me` idempotently creates or syncs the user's profile from verified token claims; `GET /api/v1/profiles/me` reads that profile. `POST /api/v1/workspaces/onboarding` creates or returns the user's initial workspace. `POST /api/v1/workspaces` creates an additional workspace owned by the authenticated user. `GET /api/v1/workspaces` lists only workspaces where that verified user has a membership. `GET` and `PATCH /api/v1/workspaces/{workspace_id}` read or update a workspace after checking membership; only owners and admins may update it. `GET /api/v1/workspaces/{workspace_id}/members` lists member profile details for workspace owners and admins. `POST /api/v1/workspaces/{workspace_id}/members/invitations` creates a seven-day invitation and sends an email when SMTP is configured; otherwise the team page offers a copyable invite link. Only an SHA-256 hash of the token is stored. An authenticated account with a verified matching email can accept or decline the token through `POST /api/v1/invitations/accept` and `POST /api/v1/invitations/decline`. `POST /api/v1/invitations/preview` needs no sign-in: whoever holds a pending token can see the workspace name, invited email, role, and expiry, so the invitation page can offer account creation. It changes nothing and returns only the reason for a used, revoked, or expired token. People who sign up from that page get no workspace of their own; the token is kept in their Supabase user metadata until they answer, so they return to the invitation after confirming their email. Configure `FRONTEND_BASE_URL`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_SECURE`, `SMTP_STARTTLS`, and `EMAIL_FROM` in the server environment for email delivery. Profile and workspace identities come from verified claims/database results, never request-supplied identity fields. A missing or invalid token returns `401`; unavailable Supabase key discovery/Auth validation returns `503`.

## Member management

| Endpoint | Who | Rules |
|---|---|---|
| `PATCH /api/v1/workspaces/{workspace_id}/members/{user_id}` with `{"role": ...}` | Owner, admin | Role is `ADMIN`, `AGENT`, or `CUSTOMER` |
| `DELETE /api/v1/workspaces/{workspace_id}/members/{user_id}` | Owner, admin | Returns `204` |
| `POST /api/v1/workspaces/{workspace_id}/members/{user_id}/transfer-ownership` | Owner | The target must be an admin; the caller becomes an admin |

An owner can manage admins, agents, and customers; an admin can manage agents and customers only. The owner cannot be changed or removed, so ownership moves only through the transfer endpoint, which locks both membership rows and always leaves exactly one owner. Removing a member revokes pending invitations sent by or to them, and demoting an admin revokes the invitations they sent.

## Customers

All paths start with `/api/v1/workspaces/{workspace_id}/customers`. Owners, admins, and agents may use them; deleting is limited to owners and admins. Customers have no access.

| Endpoint | Notes |
|---|---|
| `GET` | `q` searches name, email, and company; `sort` is `name`, `-name`, `created_at`, or `-created_at`; `page` and `page_size` (up to 100) |
| `POST` | `name` and `email` are required; `phone` and `company` are optional |
| `GET /{customer_id}` | One customer |
| `PATCH /{customer_id}` | Changes only the fields sent |
| `DELETE /{customer_id}` | `409` if the customer has tickets |

An email address is unique within a workspace (`409` otherwise). Each request checks membership and then scopes the database transaction to the workspace (`require_workspace_scope`).

## Tickets

All paths start with `/api/v1/workspaces/{workspace_id}`. Staff (owners, admins, agents) see every ticket in the workspace. A customer sees only tickets for their own customer record, which is linked by the email they were invited with, or created when they first open a request.

| Endpoint | Who | Notes |
|---|---|---|
| `GET /tickets` | Everyone | `q` matches subject, customer name or email, or the number (`42` or `#42`). Filters: `status` and `priority` (repeatable), `assignee` (`me`, `unassigned`, or a user ID), `customer_id`. `sort`: `-updated_at` (default), `-created_at`, `created_at`, `priority`. `page`, `page_size` (up to 100) |
| `POST /tickets` | Everyone | Staff send `customer_id`, `subject`, optional `priority`. Customers send `subject` and `message` only |
| `GET /tickets/{number}` | Everyone | One ticket with full customer details |
| `PATCH /tickets/{number}` | Staff | `status`, `priority`, `category` (null to clear), `assignee_id` (null to unassign) |
| `GET /tickets/{number}/messages` | Everyone | Customers never receive internal notes |
| `POST /tickets/{number}/messages` | Everyone | Staff must send `visibility` (`PUBLIC` or `INTERNAL`); customers' messages are always public |
| `GET /tickets/{number}/events` | Staff | History of creation and of status, priority, category, and assignee changes |
| `GET /assignees` | Staff | Owners, admins, and agents a ticket can be assigned to |
| `GET`/`POST /tickets/{number}/ai/summary` | Staff | The saved AI summary, and writing or refreshing it |
| `POST /tickets/{number}/ai/reply-suggestion` | Staff | A draft reply for the customer's latest message |
| `GET`/`POST /tickets/{number}/ai/classification` | Staff | The last suggested priority and category, and asking for a new one |
| `GET /analytics?days=7\|30\|90` | Staff | Ticket and AI numbers; the `ai` part only for owners and admins |

Rules enforced by the API:

- Only owners and admins can reopen a `CLOSED` ticket. A closed ticket accepts internal notes only.
- Owners and admins can assign any staff member. Agents can only take a ticket or release one assigned to them.
- A customer reply moves a `WAITING_FOR_CUSTOMER` or `RESOLVED` ticket back to `OPEN`.
- `resolved_at` and `closed_at` follow the status. Every change is recorded in the history, which cannot be edited.
- Customers see staff names but not their email addresses.

Ticket numbers start at 1 in each workspace. They come from a counter on the workspace row, which is locked while a ticket is created, so simultaneous requests never get the same number.

### AI help on tickets (staff only)

All of this is for the support team. It reads internal notes, so customers never get any of it, and none of it changes a ticket or sends anything.

- **Summary.** `POST` writes a short summary of the whole conversation, notes included, and saves it on the ticket. `GET` returns it with `stale: true` when messages were added after it was written.
- **Suggested reply.** The customer's latest message is searched against **every** Ready document (staff-only ones too, because only staff see the draft). The model returns a draft and the numbers of the documents it used. The draft is not saved or sent; `grounded` is false when no document backs it, and the page says to check its facts. Internal notes are given for context with an instruction never to quote them.
- **Priority and category.** The model picks one of four priorities and one of six categories (billing, technical, account, order, feedback, other). The suggestion is saved on the ticket but changes nothing: staff apply it with the normal `PATCH`. While a ticket is unassigned the response also names the team member with the fewest open tickets. That is counting, not AI, and agents can only assign themselves.
- **Untrusted text.** Subjects and messages are wrapped in `<ticket>` tags they cannot close (look-alike and invisible characters are normalised), and the model is told they are data. A long thread is cut to its newest 30 messages, each to 1,500 characters and 20,000 in all.
- **Limits.** Each request is counted before Gemini is called, in one step under a lock for the workspace: `AI_TOOLS_DAILY_LIMIT` (default 200) per workspace in 24 hours, and 10 a minute per person. Going over returns `429`. These are separate from assistant questions. Usage rows are `TOOL_REQUEST` (the counted request), `SUMMARIZE`, `SUGGEST_REPLY`, `CLASSIFY` and `EMBED_TOOL`. Gemini failures return a plain `503` and the attempt still counts.

### Answer feedback

`PUT /assistant/messages/{id}/feedback` (staff) and `PUT /help/messages/{id}/feedback` (customers) take `{"rating": "UP"|"DOWN", "reason": optional}` where the reason is one of `INCORRECT`, `INCOMPLETE`, `NOT_RELEVANT`, `OTHER` and only goes with a thumbs down. `DELETE` on the same path takes the rating back. A person can rate only answers in their own conversations, started where they are now, once each (a new rating replaces the old one). No free text is stored. Conversation responses include the person's own rating.

### Analytics

`GET /analytics?days=7|30|90` (default 30) returns, for the last whole UTC days: tickets opened and resolved, open now, counts by status, priority and category, average first public reply and resolution time, a per-day series, and each team member's open and resolved tickets. Owners and admins also get the `ai` part: questions per day for the team and for customers, how replies ended, answer ratings, handovers, ticket-tool use and token totals. Agents get `ai: null`. Averages read at most 20,000 tickets of the period, newest first.

## Database migrations

Alembic uses the SQLAlchemy models and the same psycopg/TLS URL handling. The migrations create:

- `public.profiles`, linked to `auth.users.id`; the profile ID is the Supabase Auth user ID.
- `public.workspaces`, whose creator references a profile and whose slug is globally unique.
- `public.workspace_members`, keyed by `(workspace_id, user_id)` with a constrained role.
- `public.workspace_invitations`, linked to a workspace and inviter profile, with a hashed token, invited email, role, status, expiry, and creation timestamp. A partial unique index prevents multiple pending invitations for the same workspace/email; ownership cannot be granted through invitations.

- `0004_restricted_roles` removes direct browser writes, protects `alembic_version`, and creates the `supportai_app` role for the API.
- `0005_customers_and_tickets` (PostgreSQL 15 or newer) adds `public.customers`, `public.tickets`, `public.ticket_messages`, and `public.ticket_events`, plus a per-workspace ticket counter. The customer and ticket endpoints use them.
- `0011_ai_agent` adds document visibility (every existing document becomes staff only), each answer's outcome and steps, the link from a customer's conversation to the ticket it became (cleared if the ticket is deleted), who each conversation and usage row was for (existing conversations become STAFF), and the agent's usage operations.
- `0012_ai_tools_feedback` adds the `ai_feedback` table (row level security; the API may change only the rating and reason, and delete), ticket categories, the saved summary and last suggestion on tickets, `CATEGORY_CHANGED` history events, and usage operations for the ticket tools.

The support tables are workspace-owned. Their foreign keys include `workspace_id`, so a row cannot refer to another workspace's customer, member, or ticket. Browser roles have no access at all. Row Level Security limits the `supportai_app` role to the workspace chosen with `app.db.workspace_context.use_workspace`, which must be called only after checking membership; with no workspace chosen it sees no rows. The API role cannot delete tickets, messages, or history, or edit messages and history. A connection as the table owner is not limited by these policies.

Profiles are user-owned. Workspaces are tenant roots, and memberships and invitations are scoped to a workspace. RLS limits authenticated Supabase reads to the user's own profile, member workspaces, and permitted membership rows. After migration `0004`, the browser cannot write to any application table and has no access to invitation rows; all changes go through FastAPI. FastAPI must still scope every operation to the verified JWT subject because its direct database connection does not automatically carry that user's JWT.

Review the generated SQL before applying a migration. To preview without changing the database, run `python -m alembic upgrade head --sql`. Once approved, run `python -m alembic upgrade head` from this directory.

## Restricted database role

The API should not connect as the database owner. `supportai_app` may only read and write the four application tables, cannot change the schema, cannot read `auth.users`, and cannot delete profiles, workspaces, or invitations. Row Level Security gives it access to all rows because FastAPI performs the membership and role checks; the database does not isolate tenants from this role.

1. Apply the migrations with the owner connection.
2. In the Supabase SQL editor, create a login that joins the role. Choose a long random password and do not save the statement in the repository:

   ```sql
   CREATE ROLE supportai_api LOGIN PASSWORD '<your-password>' IN ROLE supportai_app;
   ```

3. In `server/.env`, move the current owner connection string to `MIGRATION_DATABASE_URL`. Set `DATABASE_URL` to the same string with the new user and password. With the Supabase session pooler the user name is `supportai_api.<project-ref>`.
4. Verify, then restart the API. The command should report that the role is restricted:

   ```powershell
   python -m app.db.check_connection
   ```

To go back, restore the owner connection string in `DATABASE_URL`. New tables added by later migrations must grant `supportai_app` the privileges they need and add a policy for it.

## Production settings

With `ENVIRONMENT=production` the API refuses to start unless the database, Supabase, Redis and Gemini settings exist, `CORS_ORIGINS` and `FRONTEND_BASE_URL` are public `https://` addresses, and the error names what is missing. `ENABLE_DOCS=false` turns off `/docs`, `/redoc` and `/openapi.json`. `CORS_ORIGINS` is a JSON list, for example `["https://your-site.netlify.app"]`. Deployment is described in [../docs/DEPLOYMENT.md](../docs/DEPLOYMENT.md).

## PostgreSQL tests

Tests in `tests/postgres/` check Row Level Security, role privileges, tenant isolation, and simultaneous changes on a real server. They are skipped unless `TEST_DATABASE_URL` is set, and they refuse a database that already has the application tables or that matches the application's server and user.

Use a disposable database: a local PostgreSQL 15 or newer, or an empty Supabase project kept only for testing (use its session pooler or direct connection and a user that can create roles). The tests apply every migration and revert them afterwards.

```powershell
$env:TEST_DATABASE_URL = "postgresql://postgres@127.0.0.1:5432/supportai_test?sslmode=disable"
python -m pytest tests/postgres
Remove-Item Env:TEST_DATABASE_URL
```

Plain PostgreSQL has no pgvector, so the vector migrations (`0008`, `0010`) are skipped and the vector tests report "skipped". To run everything, use a Supabase test project:

1. In Supabase, create a new free project (for example `supportai-test`). Never use the application's project: the tests create and drop every table.
2. In that project, open **Connect** and copy the **Session pooler** connection string. Replace `[YOUR-PASSWORD]` with the test project's database password.
3. In PowerShell, from `server/`, set the variable for this terminal only. Never put it in `.env`:

   ```powershell
   $env:TEST_DATABASE_URL = "<the test project's session pooler string>"
   python -m pytest tests/postgres -rs
   Remove-Item Env:TEST_DATABASE_URL
   ```

   `-rs` lists anything skipped. With pgvector present, nothing should be skipped.
4. The run leaves the project empty again. Keep the project for future runs, or pause it in Supabase when you're not using it.

## Current boundary

Supabase handles browser sign-in, signup, password recovery, refresh, and logout. FastAPI verifies bearer tokens, synchronizes profiles, and manages workspace creation, listing, detail, member listing, role changes, member removal, ownership transfer, owner/admin updates, invitation creation, and invitation acceptance/decline. The dashboard can switch among the current user's workspaces. Settings displays the authenticated account and profile, reads workspace details, and supports workspace create/update. The Team Members page lists and manages members and creates invitations; the public invitation page routes recipients through sign-in before responding. SMTP email delivery is optional until SMTP settings are configured.
