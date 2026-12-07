import { useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, Inbox, LoaderCircle, Plus } from "lucide-react";
import { Link, useNavigate } from "react-router";

import { useAuth } from "@/components/auth/AuthContext";
import TextField from "@/components/auth/TextField";
import EmptyState from "@/components/shared/EmptyState";
import ErrorState from "@/components/shared/ErrorState";
import LoadingState from "@/components/shared/LoadingState";
import Notice from "@/components/shared/Notice";
import PageHeader from "@/components/shared/PageHeader";
import Pagination from "@/components/shared/Pagination";
import { StatusBadge } from "@/components/tickets/TicketBadges";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import type { WorkspaceSummary } from "@/lib/fastapi.api";
import { formatDate } from "@/lib/format";
import { listTickets, openRequest } from "@/lib/tickets.api";

const PAGE_SIZE = 20;

function NewRequestForm({ workspaceId, onCancel }: { workspaceId: string; onCancel: () => void }) {
  const { session } = useAuth();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [subject, setSubject] = useState("");
  const [message, setMessage] = useState("");
  const [errors, setErrors] = useState<{ subject?: string; message?: string }>({});

  const openMutation = useMutation({
    mutationFn: () => openRequest(session!.access_token, workspaceId, subject.trim(), message.trim()),
    onSuccess: async (ticket) => {
      await queryClient.invalidateQueries({ queryKey: ["tickets", workspaceId] });
      navigate(`/tickets/${ticket.number}`, { state: { created: true } });
    },
  });

  return (
    <form
      noValidate
      className="flex min-h-0 flex-1 flex-col"
      onSubmit={(event) => {
        event.preventDefault();
        const next = {
          subject: subject.trim() ? undefined : "Add a short summary",
          message: message.trim() ? undefined : "Describe what you need help with",
        };
        setErrors(next);
        if (next.subject || next.message) {
          document.getElementById(next.subject ? "request-subject" : "request-message")?.focus();
          return;
        }
        openMutation.mutate();
      }}
    >
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 pb-4">
        {openMutation.isError && <Notice tone="error">{openMutation.error.message}</Notice>}
        <TextField
          id="request-subject"
          label="Summary"
          maxLength={200}
          autoComplete="off"
          placeholder="For example: I can't sign in"
          value={subject}
          onChange={(event) => setSubject(event.target.value)}
          error={errors.subject}
        />
        <div className="space-y-2">
          <Label htmlFor="request-message">Details</Label>
          <Textarea
            id="request-message"
            maxLength={10_000}
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            placeholder="What happened, and what did you expect?"
            className="min-h-40 resize-y"
            aria-invalid={Boolean(errors.message)}
            aria-describedby={errors.message ? "request-message-error" : undefined}
          />
          {errors.message && <p id="request-message-error" className="text-xs text-destructive">{errors.message}</p>}
        </div>
      </div>
      <div className="flex flex-col-reverse gap-2 border-t p-4 sm:flex-row sm:justify-end">
        <Button type="button" variant="outline" onClick={onCancel}>Cancel</Button>
        <Button type="submit" disabled={openMutation.isPending}>
          {openMutation.isPending && <LoaderCircle aria-hidden="true" className="animate-spin" />}
          Send request
        </Button>
      </div>
    </form>
  );
}

/** A customer's own support requests. */
export default function CustomerRequests({ workspace }: { workspace: WorkspaceSummary }) {
  const { session } = useAuth();
  const [page, setPage] = useState(1);
  const [creating, setCreating] = useState(false);

  const requestsQuery = useQuery({
    queryKey: ["tickets", workspace.id, "mine", page],
    queryFn: () =>
      listTickets(session!.access_token, workspace.id, {
        q: "", statuses: [], priority: null, assignee: null, sort: "-updated_at", page, pageSize: PAGE_SIZE,
      }),
    enabled: Boolean(session?.access_token),
    placeholderData: keepPreviousData,
  });

  const newButton = (
    <Button onClick={() => setCreating(true)}>
      <Plus aria-hidden="true" />
      New request
    </Button>
  );

  function results() {
    if (requestsQuery.isPending) return <LoadingState label="Loading your requests" rows={4} className="p-5" />;
    if (requestsQuery.isError) {
      return (
        <ErrorState
          title="Couldn't load your requests"
          message={requestsQuery.error.message}
          onRetry={() => void requestsQuery.refetch()}
          retrying={requestsQuery.isFetching}
        />
      );
    }
    if (requestsQuery.data.total === 0) {
      return (
        <EmptyState
          icon={Inbox}
          title="No requests yet"
          description={`Ask ${workspace.name} for help, and follow the replies here.`}
          action={newButton}
        />
      );
    }
    return (
      <>
        <ul className="divide-y">
          {requestsQuery.data.items.map((ticket) => (
            <li key={ticket.id}>
              <Link
                to={`/tickets/${ticket.number}`}
                className="flex items-center gap-3 px-5 py-4 transition-colors hover:bg-muted/50 focus-visible:-outline-offset-2"
              >
                <span className="min-w-0 flex-1 space-y-1.5">
                  <span className="block truncate font-medium">{ticket.subject}</span>
                  <span className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    <StatusBadge status={ticket.status} />
                    <span className="tabular-nums">#{ticket.number}</span>
                    <span>Updated {formatDate(ticket.updated_at)}</span>
                  </span>
                </span>
                <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
              </Link>
            </li>
          ))}
        </ul>
        <Pagination page={requestsQuery.data.page} pageSize={PAGE_SIZE} total={requestsQuery.data.total} onPageChange={setPage} />
      </>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader title="My requests" description={`Your support requests to ${workspace.name}.`} actions={newButton} />
      <Card>{results()}</Card>
      <Sheet open={creating} onOpenChange={setCreating}>
        <SheetContent className="data-[side=right]:w-full data-[side=right]:sm:max-w-md">
          <SheetHeader>
            <SheetTitle>New request</SheetTitle>
            <SheetDescription>Tell the support team what you need. You'll see their replies here.</SheetDescription>
          </SheetHeader>
          {creating && <NewRequestForm workspaceId={workspace.id} onCancel={() => setCreating(false)} />}
        </SheetContent>
      </Sheet>
    </div>
  );
}
