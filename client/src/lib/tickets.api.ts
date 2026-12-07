import { z } from "zod";

import { apiRequest } from "@/lib/fastapi.api";

export const TICKET_STATUSES = ["OPEN", "IN_PROGRESS", "WAITING_FOR_CUSTOMER", "RESOLVED", "CLOSED"] as const;
export const TICKET_PRIORITIES = ["LOW", "MEDIUM", "HIGH", "URGENT"] as const;

const timestamp = z.string().datetime({ offset: true });
const person = z.object({ id: z.string().uuid(), name: z.string().nullable(), email: z.string().nullable() });

const ticketSchema = z.object({
  id: z.string().uuid(),
  number: z.number().int().positive(),
  subject: z.string(),
  status: z.enum(TICKET_STATUSES),
  priority: z.enum(TICKET_PRIORITIES),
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
