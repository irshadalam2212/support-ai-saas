/** Analytics for the support team. The AI numbers come only for owners and admins (otherwise null). */
import { z } from "zod";

import { REPLY_OUTCOMES } from "@/lib/assistant.api";
import { apiRequest } from "@/lib/fastapi.api";
import { TICKET_CATEGORIES, TICKET_PRIORITIES, TICKET_STATUSES } from "@/lib/tickets.api";

/** The periods the server accepts. */
export const PERIODS = [7, 30, 90] as const;
export type Period = (typeof PERIODS)[number];

const audience = z.enum(["STAFF", "CUSTOMER"]);
const counts = <K extends readonly [string, ...string[]]>(keys: K) =>
  z.object(Object.fromEntries(keys.map((key) => [key, z.number().int().nonnegative()])) as Record<K[number], z.ZodNumber>);

const analyticsSchema = z.object({
  period: z.object({ days: z.number().int().positive(), start: z.string(), end: z.string() }),
  tickets: z.object({
    created: z.number().int().nonnegative(),
    resolved: z.number().int().nonnegative(),
    open_now: z.number().int().nonnegative(),
    by_status: counts(TICKET_STATUSES),
    by_priority: counts(TICKET_PRIORITIES),
    by_category: counts(TICKET_CATEGORIES),
    uncategorised: z.number().int().nonnegative(),
    avg_first_response_hours: z.number().nullable(),
    answered: z.number().int().nonnegative(),
    avg_resolution_hours: z.number().nullable(),
    daily: z.array(z.object({ date: z.string(), created: z.number().int(), resolved: z.number().int() })),
  }),
  agents: z.array(
    z.object({
      user_id: z.string().uuid(),
      name: z.string().nullable(),
      email: z.string().nullable(),
      open: z.number().int(),
      resolved: z.number().int(),
    }),
  ),
  ai: z
    .object({
      questions_staff: z.number().int(),
      questions_customer: z.number().int(),
      daily: z.array(z.object({ date: z.string(), staff: z.number().int(), customer: z.number().int() })),
      outcomes: z.array(z.object({ audience, outcome: z.enum(REPLY_OUTCOMES), count: z.number().int() })),
      feedback: z.array(z.object({ audience, rating: z.enum(["UP", "DOWN"]), count: z.number().int() })),
      handovers: z.number().int(),
      tool_requests: z.number().int(),
      summaries: z.number().int(),
      reply_suggestions: z.number().int(),
      classifications: z.number().int(),
      model_calls: z.number().int(),
      input_tokens: z.number().int(),
      output_tokens: z.number().int(),
    })
    .nullable(),
});

export type Analytics = z.infer<typeof analyticsSchema>;

export async function getAnalytics(accessToken: string, workspaceId: string, days: Period): Promise<Analytics> {
  const result = await apiRequest(`/workspaces/${encodeURIComponent(workspaceId)}/analytics?days=${days}`, accessToken, "GET");
  const parsed = analyticsSchema.safeParse(result);
  if (!parsed.success) throw new Error("SupportAI returned unexpected analytics.");
  return parsed.data;
}
