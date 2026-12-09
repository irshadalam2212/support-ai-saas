import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, FileQuestion } from "lucide-react";
import { Link, useLocation } from "react-router";

import { useAuth } from "@/components/auth/AuthContext";
import EmptyState from "@/components/shared/EmptyState";
import ErrorState from "@/components/shared/ErrorState";
import LoadingState from "@/components/shared/LoadingState";
import Notice from "@/components/shared/Notice";
import UserAvatar from "@/components/shared/UserAvatar";
import Composer from "@/components/tickets/Composer";
import Conversation from "@/components/tickets/Conversation";
import { PriorityBadge, StatusBadge } from "@/components/tickets/TicketBadges";
import TicketAIPanel from "@/components/tickets/TicketAIPanel";
import TicketControls from "@/components/tickets/TicketControls";
import { buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ApiError } from "@/lib/api";
import type { WorkspaceSummary } from "@/lib/fastapi.api";
import { formatDateTime, getMemberName } from "@/lib/format";
import { isStaff } from "@/lib/roles";
import { getTicket, listEvents, listMessages, type TicketPerson } from "@/lib/tickets.api";

function BackLink({ customerView }: { customerView: boolean }) {
  return (
    <Link to="/tickets" className="inline-flex items-center gap-1.5 rounded-sm text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft aria-hidden="true" className="size-4" />
      {customerView ? "All requests" : "All tickets"}
    </Link>
  );
}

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

/** One ticket. Staff also see internal notes, history, the customer, and the controls. */
export default function TicketDetailView({ workspace, number }: { workspace: WorkspaceSummary; number: number }) {
  const { session } = useAuth();
  const staff = isStaff(workspace.role);
  const created = (useLocation().state as { created?: boolean } | null)?.created === true;
  const enabled = Boolean(session?.access_token);
  const token = session?.access_token ?? "";

  const ticketQuery = useQuery({
    queryKey: ["tickets", workspace.id, "detail", number],
    queryFn: () => getTicket(token, workspace.id, number),
    enabled,
  });
  const messagesQuery = useQuery({
    queryKey: ["tickets", workspace.id, "messages", number],
    queryFn: () => listMessages(token, workspace.id, number),
    enabled: enabled && ticketQuery.isSuccess,
  });
  const eventsQuery = useQuery({
    queryKey: ["tickets", workspace.id, "events", number],
    queryFn: () => listEvents(token, workspace.id, number),
    enabled: enabled && staff && ticketQuery.isSuccess,
  });

  if (ticketQuery.isPending) return <LoadingState label="Loading ticket" rows={5} />;
  if (ticketQuery.isError) {
    if (ticketQuery.error instanceof ApiError && ticketQuery.error.status === 404) {
      return <TicketNotFound customerView={!staff} />;
    }
    return (
      <div className="space-y-6">
        <BackLink customerView={!staff} />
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
  const conversationError = messagesQuery.error ?? eventsQuery.error;

  const conversation = (
    <Card>
      <h2 className="border-b px-5 py-4 font-semibold">Conversation</h2>
      {messagesQuery.isPending || (staff && eventsQuery.isPending) ? (
        <LoadingState label="Loading conversation" rows={3} className="p-5" />
      ) : conversationError ? (
        <ErrorState
          title="Couldn't load the conversation"
          message={conversationError.message}
          onRetry={() => {
            void messagesQuery.refetch();
            if (staff) void eventsQuery.refetch();
          }}
          retrying={messagesQuery.isFetching || eventsQuery.isFetching}
        />
      ) : (
        <Conversation
          messages={messagesQuery.data ?? []}
          events={staff ? eventsQuery.data : undefined}
          currentUserId={session?.user.id}
          customerName={customer.name}
        />
      )}
      <Composer
        key={`${workspace.id}-${number}`}
        workspaceId={workspace.id}
        number={number}
        isStaff={staff}
        closed={ticket.status === "CLOSED"}
      />
    </Card>
  );

  return (
    <div className="space-y-6">
      <BackLink customerView={!staff} />
      {created && <Notice tone="success">{staff ? `Ticket #${ticket.number} was created.` : "Your request was sent. We'll reply here."}</Notice>}

      <header className="space-y-3">
        <p className="text-sm text-muted-foreground tabular-nums">{staff ? "Ticket" : "Request"} #{ticket.number}</p>
        <h1 className="text-2xl font-semibold tracking-tight break-words">{ticket.subject}</h1>
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge status={ticket.status} />
          {staff && <PriorityBadge priority={ticket.priority} />}
        </div>
      </header>

      {!staff ? (
        <div className="space-y-6">
          {conversation}
          <p className="text-xs text-muted-foreground">
            Opened {formatDateTime(ticket.created_at)}
            {ticket.assignee ? ` · Handled by ${personName(ticket.assignee, "")}` : ""}
          </p>
        </div>
      ) : (
        <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
          {conversation}
          <div className="space-y-6">
            <Card>
              <h2 className="border-b px-5 py-4 font-semibold">Ticket</h2>
              <div className="p-5">
                <TicketControls workspace={workspace} ticket={ticket} />
              </div>
              <dl className="divide-y border-t px-5 py-1 text-sm">
                <Detail label="Opened by">{personName(ticket.created_by, "Former member")}</Detail>
                <Detail label="Opened">{formatDateTime(ticket.created_at)}</Detail>
                <Detail label="Last updated">{formatDateTime(ticket.updated_at)}</Detail>
              </dl>
            </Card>

            <TicketAIPanel workspaceId={workspace.id} ticket={ticket} />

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
          </div>
        </div>
      )}
    </div>
  );
}

export function TicketNotFound({ customerView = false }: { customerView?: boolean }) {
  return (
    <Card className="mx-auto max-w-xl">
      <EmptyState
        headingLevel="h1"
        icon={FileQuestion}
        title={customerView ? "Request not found" : "Ticket not found"}
        description="It may have been mistyped, or it belongs to someone else."
        action={<Link to="/tickets" className={buttonVariants({ variant: "outline" })}>{customerView ? "All requests" : "All tickets"}</Link>}
      />
    </Card>
  );
}
