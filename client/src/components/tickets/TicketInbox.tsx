import { useEffect, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Inbox, Plus, SearchX } from "lucide-react";

import { useAuth } from "@/components/auth/AuthContext";
import EmptyState from "@/components/shared/EmptyState";
import ErrorState from "@/components/shared/ErrorState";
import LoadingState from "@/components/shared/LoadingState";
import PageHeader from "@/components/shared/PageHeader";
import Pagination from "@/components/shared/Pagination";
import NewTicketSheet from "@/components/tickets/NewTicketSheet";
import TicketFilters from "@/components/tickets/TicketFilters";
import TicketList from "@/components/tickets/TicketList";
import { useTicketListParams } from "@/components/tickets/useTicketListParams";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import type { WorkspaceSummary } from "@/lib/fastapi.api";
import { listTickets } from "@/lib/tickets.api";

const PAGE_SIZE = 25;

export default function TicketInbox({ workspace }: { workspace: WorkspaceSummary }) {
  const { session } = useAuth();
  const params = useTicketListParams();
  const { query, filtered, update } = params;
  const [creating, setCreating] = useState(false);

  const ticketsQuery = useQuery({
    queryKey: ["tickets", workspace.id, query],
    queryFn: () => listTickets(session!.access_token, workspace.id, { ...query, pageSize: PAGE_SIZE }),
    enabled: Boolean(session?.access_token),
    placeholderData: keepPreviousData,
  });
  const data = ticketsQuery.data;

  // An old link can point past the last page.
  const pastLastPage = data !== undefined && !ticketsQuery.isPlaceholderData && data.items.length === 0 && data.total > 0;
  const lastPage = data ? Math.ceil(data.total / PAGE_SIZE) : 1;
  useEffect(() => {
    if (pastLastPage) update({ page: lastPage });
  }, [pastLastPage, lastPage, update]);

  const newButton = (
    <Button onClick={() => setCreating(true)}>
      <Plus aria-hidden="true" />
      New ticket
    </Button>
  );

  function results() {
    if (ticketsQuery.isPending) return <LoadingState label="Loading tickets" rows={5} className="p-5" />;
    if (ticketsQuery.isError) {
      return (
        <ErrorState
          title="Couldn't load tickets"
          message={ticketsQuery.error.message}
          onRetry={() => void ticketsQuery.refetch()}
          retrying={ticketsQuery.isFetching}
        />
      );
    }
    if (ticketsQuery.data.total === 0) {
      return filtered ? (
        <EmptyState
          icon={SearchX}
          title="No matching tickets"
          description="Try a different search or fewer filters."
          action={
            <Button variant="outline" onClick={() => update({ q: "", status: "all", priority: "all", assignee: "all" })}>
              Clear filters
            </Button>
          }
        />
      ) : (
        <EmptyState
          icon={Inbox}
          title="No tickets yet"
          description="Open a ticket when a customer needs help. Replies and assignment arrive in the next updates."
          action={newButton}
        />
      );
    }
    return (
      <div aria-busy={ticketsQuery.isPlaceholderData} className={ticketsQuery.isPlaceholderData ? "opacity-60" : ""}>
        <TicketList tickets={ticketsQuery.data.items} />
        <Pagination
          page={ticketsQuery.data.page}
          pageSize={PAGE_SIZE}
          total={ticketsQuery.data.total}
          onPageChange={(next) => update({ page: next })}
        />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader title="Tickets" description={`Support requests for ${workspace.name}.`} actions={newButton} />
      <TicketFilters params={params} />
      <Card>{results()}</Card>
      <NewTicketSheet open={creating} onOpenChange={setCreating} workspaceId={workspace.id} />
    </div>
  );
}
