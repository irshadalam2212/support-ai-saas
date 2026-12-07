import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, FileQuestion, MessageSquare } from "lucide-react";
import { Link, useLocation } from "react-router";

import { useAuth } from "@/components/auth/AuthContext";
import EmptyState from "@/components/shared/EmptyState";
import ErrorState from "@/components/shared/ErrorState";
import LoadingState from "@/components/shared/LoadingState";
import Notice from "@/components/shared/Notice";
import UserAvatar from "@/components/shared/UserAvatar";
import { PriorityBadge, StatusBadge } from "@/components/tickets/TicketBadges";
import { buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ApiError } from "@/lib/api";
import type { WorkspaceSummary } from "@/lib/fastapi.api";
import { formatDateTime, getMemberName } from "@/lib/format";
import { getTicket, type TicketPerson } from "@/lib/tickets.api";

const backLink = (
  <Link to="/tickets" className="inline-flex items-center gap-1.5 rounded-sm text-sm text-muted-foreground hover:text-foreground">
    <ArrowLeft aria-hidden="true" className="size-4" />
    All tickets
  </Link>
);

function personName(person: TicketPerson | null, empty: string) {
  return person ? getMemberName({ full_name: person.name, email: person.email }) : empty;
}

function Detail({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 py-2.5">
      <dt className="shrink-0 text-muted-foreground">{label}</dt>
      <dd className="min-w-0 text-right break-words">{children}</dd>
    </div>
  );
}

export default function TicketDetailView({ workspace, number }: { workspace: WorkspaceSummary; number: number }) {
  const { session } = useAuth();
  const created = (useLocation().state as { created?: boolean } | null)?.created === true;
  const ticketQuery = useQuery({
    queryKey: ["tickets", workspace.id, "detail", number],
    queryFn: () => getTicket(session!.access_token, workspace.id, number),
    enabled: Boolean(session?.access_token),
  });

  if (ticketQuery.isPending) return <LoadingState label="Loading ticket" rows={5} />;
  if (ticketQuery.isError) {
    if (ticketQuery.error instanceof ApiError && ticketQuery.error.status === 404) {
      return <TicketNotFound />;
    }
    return (
      <div className="space-y-6">
        {backLink}
        <Card>
          <ErrorState
            title="Couldn't load this ticket"
            message={ticketQuery.error.message}
            onRetry={() => void ticketQuery.refetch()}
            retrying={ticketQuery.isFetching}
          />
        </Card>
      </div>
    );
  }

  const ticket = ticketQuery.data;
  const { customer } = ticket;

  return (
    <div className="space-y-6">
      {backLink}
      {created && <Notice tone="success">Ticket #{ticket.number} was created.</Notice>}

      <header className="space-y-3">
        <p className="text-sm text-muted-foreground tabular-nums">Ticket #{ticket.number}</p>
        <h1 className="text-2xl font-semibold tracking-tight break-words">{ticket.subject}</h1>
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge status={ticket.status} />
          <PriorityBadge priority={ticket.priority} />
        </div>
      </header>

      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <Card>
          <h2 className="border-b px-5 py-4 font-semibold">Conversation</h2>
          <EmptyState
            icon={MessageSquare}
            title="Replies are not available yet"
            description="Customer replies and internal notes will appear here in the next update."
          />
        </Card>

        <div className="space-y-6">
          <Card>
            <h2 className="border-b px-5 py-4 font-semibold">Customer</h2>
            <div className="space-y-3 p-5">
              <div className="flex items-center gap-3">
                <UserAvatar name={customer.name} />
                <div className="min-w-0">
                  <p className="truncate font-medium">{customer.name}</p>
                  {customer.company && <p className="truncate text-xs text-muted-foreground">{customer.company}</p>}
                </div>
              </div>
              <dl className="divide-y text-sm">
                <Detail label="Email">
                  <a href={`mailto:${customer.email}`} className="rounded-sm hover:text-primary hover:underline">
                    {customer.email}
                  </a>
                </Detail>
                <Detail label="Phone">{customer.phone ?? "—"}</Detail>
              </dl>
              <Link
                to={`/tickets?q=${encodeURIComponent(customer.email)}`}
                className="inline-block rounded-sm text-sm font-medium text-primary hover:underline"
              >
                All tickets from this customer
              </Link>
            </div>
          </Card>

          <Card>
            <h2 className="border-b px-5 py-4 font-semibold">Details</h2>
            <dl className="divide-y px-5 py-1 text-sm">
              <Detail label="Assignee">
                <span className={ticket.assignee ? "" : "text-muted-foreground"}>
                  {personName(ticket.assignee, "Unassigned")}
                </span>
              </Detail>
              <Detail label="Opened by">{personName(ticket.created_by, "Former member")}</Detail>
              <Detail label="Opened">{formatDateTime(ticket.created_at)}</Detail>
              <Detail label="Last updated">{formatDateTime(ticket.updated_at)}</Detail>
            </dl>
          </Card>
        </div>
      </div>
    </div>
  );
}

export function TicketNotFound() {
  return (
    <Card className="mx-auto max-w-xl">
      <EmptyState
        headingLevel="h1"
        icon={FileQuestion}
        title="Ticket not found"
        description="It may have been mistyped, or it belongs to another workspace."
        action={<Link to="/tickets" className={buttonVariants({ variant: "outline" })}>All tickets</Link>}
      />
    </Card>
  );
}
