import StaffOnly from "@/components/tickets/StaffOnly";
import TicketInbox from "@/components/tickets/TicketInbox";

export default function TicketsPage() {
  return (
    <StaffOnly title="Tickets">
      {/* Keyed so an open panel never carries over to another workspace. */}
      {(workspace) => <TicketInbox key={workspace.id} workspace={workspace} />}
    </StaffOnly>
  );
}
