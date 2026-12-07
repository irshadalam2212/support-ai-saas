import { useParams } from "react-router";

import TicketDetailView, { TicketNotFound } from "@/components/tickets/TicketDetailView";
import { useWorkspace } from "@/components/workspace/WorkspaceContext";
import { isStaff } from "@/lib/roles";

export default function TicketDetailPage() {
  const { activeWorkspace } = useWorkspace();
  const { ticketNumber } = useParams();
  if (!activeWorkspace) return null;

  const number = Number(ticketNumber);
  if (!/^\d{1,9}$/.test(ticketNumber ?? "") || number < 1) {
    return <TicketNotFound customerView={!isStaff(activeWorkspace.role)} />;
  }
  return <TicketDetailView key={`${activeWorkspace.id}-${number}`} workspace={activeWorkspace} number={number} />;
}
