/**
 * AI assistant API client. Answers come only from the workspace's knowledge base.
 *
 * An API server older than Phase 6 answers these requests with 404; the page then
 * says the assistant isn't connected instead of showing an error.
 */
import { z } from "zod";

import { apiRequest } from "@/lib/fastapi.api";

/** Same limit as the server. */
export const MAX_QUESTION_CHARS = 2000;
/** Same limit as the server: documents one question can be limited to. */
export const MAX_SEARCH_SOURCES = 20;

/** The server's reply when the knowledge base doesn't cover a question (server/app/ai/rag_chain.py). */
export const NOT_FOUND_ANSWER =
  "I couldn't find this in the knowledge base. Try rephrasing the question, or add a document that covers it.";

/**
 * What kind of reply an answer is (server/app/models/ai.py REPLY_OUTCOMES). Null for questions
 * and for answers saved before the assistant checked its answers.
 */
export const REPLY_OUTCOMES = ["ANSWERED", "CLARIFY", "NOT_FOUND", "UNVERIFIED", "TICKET_STATUS", "HANDOVER", "CHAT"] as const;
export type ReplyOutcome = (typeof REPLY_OUTCOMES)[number];

const timestamp = z.string().datetime({ offset: true });

/** Why an answer got a thumbs down (server/app/models/ai.py FEEDBACK_REASONS). */
export const FEEDBACK_REASONS = ["INCORRECT", "INCOMPLETE", "NOT_RELEVANT", "OTHER"] as const;
export type FeedbackReason = (typeof FEEDBACK_REASONS)[number];

/** The signed-in person's own rating of an answer. */
export const feedbackSchema = z.object({
  rating: z.enum(["UP", "DOWN"]),
  reason: z.enum(FEEDBACK_REASONS).nullable(),
});
export type Feedback = z.infer<typeof feedbackSchema>;

const sourceSchema = z.object({
  rank: z.number().int().positive(),
  cited: z.boolean(),
  similarity: z.number(),
  document_title: z.string(),
  excerpt: z.string(),
  location: z.record(z.string(), z.unknown()),
  source_id: z.string().uuid().nullable(),
  chunk_id: z.string().uuid().nullable(),
});

const messageSchema = z.object({
  id: z.string().uuid(),
  role: z.enum(["USER", "ASSISTANT"]),
  content: z.string(),
  grounded: z.boolean().nullable(),
  outcome: z.enum(REPLY_OUTCOMES).nullable().default(null),
  created_at: timestamp,
  sources: z.array(sourceSchema),
  feedback: feedbackSchema.nullable().default(null),
});

const askResponseSchema = z.object({
  conversation_id: z.string().uuid(),
  question: messageSchema,
  answer: messageSchema,
});

const conversationSummarySchema = z.object({
  id: z.string().uuid(),
  title: z.string(),
  created_at: timestamp,
  updated_at: timestamp,
});

const conversationListSchema = z.object({ items: z.array(conversationSummarySchema) });

const conversationDetailSchema = conversationSummarySchema.extend({ messages: z.array(messageSchema) });

export type AnswerSource = z.infer<typeof sourceSchema>;
export type AssistantMessage = z.infer<typeof messageSchema>;
export type AskResponse = z.infer<typeof askResponseSchema>;
export type ConversationSummary = z.infer<typeof conversationSummarySchema>;
export type ConversationDetail = z.infer<typeof conversationDetailSchema>;

function assistantPath(workspaceId: string) {
  return `/workspaces/${encodeURIComponent(workspaceId)}/assistant`;
}

/** Whether a reply says nothing was found, including answers saved before outcomes existed. */
export function isNotFound(message: Pick<AssistantMessage, "outcome" | "content">) {
  return message.outcome === "NOT_FOUND" || (message.outcome === null && message.content === NOT_FOUND_ANSWER);
}

export async function askQuestion(
  accessToken: string,
  workspaceId: string,
  question: string,
  conversationId: string | null,
  /** Empty means every Ready document. */
  sourceIds: string[] = [],
): Promise<AskResponse> {
  const body = {
    question,
    ...(conversationId ? { conversation_id: conversationId } : {}),
    ...(sourceIds.length ? { source_ids: sourceIds } : {}),
  };
  const parsed = askResponseSchema.safeParse(await apiRequest(`${assistantPath(workspaceId)}/ask`, accessToken, "POST", body));
  if (!parsed.success) throw new Error("SupportAI returned an unexpected answer.");
  return parsed.data;
}

export async function listConversations(accessToken: string, workspaceId: string): Promise<ConversationSummary[]> {
  const parsed = conversationListSchema.safeParse(await apiRequest(`${assistantPath(workspaceId)}/conversations`, accessToken, "GET"));
  if (!parsed.success) throw new Error("SupportAI returned an unexpected list of conversations.");
  return parsed.data.items;
}

export async function getConversation(accessToken: string, workspaceId: string, conversationId: string): Promise<ConversationDetail> {
  const parsed = conversationDetailSchema.safeParse(
    await apiRequest(`${assistantPath(workspaceId)}/conversations/${encodeURIComponent(conversationId)}`, accessToken, "GET"),
  );
  if (!parsed.success) throw new Error("SupportAI returned an unexpected conversation.");
  return parsed.data;
}

export async function deleteConversation(accessToken: string, workspaceId: string, conversationId: string): Promise<void> {
  await apiRequest(`${assistantPath(workspaceId)}/conversations/${encodeURIComponent(conversationId)}`, accessToken, "DELETE");
}

/** Where in its document a section came from: "Page 3" or "Billing › Refunds". */
export function describeLocation(location: Record<string, unknown>): string | null {
  if (typeof location.page === "number") return `Page ${location.page}`;
  if (Array.isArray(location.headings) && location.headings.length > 0) {
    return location.headings.filter((h) => typeof h === "string").join(" › ") || null;
  }
  return null;
}

/** The answer as plain text for pasting into a reply: no citation numbers or bold markers. */
export function plainAnswer(text: string) {
  return text
    .replace(/\s*\[\d{1,2}\]/g, "")
    .replace(/\*\*([^*\n]+)\*\*/g, "$1")
    .replace(/[ \t]+([.,;:!?])/g, "$1")
    .trim();
}

/** Rates an answer in the staff assistant or on Get help, replacing any earlier rating of the person's own. */
export async function rateAnswer(
  accessToken: string,
  area: "assistant" | "help",
  workspaceId: string,
  messageId: string,
  feedback: Feedback,
): Promise<Feedback> {
  const path = `/workspaces/${encodeURIComponent(workspaceId)}/${area}/messages/${encodeURIComponent(messageId)}/feedback`;
  const parsed = feedbackSchema.safeParse(await apiRequest(path, accessToken, "PUT", feedback));
  if (!parsed.success) throw new Error("SupportAI returned an unexpected reply.");
  return parsed.data;
}

export async function takeBackRating(
  accessToken: string,
  area: "assistant" | "help",
  workspaceId: string,
  messageId: string,
): Promise<void> {
  await apiRequest(
    `/workspaces/${encodeURIComponent(workspaceId)}/${area}/messages/${encodeURIComponent(messageId)}/feedback`,
    accessToken,
    "DELETE",
  );
}
