import type { TicketCategory, TicketPriority, TicketStatus } from "@/lib/tickets.api";

export const STATUS_LABELS: Record<TicketStatus, string> = {
  OPEN: "Open",
  IN_PROGRESS: "In progress",
  WAITING_FOR_CUSTOMER: "Waiting on customer",
  RESOLVED: "Resolved",
  CLOSED: "Closed",
};

export const PRIORITY_LABELS: Record<TicketPriority, string> = {
  LOW: "Low",
  MEDIUM: "Medium",
  HIGH: "High",
  URGENT: "Urgent",
};

export const CATEGORY_LABELS: Record<TicketCategory, string> = {
  BILLING: "Billing",
  TECHNICAL: "Technical",
  ACCOUNT: "Account",
  ORDER: "Order",
  FEEDBACK: "Feedback",
  OTHER: "Other",
};
