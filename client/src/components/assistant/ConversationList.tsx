import { MessagesSquare } from "lucide-react";

import ErrorState from "@/components/shared/ErrorState";
import LoadingState from "@/components/shared/LoadingState";
import type { ConversationSummary } from "@/lib/assistant.api";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

type ConversationListProps = {
  conversations: ConversationSummary[] | undefined;
  loading: boolean;
  error: Error | null;
  onRetry: () => void;
  activeId: string | null;
  onSelect: (id: string) => void;
};

export default function ConversationList({ conversations, loading, error, onRetry, activeId, onSelect }: ConversationListProps) {
  if (loading) return <LoadingState label="Loading conversations" rows={4} className="p-3" />;
  if (error) return <ErrorState title="Couldn't load conversations" message={error.message} onRetry={onRetry} />;
  if (!conversations?.length) {
    return (
      <div className="flex flex-col items-center gap-2 px-4 py-8 text-center text-sm text-muted-foreground">
        <MessagesSquare aria-hidden="true" className="size-5" />
        Your conversations appear here. Only you can see them.
      </div>
    );
  }
  return (
    <nav aria-label="Your conversations">
      <ul className="space-y-0.5 p-2">
        {conversations.map((conversation) => {
          const active = conversation.id === activeId;
          return (
            <li key={conversation.id}>
              <button
                type="button"
                aria-current={active ? "page" : undefined}
                onClick={() => onSelect(conversation.id)}
                className={cn(
                  "w-full rounded-lg px-3 py-2 text-left transition-colors focus-visible:ring-3 focus-visible:ring-ring/40 focus-visible:outline-none",
                  active ? "bg-primary/10 text-primary" : "hover:bg-muted",
                )}
              >
                <span className="block truncate text-sm font-medium">{conversation.title}</span>
                <span className={cn("block text-xs", active ? "text-primary/80" : "text-muted-foreground")}>
                  {formatDateTime(conversation.updated_at)}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
