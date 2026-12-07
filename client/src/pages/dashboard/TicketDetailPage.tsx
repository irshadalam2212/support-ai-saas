import { useParams } from "react-router";

import StaffOnly from "@/components/tickets/StaffOnly";
import TicketDetailView, { TicketNotFound } from "@/components/tickets/TicketDetailView";

export default function TicketDetailPage() {
  const { ticketNumber } = useParams();
  const number = Number(ticketNumber);
  const valid = /^\d{1,9}$/.test(ticketNumber ?? "") && number > 0;

  return (
    <StaffOnly title="Ticket">
      {(workspace) =>
        valid ? <TicketDetailView key={`${workspace.id}-${number}`} workspace={workspace} number={number} /> : <TicketNotFound />}
    </StaffOnly>
  );
}
