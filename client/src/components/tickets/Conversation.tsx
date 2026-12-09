import { ArrowRightLeft, CircleDot, Flag, Lock, PlusCircle, Tag, UserRound, type LucideIcon } from "lucide-react";

import UserAvatar from "@/components/shared/UserAvatar";
import { Badge } from "@/components/ui/badge";
import { formatDateTime, getMemberName } from "@/lib/format";
import { CATEGORY_LABELS, PRIORITY_LABELS, STATUS_LABELS } from "@/lib/ticketLabels";
import type { TicketCategory, TicketEvent, TicketMessage, TicketPerson, TicketPriority, TicketStatus } from "@/lib/tickets.api";
import { cn } from "@/lib/utils";

type ConversationProps = {
  messages: TicketMessage[];
  /** History is shown to staff only. */
  events?: TicketEvent[];
  currentUserId: string | undefined;
  customerName: string;
};

function name(person: TicketPerson | null, fallback: string) {
  return person ? getMemberName({ full_name: person.name, email: person.email }) : fallback;
}

function describe(event: TicketEvent): { icon: LucideIcon; text: string } {
  const actor = name(event.actor, "Someone");
  switch (event.event_type) {
    case "CREATED":
      return { icon: PlusCircle, text: `${actor} opened the ticket` };
    case "STATUS_CHANGED":
      return {
        icon: CircleDot,
        text: `${actor} changed the status from ${STATUS_LABELS[event.old_value as TicketStatus]} to ${STATUS_LABELS[event.new_value as TicketStatus]}`,
      };
    case "PRIORITY_CHANGED":
      return {
        icon: Flag,
        text: `${actor} changed the priority from ${PRIORITY_LABELS[event.old_value as TicketPriority]} to ${PRIORITY_LABELS[event.new_value as TicketPriority]}`,
      };
    case "CATEGORY_CHANGED": {
      const label = (value: string | null) => (value ? CATEGORY_LABELS[value as TicketCategory] ?? value : "none");
      return { icon: Tag, text: `${actor} changed the category from ${label(event.old_value)} to ${label(event.new_value)}` };
    }
    case "ASSIGNEE_CHANGED":
      if (!event.new_value) return { icon: UserRound, text: `${actor} unassigned ${name(event.old_assignee, "a former member")}` };
      if (event.actor && event.new_value === event.actor.id) return { icon: UserRound, text: `${actor} took the ticket` };
      return {
        icon: event.old_value ? ArrowRightLeft : UserRound,
        text: `${actor} assigned the ticket to ${name(event.new_assignee, "a former member")}`,
      };
  }
}

function Message({ message, isMine, customerName }: { message: TicketMessage; isMine: boolean; customerName: string }) {
  const internal = message.visibility === "INTERNAL";
  const fromCustomer = message.sender_type === "CUSTOMER";
  // Added by SupportAI itself, such as the assistant conversation a customer's request came from.
  const fromSystem = message.sender_type === "SYSTEM";
  const sender = isMine ? "You" : fromSystem ? "AI assistant" : name(message.sender, fromCustomer ? customerName : "Support team");

  return (
    <article
      aria-label={`${internal ? "Internal note" : "Message"} from ${sender}`}
      className={cn(
        "rounded-xl border p-4",
        internal && "border-dashed border-warning/40 bg-warning/5",
        !internal && fromCustomer && "bg-muted/40",
        !internal && !fromCustomer && "bg-card",
      )}
    >
      <header className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <UserAvatar name={sender === "You" ? name(message.sender, "You") : sender} className="data-[size=default]:size-7" />
        <span className="font-medium">{sender}</span>
        {internal ? (
          <Badge variant="warning">
            <Lock aria-hidden="true" />
            Internal note
          </Badge>
        ) : (
          <span className="text-xs text-muted-foreground">{fromCustomer ? "Customer" : "Support team"}</span>
        )}
        <time dateTime={message.created_at} className="ml-auto text-xs text-muted-foreground">
          {formatDateTime(message.created_at)}
        </time>
      </header>
      <p className="mt-2 text-sm leading-6 break-words whitespace-pre-wrap">{message.body}</p>
      {internal && <p className="mt-2 text-xs text-warning">Only your team can see this.</p>}
    </article>
  );
}

/** Messages and, for staff, history, in the order they happened. */
export default function Conversation({ messages, events = [], currentUserId, customerName }: ConversationProps) {
  const items = [
    ...messages.map((message) => ({ kind: "message" as const, at: message.created_at, message })),
    ...events.map((event) => ({ kind: "event" as const, at: event.created_at, event })),
  ].sort((a, b) => a.at.localeCompare(b.at));

  if (items.length === 0) {
    return <p className="px-5 py-8 text-center text-sm text-muted-foreground">No messages yet.</p>;
  }

  return (
    <ol className="space-y-3 p-5" aria-label="Conversation">
      {items.map((item) => {
        if (item.kind === "message") {
          return (
            <li key={item.message.id}>
              <Message
                message={item.message}
                isMine={item.message.sender?.id === currentUserId}
                customerName={customerName}
              />
            </li>
          );
        }
        const { icon: Icon, text } = describe(item.event);
        return (
          <li key={item.event.id} className="flex items-start gap-2 px-1 text-xs text-muted-foreground">
            <Icon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
            <span className="min-w-0 break-words">
              {text} · <time dateTime={item.event.created_at}>{formatDateTime(item.event.created_at)}</time>
            </span>
          </li>
        );
      })}
    </ol>
  );
}
