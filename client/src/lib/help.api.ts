/**
 * Get help: the assistant for signed-in customers, and passing a conversation to the support team.
 *
 * Answers come only from documents the workspace shares with customers. Customers see only the
 * documents an answer cites (title and place), never excerpts or internal documents.
 */
import { z } from "zod";

import { feedbackSchema, REPLY_OUTCOMES } from "@/lib/assistant.api";
import { apiRequest } from "@/lib/fastapi.api";

/** Same limit as the server: a ticket message. */
export const MAX_HANDOVER_CHARS = 10_000;

const timestamp = z.string().datetime({ offset: true });

const sourceSchema = z.object({
  rank: z.number().int().positive(),
  document_title: z.string(),
  location: z.record(z.string(), z.unknown()),
});

const messageSchema = z.object({
  id: z.string().uuid(),
  role: z.enum(["USER", "ASSISTANT"]),
  content: z.string(),
  outcome: z.enum(REPLY_OUTCOMES).nullable(),
  created_at: timestamp,
  sources: z.array(sourceSchema),
  feedback: feedbackSchema.nullable().default(null),
});

const askResponseSchema = z.object({
  conversation_id: z.string().uuid(),
  question: messageSchema,
  answer: messageSchema,
  handover_offered: z.boolean(),
  ticket_number: z.number().int().positive().nullable(),
});

const summarySchema = z.object({
  id: z.string().uuid(),
  title: z.string(),
  created_at: timestamp,
  updated_at: timestamp,
  ticket_number: z.number().int().positive().nullable(),
});

const listSchema = z.object({ items: z.array(summarySchema) });

const detailSchema = summarySchema.extend({
  messages: z.array(messageSchema),
  handover_offered: z.boolean(),
});

const handoverSchema = z.object({
  conversation_id: z.string().uuid(),
  ticket_number: z.number().int().positive(),
});

export type HelpSource = z.infer<typeof sourceSchema>;
export type HelpMessage = z.infer<typeof messageSchema>;
export type HelpAskResponse = z.infer<typeof askResponseSchema>;
export type HelpConversationSummary = z.infer<typeof summarySchema>;
export type HelpConversation = z.infer<typeof detailSchema>;

function helpPath(workspaceId: string, conversationId?: string) {
  const base = `/workspaces/${encodeURIComponent(workspaceId)}/help`;
  return conversationId ? `${base}/conversations/${encodeURIComponent(conversationId)}` : base;
}

function parse<T>(schema: z.ZodType<T>, value: unknown, what: string): T {
  const parsed = schema.safeParse(value);
  if (!parsed.success) throw new Error(`SupportAI returned an unexpected ${what}.`);
  return parsed.data;
}

export async function askHelp(
  accessToken: string,
  workspaceId: string,
  question: string,
  conversationId: string | null,
): Promise<HelpAskResponse> {
  const body = { question, ...(conversationId ? { conversation_id: conversationId } : {}) };
  return parse(askResponseSchema, await apiRequest(`${helpPath(workspaceId)}/ask`, accessToken, "POST", body), "answer");
}

export async function listHelpConversations(accessToken: string, workspaceId: string): Promise<HelpConversationSummary[]> {
  return parse(listSchema, await apiRequest(`${helpPath(workspaceId)}/conversations`, accessToken, "GET"), "list of conversations").items;
}

export async function getHelpConversation(accessToken: string, workspaceId: string, conversationId: string): Promise<HelpConversation> {
  return parse(detailSchema, await apiRequest(helpPath(workspaceId, conversationId), accessToken, "GET"), "conversation");
}

export async function deleteHelpConversation(accessToken: string, workspaceId: string, conversationId: string): Promise<void> {
  await apiRequest(helpPath(workspaceId, conversationId), accessToken, "DELETE");
}

/** Opens a ticket from the conversation, with the customer's message as its first message. */
export async function handOver(accessToken: string, workspaceId: string, conversationId: string, message: string) {
  const result = await apiRequest(`${helpPath(workspaceId, conversationId)}/handover`, accessToken, "POST", { message });
  return parse(handoverSchema, result, "ticket").ticket_number;
}
