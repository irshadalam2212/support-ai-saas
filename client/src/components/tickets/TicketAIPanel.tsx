import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, LoaderCircle, RefreshCw, Sparkles, UserRound } from "lucide-react";

import { useAuth } from "@/components/auth/AuthContext";
import Notice from "@/components/shared/Notice";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ApiError } from "@/lib/api";
import { getMemberName, formatDateTime } from "@/lib/format";
import { getClassification, getSummary, suggestClassification, writeSummary } from "@/lib/ticketAi.api";
import { CATEGORY_LABELS, PRIORITY_LABELS } from "@/lib/ticketLabels";
import { updateTicket, type TicketChanges, type TicketDetail } from "@/lib/tickets.api";
import { isNotConnected } from "@/lib/knowledge.api";

/** A server that predates these tools answers 404; the panel then stays out of the way. */
const missing = (error: unknown) => isNotConnected(error) || (error instanceof ApiError && error.status === 404);

/** AI help for the support team on one ticket. It suggests; staff decide. */
export default function TicketAIPanel({ workspaceId, ticket }: { workspaceId: string; ticket: TicketDetail }) {
  const { session } = useAuth();
  const queryClient = useQueryClient();
  const token = session?.access_token ?? "";
  const summaryKey = ["tickets", workspaceId, "ai-summary", ticket.number];
  const classificationKey = ["tickets", workspaceId, "ai-classification", ticket.number];

  const summaryQuery = useQuery({
    queryKey: summaryKey,
    queryFn: () => getSummary(token, workspaceId, ticket.number),
    enabled: Boolean(token),
    retry: (count, error) => !missing(error) && count < 2,
  });
  const classificationQuery = useQuery({
    queryKey: classificationKey,
    queryFn: () => getClassification(token, workspaceId, ticket.number),
    enabled: Boolean(token) && !missing(summaryQuery.error),
    retry: (count, error) => !missing(error) && count < 2,
  });

  const summarize = useMutation({
    mutationFn: () => writeSummary(token, workspaceId, ticket.number),
    onSuccess: (result) => queryClient.setQueryData(summaryKey, result),
  });
  const classify = useMutation({
    mutationFn: () => suggestClassification(token, workspaceId, ticket.number),
    onSuccess: (result) => queryClient.setQueryData(classificationKey, result),
  });
  const apply = useMutation({
    mutationFn: (changes: TicketChanges) => updateTicket(token, workspaceId, ticket.number, changes),
    onSuccess: async (updated) => {
      queryClient.setQueryData(["tickets", workspaceId, "detail", ticket.number], updated);
      await queryClient.invalidateQueries({ queryKey: ["tickets", workspaceId] });
    },
  });

  if (missing(summaryQuery.error)) return null;

  const summary = summaryQuery.data;
  const suggestion = classificationQuery.data;
  const newPriority = suggestion?.priority && suggestion.priority !== ticket.priority ? suggestion.priority : null;
  const newCategory = suggestion?.category && suggestion.category !== ticket.category ? suggestion.category : null;
  const assignee = suggestion?.assignee && !ticket.assignee ? suggestion.assignee : null;

  return (
    <Card>
      <h2 className="flex items-center gap-2 border-b px-5 py-4 font-semibold">
        <Sparkles aria-hidden="true" className="size-4 text-primary" />
        AI help
      </h2>
      <div className="space-y-5 p-5 text-sm">
        <section aria-labelledby="ai-summary-heading" className="space-y-2">
          <div className="flex items-center justify-between gap-2">
            <h3 id="ai-summary-heading" className="font-medium">Summary</h3>
            <Button size="sm" variant="outline" onClick={() => summarize.mutate()} disabled={summarize.isPending}>
              {summarize.isPending ? <LoaderCircle aria-hidden="true" className="animate-spin" /> : <RefreshCw aria-hidden="true" />}
              {summary?.summary ? "Refresh" : "Summarize"}
            </Button>
          </div>
          {summary?.summary ? (
            <>
              <p className="leading-6 break-words whitespace-pre-wrap">{summary.summary}</p>
              <p className="text-xs text-muted-foreground">
                {summary.generated_at && `Written ${formatDateTime(summary.generated_at)}. `}
                {summary.stale && <span className="font-medium text-warning">New messages since. Refresh to include them.</span>}
              </p>
            </>
          ) : (
            !summaryQuery.isPending && <p className="text-muted-foreground">A short summary of the whole conversation, notes included. Only your team sees it.</p>
          )}
          {summarize.isError && <Notice tone="error">{summarize.error.message}</Notice>}
        </section>

        <section aria-labelledby="ai-suggest-heading" className="space-y-2 border-t pt-4">
          <div className="flex items-center justify-between gap-2">
            <h3 id="ai-suggest-heading" className="font-medium">Priority and category</h3>
            <Button size="sm" variant="outline" onClick={() => classify.mutate()} disabled={classify.isPending}>
              {classify.isPending ? <LoaderCircle aria-hidden="true" className="animate-spin" /> : <Sparkles aria-hidden="true" />}
              {suggestion?.suggested_at ? "Suggest again" : "Suggest"}
            </Button>
          </div>
          {suggestion?.suggested_at ? (
            <ul className="space-y-2">
              <SuggestionRow
                label="Priority"
                suggested={PRIORITY_LABELS[suggestion.priority!]}
                same={!newPriority}
                pending={apply.isPending}
                onApply={() => newPriority && apply.mutate({ priority: newPriority })}
              />
              <SuggestionRow
                label="Category"
                suggested={CATEGORY_LABELS[suggestion.category!]}
                same={!newCategory}
                pending={apply.isPending}
                onApply={() => newCategory && apply.mutate({ category: newCategory })}
              />
              {assignee && (
                <li className="flex items-center justify-between gap-2">
                  <span className="min-w-0">
                    <span className="text-muted-foreground">Least busy: </span>
                    <span className="font-medium break-words">{getMemberName({ full_name: assignee.name, email: assignee.email })}</span>
                    <span className="text-muted-foreground"> ({assignee.open_tickets} open)</span>
                  </span>
                  {assignee.can_assign && (
                    <Button size="sm" variant="ghost" disabled={apply.isPending} onClick={() => apply.mutate({ assignee_id: assignee.id })}>
                      <UserRound aria-hidden="true" />
                      Assign
                    </Button>
                  )}
                </li>
              )}
            </ul>
          ) : (
            !classificationQuery.isPending && (
              <p className="text-muted-foreground">Suggests how urgent this is and what it is about. Nothing changes until you apply it.</p>
            )
          )}
          {(classify.isError || apply.isError) && <Notice tone="error">{(classify.error ?? apply.error)?.message}</Notice>}
        </section>
      </div>
    </Card>
  );
}

function SuggestionRow({ label, suggested, same, pending, onApply }: {
  label: string;
  suggested: string;
  same: boolean;
  pending: boolean;
  onApply: () => void;
}) {
  return (
    <li className="flex items-center justify-between gap-2">
      <span className="min-w-0">
        <span className="text-muted-foreground">{label}: </span>
        <span className="font-medium">{suggested}</span>
      </span>
      {same ? (
        <span className="inline-flex shrink-0 items-center gap-1 text-xs text-muted-foreground">
          <Check aria-hidden="true" className="size-3.5" />
          Already set
        </span>
      ) : (
        <Button size="sm" variant="ghost" disabled={pending} onClick={onApply}>Apply</Button>
      )}
    </li>
  );
}
