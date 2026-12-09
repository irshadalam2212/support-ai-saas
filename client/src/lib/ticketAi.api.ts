/**
 * AI help on one ticket, for the support team only: a summary, a draft reply, and a suggested
 * priority and category. Nothing here changes a ticket or sends anything to a customer.
 */
import { z } from "zod";

import { apiRequest } from "@/lib/fastapi.api";
import { TICKET_CATEGORIES, TICKET_PRIORITIES } from "@/lib/tickets.api";

const timestamp = z.string().datetime({ offset: true });

const summarySchema = z.object({
  summary: z.string().nullable(),
  generated_at: timestamp.nullable(),
  // True when messages were added after the summary was written.
  stale: z.boolean(),
});

const replySchema = z.object({
  draft: z.string(),
  // False when no document backs the draft, so its facts need checking before it is sent.
  grounded: z.boolean(),
  sources: z.array(
    z.object({
      rank: z.number().int().positive(),
      document_title: z.string(),
      location: z.record(z.string(), z.unknown()),
      used: z.boolean(),
    }),
  ),
});

const classificationSchema = z.object({
  priority: z.enum(TICKET_PRIORITIES).nullable(),
  category: z.enum(TICKET_CATEGORIES).nullable(),
  suggested_at: timestamp.nullable(),
  current_priority: z.enum(TICKET_PRIORITIES),
  current_category: z.enum(TICKET_CATEGORIES).nullable(),
  assignee: z
    .object({
      id: z.string().uuid(),
      name: z.string().nullable(),
      email: z.string().nullable(),
      open_tickets: z.number().int().nonnegative(),
      can_assign: z.boolean(),
    })
    .nullable(),
});

export type TicketSummary = z.infer<typeof summarySchema>;
export type ReplySuggestion = z.infer<typeof replySchema>;
export type Classification = z.infer<typeof classificationSchema>;

function aiPath(workspaceId: string, number: number, tool: string) {
  return `/workspaces/${encodeURIComponent(workspaceId)}/tickets/${number}/ai/${tool}`;
}

function parsed<T>(schema: z.ZodType<T>, result: unknown): T {
  const outcome = schema.safeParse(result);
  if (!outcome.success) throw new Error("SupportAI returned an unexpected reply.");
  return outcome.data;
}

export async function getSummary(token: string, workspaceId: string, number: number) {
  return parsed(summarySchema, await apiRequest(aiPath(workspaceId, number, "summary"), token, "GET"));
}

export async function writeSummary(token: string, workspaceId: string, number: number) {
  return parsed(summarySchema, await apiRequest(aiPath(workspaceId, number, "summary"), token, "POST"));
}

export async function suggestReply(token: string, workspaceId: string, number: number) {
  return parsed(replySchema, await apiRequest(aiPath(workspaceId, number, "reply-suggestion"), token, "POST"));
}

export async function getClassification(token: string, workspaceId: string, number: number) {
  return parsed(classificationSchema, await apiRequest(aiPath(workspaceId, number, "classification"), token, "GET"));
}

export async function suggestClassification(token: string, workspaceId: string, number: number) {
  return parsed(classificationSchema, await apiRequest(aiPath(workspaceId, number, "classification"), token, "POST"));
}
