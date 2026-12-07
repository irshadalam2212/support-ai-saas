import { Link } from "react-router";

import { PriorityBadge, StatusBadge } from "@/components/tickets/TicketBadges";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDate, getMemberName } from "@/lib/format";
import type { Ticket } from "@/lib/tickets.api";

function assigneeName(ticket: Ticket) {
  return ticket.assignee ? getMemberName({ full_name: ticket.assignee.name, email: ticket.assignee.email }) : "Unassigned";
}

function SubjectLink({ ticket }: { ticket: Ticket }) {
  return (
    <Link
      to={`/tickets/${ticket.number}`}
      className="block max-w-full truncate rounded-sm font-medium hover:underline pointer-coarse:-my-2 pointer-coarse:py-3"
      title={ticket.subject}
    >
      {ticket.subject}
    </Link>
  );
}

/** A table on wider screens and a stacked list on smaller ones. */
export default function TicketList({ tickets }: { tickets: Ticket[] }) {
  return (
    <>
      <div className="hidden lg:block">
        <Table className="table-fixed">
          <TableHeader className="bg-muted/40">
            <TableRow>
              <TableHead className="w-20 px-5 text-muted-foreground">Ticket</TableHead>
              <TableHead className="px-3 text-muted-foreground">Subject</TableHead>
              <TableHead className="w-44 px-3 text-muted-foreground">Status</TableHead>
              <TableHead className="w-28 px-3 text-muted-foreground">Priority</TableHead>
              <TableHead className="w-40 px-3 text-muted-foreground">Assignee</TableHead>
              <TableHead className="w-32 px-5 text-muted-foreground">Updated</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {tickets.map((ticket) => (
              <TableRow key={ticket.id}>
                <TableCell className="px-5 py-3 text-muted-foreground tabular-nums">#{ticket.number}</TableCell>
                <TableCell className="px-3 py-3">
                  <SubjectLink ticket={ticket} />
                  <p className="truncate text-xs text-muted-foreground" title={ticket.customer.email}>
                    {ticket.customer.name}
                  </p>
                </TableCell>
                <TableCell className="px-3 py-3"><StatusBadge status={ticket.status} /></TableCell>
                <TableCell className="px-3 py-3"><PriorityBadge priority={ticket.priority} /></TableCell>
                <TableCell className={`truncate px-3 py-3 ${ticket.assignee ? "" : "text-muted-foreground"}`}>
                  {assigneeName(ticket)}
                </TableCell>
                <TableCell className="px-5 py-3 text-muted-foreground">{formatDate(ticket.updated_at)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <ul className="divide-y lg:hidden">
        {tickets.map((ticket) => (
          <li key={ticket.id} className="space-y-2 px-5 py-3.5">
            <div className="flex min-w-0 items-baseline gap-2">
              <span className="shrink-0 text-muted-foreground tabular-nums">#{ticket.number}</span>
              <div className="min-w-0 flex-1"><SubjectLink ticket={ticket} /></div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge status={ticket.status} />
              <PriorityBadge priority={ticket.priority} />
            </div>
            <p className="truncate text-xs text-muted-foreground">
              {ticket.customer.name} · {assigneeName(ticket)} · Updated {formatDate(ticket.updated_at)}
            </p>
          </li>
        ))}
      </ul>
    </>
  );
}
