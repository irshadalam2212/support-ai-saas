import CustomerRequests from "@/components/tickets/CustomerRequests";
import TicketInbox from "@/components/tickets/TicketInbox";
import { useWorkspace } from "@/components/workspace/WorkspaceContext";
import { isStaff } from "@/lib/roles";

export default function TicketsPage() {
  const { activeWorkspace } = useWorkspace();
  if (!activeWorkspace) return null;

  // Keyed so an open panel never carries over to another workspace.
  return isStaff(activeWorkspace.role)
    ? <TicketInbox key={activeWorkspace.id} workspace={activeWorkspace} />
    : <CustomerRequests key={activeWorkspace.id} workspace={activeWorkspace} />;
}
