import { ArrowDown, ArrowUp, ChevronsUp, Minus, type LucideIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { PRIORITY_LABELS, STATUS_LABELS } from "@/lib/ticketLabels";
import type { TicketPriority, TicketStatus } from "@/lib/tickets.api";

const STATUS_VARIANTS = {
  OPEN: "info",
  IN_PROGRESS: "accent",
  WAITING_FOR_CUSTOMER: "warning",
  RESOLVED: "success",
  CLOSED: "secondary",
} as const;

const PRIORITY_STYLES: Record<TicketPriority, { variant: "outline" | "secondary" | "warning" | "destructive"; icon: LucideIcon }> = {
  LOW: { variant: "outline", icon: ArrowDown },
  MEDIUM: { variant: "secondary", icon: Minus },
  HIGH: { variant: "warning", icon: ArrowUp },
  URGENT: { variant: "destructive", icon: ChevronsUp },
};

export function StatusBadge({ status }: { status: TicketStatus }) {
  return <Badge variant={STATUS_VARIANTS[status]}>{STATUS_LABELS[status]}</Badge>;
}

/** The arrow and the word carry the meaning as well as the colour. */
export function PriorityBadge({ priority }: { priority: TicketPriority }) {
  const { variant, icon: Icon } = PRIORITY_STYLES[priority];
  return (
    <Badge variant={variant}>
      <Icon aria-hidden="true" />
      {PRIORITY_LABELS[priority]}
    </Badge>
  );
}
