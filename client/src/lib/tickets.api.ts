import { z } from "zod";

import { apiRequest } from "@/lib/fastapi.api";

export const TICKET_STATUSES = ["OPEN", "IN_PROGRESS", "WAITING_FOR_CUSTOMER", "RESOLVED", "CLOSED"] as const;
export const TICKET_PRIORITIES = ["LOW", "MEDIUM", "HIGH", "URGENT"] as const;
/** What a ticket is about (server/app/models/support.py TICKET_CATEGORIES). */
export const TICKET_CATEGORIES = ["BILLING", "TECHNICAL", "ACCOUNT", "ORDER", "FEEDBACK", "OTHER"] as const;

const timestamp = z.string().datetime({ offset: true });
const person = z.object({ id: z.string().uuid(), name: z.string().nullable(), email: z.string().nullable() });

const ticketSchema = z.object({
  id: z.string().uuid(),
  number: z.number().int().positive(),
  subject: z.string(),
  status: z.enum(TICKET_STATUSES),
  priority: z.enum(TICKET_PRIORITIES),
  category: z.enum(TICKET_CATEGORIES).nullable().default(null),
  customer: z.object({ id: z.string().uuid(), name: z.string(), email: z.string() }),
  assignee: person.nullable(),
  created_at: timestamp,
  updated_at: timestamp,
  last_message_at: timestamp.nullable(),
  resolved_at: timestamp.nullable(),
  closed_at: timestamp.nullable(),
});

const ticketDetailSchema = ticketSchema.extend({
  customer: z.object({
    id: z.string().uuid(),
    name: z.string(),
    email: z.string(),
    phone: z.string().nullable(),
    company: z.string().nullable(),
    created_at: timestamp,
    updated_at: timestamp,
  }),
  created_by: person.nullable(),
});

const ticketListSchema = z.object({
  items: z.array(ticketSchema),
  total: z.number().int().nonnegative(),
  page: z.number().int().positive(),
  page_size: z.number().int().positive(),
});

export type TicketStatus = (typeof TICKET_STATUSES)[number];
export type TicketPriority = (typeof TICKET_PRIORITIES)[number];
export type TicketCategory = (typeof TICKET_CATEGORIES)[number];
export type TicketPerson = z.infer<typeof person>;
export type Ticket = z.infer<typeof ticketSchema>;
export type TicketDetail = z.infer<typeof ticketDetailSchema>;
export type TicketList = z.infer<typeof ticketListSchema>;
export type TicketSort = "-updated_at" | "-created_at" | "created_at" | "priority";

export type TicketListQuery = {
  q: string;
  statuses: TicketStatus[];
  priority: TicketPriority | null;
  assignee: "me" | "unassigned" | null;
  sort: TicketSort;
  page: number;
  pageSize: number;
};

function ticketsPath(workspaceId: string) {
  return `/workspaces/${encodeURIComponent(workspaceId)}/tickets`;
}

function toDetail(result: unknown): TicketDetail {
  const parsed = ticketDetailSchema.safeParse(result);
  if (!parsed.success) throw new Error("SupportAI returned an unexpected ticket.");
  return parsed.data;
}

export async function listTickets(accessToken: string, workspaceId: string, query: TicketListQuery): Promise<TicketList> {
  const params = new URLSearchParams({ sort: query.sort, page: String(query.page), page_size: String(query.pageSize) });
  if (query.q.trim()) params.set("q", query.q.trim());
  for (const status of query.statuses) params.append("status", status);
  if (query.priority) params.set("priority", query.priority);
  if (query.assignee) params.set("assignee", query.assignee);
  const result = await apiRequest(`${ticketsPath(workspaceId)}?${params}`, accessToken, "GET");
  const parsed = ticketListSchema.safeParse(result);
  if (!parsed.success) throw new Error("SupportAI returned an unexpected ticket list.");
  return parsed.data;
}

export async function getTicket(accessToken: string, workspaceId: string, number: number): Promise<TicketDetail> {
  return toDetail(await apiRequest(`${ticketsPath(workspaceId)}/${number}`, accessToken, "GET"));
}

export async function createTicket(
  accessToken: string,
  workspaceId: string,
  values: { customerId: string; subject: string; priority: TicketPriority },
): Promise<TicketDetail> {
  const body = { customer_id: values.customerId, subject: values.subject, priority: values.priority };
  return toDetail(await apiRequest(ticketsPath(workspaceId), accessToken, "POST", body));
}

// Conversation, history, and changes

const messageSchema = z.object({
  id: z.string().uuid(),
  sender_type: z.enum(["AGENT", "CUSTOMER", "SYSTEM"]),
  sender: person.nullable(),
  visibility: z.enum(["PUBLIC", "INTERNAL"]),
  body: z.string(),
  created_at: timestamp,
});

const eventSchema = z.object({
  id: z.string().uuid(),
  event_type: z.enum(["CREATED", "STATUS_CHANGED", "PRIORITY_CHANGED", "ASSIGNEE_CHANGED", "CATEGORY_CHANGED"]),
  actor: person.nullable(),
  old_value: z.string().nullable(),
  new_value: z.string().nullable(),
  old_assignee: person.nullable(),
  new_assignee: person.nullable(),
  created_at: timestamp,
});

const staffMemberSchema = person.extend({ role: z.enum(["OWNER", "ADMIN", "AGENT"]) });

export type TicketMessage = z.infer<typeof messageSchema>;
export type TicketEvent = z.infer<typeof eventSchema>;
export type StaffMember = z.infer<typeof staffMemberSchema>;
export type MessageVisibility = TicketMessage["visibility"];
export type TicketChanges = {
  status?: TicketStatus;
  priority?: TicketPriority;
  category?: TicketCategory | null;
  assignee_id?: string | null;
};

function parsed<T>(schema: z.ZodType<T>, result: unknown, what: string): T {
  const outcome = schema.safeParse(result);
  if (!outcome.success) throw new Error(`SupportAI returned an unexpected ${what}.`);
  return outcome.data;
}

export async function listMessages(accessToken: string, workspaceId: string, number: number) {
  const result = await apiRequest(`${ticketsPath(workspaceId)}/${number}/messages`, accessToken, "GET");
  return parsed(z.array(messageSchema), result, "conversation");
}

export async function listEvents(accessToken: string, workspaceId: string, number: number) {
  const result = await apiRequest(`${ticketsPath(workspaceId)}/${number}/events`, accessToken, "GET");
  return parsed(z.array(eventSchema), result, "ticket history");
}

/** Staff must say who may see a message. Customers always write public replies. */
export async function postMessage(
  accessToken: string,
  workspaceId: string,
  number: number,
  body: string,
  visibility?: MessageVisibility,
) {
  const payload = visibility ? { body, visibility } : { body };
  const result = await apiRequest(`${ticketsPath(workspaceId)}/${number}/messages`, accessToken, "POST", payload);
  return parsed(messageSchema, result, "message");
}

export async function updateTicket(accessToken: string, workspaceId: string, number: number, changes: TicketChanges) {
  return toDetail(await apiRequest(`${ticketsPath(workspaceId)}/${number}`, accessToken, "PATCH", changes));
}

export async function listAssignees(accessToken: string, workspaceId: string) {
  const result = await apiRequest(`/workspaces/${encodeURIComponent(workspaceId)}/assignees`, accessToken, "GET");
  return parsed(z.array(staffMemberSchema), result, "list of assignees");
}

/** A customer opens a request for themselves, describing it in the first message. */
export async function openRequest(accessToken: string, workspaceId: string, subject: string, message: string) {
  return toDetail(await apiRequest(ticketsPath(workspaceId), accessToken, "POST", { subject, message }));
}
