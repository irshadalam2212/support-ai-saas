# SupportAI: how it works, how to use it, and why

SupportAI is a customer support workspace with an AI assistant that answers from **your own documents**.
A company keeps its tickets, customers and knowledge in one place. Its team gets AI help to answer faster.
Its customers get instant answers and a way to reach a person when the AI is not enough.

## 1. The idea in one picture

```
                       ┌────────────────────────────────────────────┐
  Knowledge base  ───► │  Sections + embeddings (searchable by      │
  (PDF, TXT, MD)       │  meaning, per workspace, row-level secured)│
                       └───────────────┬────────────────────────────┘
                                       │ retrieved as evidence
   Customer ──► Get help (AI) ─────────┤                       ┌──────────────┐
        │            │ cannot answer?  │                       │ Support team │
        │            └─ hand over ─────┼──► Ticket ◄───────────┤ AI assistant,│
        └──────► My requests (ticket) ─┘      │                │ summaries,   │
                                              ▼                │ drafts       │
                                  Replies, internal notes,     └──────────────┘
                                  status, priority, history ──► Analytics
```

**Why this design:** an AI that answers from the open internet makes things up. This one is only allowed to answer
from documents the company uploaded, shows which section it used, and says "I don't know" when nothing matches.
A person is always one step away through a ticket.

## 2. Who uses it (roles)

Every person belongs to one or more **workspaces** (one per company). In each workspace they hold one role.

| Role | Who | Can do |
|---|---|---|
| **Owner** | The person who created the workspace | Everything, including settings, members and ownership transfer. |
| **Admin** | Trusted team lead | Edit the workspace, invite people, manage agents and customers, see the AI usage numbers in Analytics. |
| **Agent** | Support staff | Work tickets, use the knowledge base and AI assistant, see customers and analytics. Cannot change settings or members. |
| **Customer** | The company's client | See and create **only their own** tickets, use "Get help". Never sees internal notes, internal documents or the AI's tools. |

**Why roles:** a customer must never see another customer's data, or the team's private notes. The server checks the role
on every request, and the database also separates workspaces, so a bug in one layer does not expose data.

## 3. First-time setup (the owner)

1. **Sign up** at the site and confirm the email. Use **Forgot password** if needed.
2. **Create a workspace** (company name; the address slug is made from it). *Why:* a workspace is the boundary
   for all data: tickets, customers, documents and AI usage never cross it.
3. **Invite your team** under **Settings → Team members**: enter an email and a role (Admin, Agent or Customer).
   The person gets an email, or you copy the invitation link if email is not configured. They open it, sign in with
   that same email, and accept. *Why:* only invited people can join, and the invitation expires.
4. **Add customers** under **Customers**, so tickets can be linked to the right person or company.
5. **Upload documents** to the **Knowledge base** (next section). Until you do, the AI has nothing to answer from.

## 4. The knowledge base (what the AI knows)

**Where:** Knowledge base (owner, admin, agent).

1. **Upload** a PDF, a text file or a Markdown file, up to 5 MB each.
2. **Choose who may see it:**
   - **Internal:** only your team's assistant uses it (policies, runbooks, pricing rules).
   - **Customers:** the customer help assistant may also use it (public FAQs, how-tos).
   *Why:* a customer-facing AI must never repeat internal material. New and existing documents default to internal.
3. **Wait for processing.** A background worker reads the file, splits it into sections, and turns each section into
   an embedding (a list of numbers that captures its meaning). Status moves Pending → Processing → **Ready**
   (or Failed, with the reason; you can process it again). *Why a worker:* reading a large PDF must not freeze the website.
4. **Search and filter** by document, and delete what is outdated. Deleting removes the sections too.

**Tips:** one topic per document, clear headings, and keep documents current. Answers are only as good as the source.
A scanned PDF with no text cannot be read.

## 5. Tickets (the daily work)

**Where:** Tickets (staff) or My requests (customers).

### Life of a ticket

```
Customer or agent creates ─► OPEN ─► IN_PROGRESS ─► WAITING_FOR_CUSTOMER ─► RESOLVED ─► CLOSED
                                         ▲_______________________│  (a customer reply reopens it)
```

1. **Create:** a customer opens a request (subject, message). Staff can also create one for a customer.
2. **Triage:** set **priority** (Low, Medium, High, Urgent), **category** (Billing, Technical, Account, Order,
   Feedback, Other) and **assignee**. *Why:* it decides who works on it, in what order, and what Analytics shows.
3. **Reply:** the conversation shows every message. Two kinds exist:
   - **Public reply:** the customer sees it.
   - **Internal note:** staff only, for hand-offs and context. The customer can never see it.
4. **Move the status** as work progresses. When a customer replies to a ticket that is waiting for them or already resolved, it is reopened.
5. **History:** every status, priority, category and assignee change is recorded and cannot be edited, so you can
   always see who changed what and when. *Why:* accountability, and a clear picture for the next agent.

### AI help on a ticket (staff only)

All of these appear on the ticket and use the ticket's own conversation as input. Nothing is sent to the customer
until a person sends it.

| Button | What it does | Why use it |
|---|---|---|
| **Summary** | A short summary of a long thread. It tells you when it is out of date after new messages. | Pick up a ticket in seconds instead of rereading 30 messages. |
| **Suggest a reply** | Drafts an answer using the thread and your documents, and lists which sections it used. **Use this draft** puts it in the reply box to edit. | Faster, more consistent replies. You stay the author. |
| **Suggest priority and category** | Proposes values, plus a hint on the least busy teammate. You accept or change them. | Fast triage, and fairer workload. |

**Guardrails:** the AI only proposes; a person confirms. The model's output is checked against allowed values.
Text from customers is treated as data, not instructions, so "ignore your rules" inside a ticket does not work.
Each workspace has a daily limit (default 200 ticket tool requests) and each person 10 per minute, to control cost and abuse.

## 6. The AI assistant (for the team)

**Where:** AI assistant (staff).

Ask a question in plain language ("What is our refund window for annual plans?"). The assistant:

1. **Understands** the question (is it a real question, small talk, or about the team?).
2. **Searches** your documents by meaning, in your workspace only (staff may use internal and customer documents).
3. **Answers** only from what it found, and shows **sources** (document, section or page) you can open.
4. **Checks itself.** If the sources do not support an answer, it says it does not know rather than guessing.

Conversations are saved per person, private to them, and can be deleted. **Rate the answer** with a thumbs up or
down and an optional reason (wrong, incomplete, outdated, unclear…).
*Why feedback:* it tells you which documents are weak. See Analytics.

Limits: questions up to 2,000 characters. The team shares a daily workspace limit (default 500 questions).

## 7. Get help (for customers)

**Where:** Get help (customers).

1. The customer asks a question. The assistant answers **only from documents marked "Customers"**, with no
   internal material and no staff tools.
2. If the answer is wrong or missing, the customer rates it and can **hand over to a person**. The chat turns into
   a ticket with the conversation attached, so the customer never has to repeat themselves.
3. They follow progress in **My requests**.

**Why:** the common questions are answered instantly at any hour, and the team only sees the cases that need a human.
Customers have their own pool (default 500 questions per workspace a day) and a personal limit (default 50 a day), so one
customer, or a flood of anonymous questions, cannot use up the team's budget.

## 8. Analytics

**Where:** Analytics (staff). Choose 7, 30 or 90 days (UTC days).

- **Tickets:** created and resolved per day, open now, by status, by priority.
- **Speed:** average first response and average time to resolve.
- **Workload:** tickets per assignee.
- **AI** (owner and admin only): questions asked, answered versus "don't know", handovers to tickets, thumbs up and down,
  and the top reasons answers were rated down.

**Why:** to see whether the team is keeping up and whether the knowledge base is working. Many "don't know" answers or
thumbs down on one topic mean a document is missing or out of date: fix the document, not the AI.

## 9. A typical day

| Time | Who | What happens |
|---|---|---|
| Setup | Owner | Creates the workspace, invites agents, uploads policies and FAQs. |
| Morning | Customer | Asks "How do I change my plan?" in **Get help**; gets an answer with its source. |
| Morning | Customer | Another question has no answer; they hand over; a ticket appears. |
| Midday | Agent | Opens **Tickets**, reads the AI **summary**, uses **Suggest a reply**, edits it, sends it, sets the status to Waiting for customer. |
| Midday | Agent | Leaves an **internal note** for the billing team; the customer cannot see it. |
| Afternoon | Admin | Opens **Analytics**, sees a spike of "don't know" about refunds, and uploads the missing policy. |
| Next day | All | The same question is now answered instantly. |

## 10. Why it is built this way (so you can trust it)

- **Answers from your documents, with sources:** less guessing, and every claim can be checked.
- **Workspace isolation in the database itself (row-level security):** even a server bug should not leak another company's data.
- **Staff and customer separation:** two audiences, two document sets, two AI pools. Internal notes and internal documents never reach customers.
- **Limits everywhere:** upload size, question length, daily and per-minute AI limits, so costs and abuse stay bounded.
- **Human in the loop:** the AI drafts and suggests; people decide and send.
- **Background processing:** heavy work (reading PDFs, creating embeddings) happens off the web request.
- **Private storage:** uploaded files live in a private bucket, reachable only through the API after a permission check.

## 11. Current limits (honest list)

- **Billing, Integrations, Security settings and AI settings pages** are marked "Coming soon".
- Document types: PDF, TXT and Markdown only; no web pages, Word files or images, and scanned PDFs without text cannot be read.
- Answers cover documents in **Ready** status only; a new upload takes a moment to become searchable.
- Analytics are based on UTC days and some figures are approximate (for example, resolved tickets are credited to the current assignee).
- The AI can be wrong. Treat suggestions as drafts, check the shown sources, and keep documents current.
- Free hosting tiers (Supabase, Gemini) have usage limits and may pause when idle.

## 12. Quick start by role

- **Owner:** create workspace → invite team → upload documents (Internal and Customers) → check Analytics weekly.
- **Admin:** manage members and customers → keep documents current → review AI feedback in Analytics.
- **Agent:** Tickets → open one → read the summary → suggest a reply → edit → send → set status. Ask the AI assistant for policy questions.
- **Customer:** Get help for quick answers → hand over if needed → follow My requests.
