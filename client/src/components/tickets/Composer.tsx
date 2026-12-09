import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FileText, LoaderCircle, Lock, Send, Sparkles, TriangleAlert, X } from "lucide-react";

import { useAuth } from "@/components/auth/AuthContext";
import Notice from "@/components/shared/Notice";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { describeLocation } from "@/lib/assistant.api";
import { suggestReply, type ReplySuggestion } from "@/lib/ticketAi.api";
import { postMessage, type MessageVisibility } from "@/lib/tickets.api";
import { cn } from "@/lib/utils";

const MAX_LENGTH = 10_000;

type ComposerProps = {
  workspaceId: string;
  number: number;
  /** Staff choose between a reply and an internal note. */
  isStaff: boolean;
  closed: boolean;
};

export default function Composer({ workspaceId, number, isStaff, closed }: ComposerProps) {
  const { session } = useAuth();
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<MessageVisibility>("PUBLIC");
  const [body, setBody] = useState("");
  const [sent, setSent] = useState("");
  // A draft from the AI. It is only shown here; the agent decides whether to use and send it.
  const [draft, setDraft] = useState<ReplySuggestion | null>(null);
  const note = mode === "INTERNAL";
  const blocked = closed && !note;

  const suggestMutation = useMutation({
    mutationFn: () => suggestReply(session!.access_token, workspaceId, number),
    onSuccess: setDraft,
  });

  const sendMutation = useMutation({
    mutationFn: () => postMessage(session!.access_token, workspaceId, number, body.trim(), isStaff ? mode : undefined),
    onSuccess: async () => {
      setBody("");
      setDraft(null);
      setSent(note ? "Note added." : "Reply sent.");
      // A customer's reply can reopen the ticket, so refresh its details and list too.
      await queryClient.invalidateQueries({ queryKey: ["tickets", workspaceId] });
    },
  });

  function send() {
    if (!body.trim() || blocked || sendMutation.isPending) return;
    setSent("");
    sendMutation.mutate();
  }

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        send();
      }}
      className={cn("space-y-3 border-t p-5", note && "bg-warning/5")}
    >
      {isStaff && (
        <div role="group" aria-label="Message type" className="inline-flex rounded-lg border bg-background p-0.5">
          {(["PUBLIC", "INTERNAL"] as const).map((option) => (
            <Button
              key={option}
              type="button"
              size="sm"
              variant={mode === option ? "secondary" : "ghost"}
              aria-pressed={mode === option}
              onClick={() => {
                setMode(option);
                setSent("");
                setDraft(null);
                suggestMutation.reset();
                sendMutation.reset();
              }}
            >
              {option === "INTERNAL" && <Lock aria-hidden="true" />}
              {option === "PUBLIC" ? "Reply to customer" : "Internal note"}
            </Button>
          ))}
        </div>
      )}

      {blocked ? (
        <Notice tone="info">
          {isStaff ? "This ticket is closed. Reopen it to reply, or add an internal note." : "This request is closed. Open a new request if you still need help."}
        </Notice>
      ) : (
        <>
          <Label htmlFor="message-body" className={cn(!isStaff && "sr-only")}>
            {note ? "Internal note (only your team can see this)" : isStaff ? "Reply (the customer will see this)" : "Your reply"}
          </Label>
          <Textarea
            id="message-body"
            value={body}
            maxLength={MAX_LENGTH}
            onChange={(event) => setBody(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
                event.preventDefault();
                send();
              }
            }}
            placeholder={note ? "Add a note for your team…" : "Write a reply…"}
            className={cn("min-h-28 resize-y", note && "border-warning/40 bg-background")}
          />
          {draft && (
            <section aria-label="Suggested reply" className="space-y-3 rounded-lg border border-primary/30 bg-primary/5 p-4">
              <div className="flex items-start justify-between gap-3">
                <h3 className="flex items-center gap-2 text-sm font-medium">
                  <Sparkles aria-hidden="true" className="size-4 text-primary" />
                  Suggested reply
                </h3>
                <button
                  type="button"
                  onClick={() => setDraft(null)}
                  aria-label="Dismiss suggested reply"
                  className="rounded-sm text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                >
                  <X aria-hidden="true" className="size-4" />
                </button>
              </div>
              <p className="text-sm leading-6 break-words whitespace-pre-wrap">{draft.draft}</p>
              {draft.grounded ? (
                <ul className="space-y-1" aria-label="Documents used">
                  {draft.sources.filter((source) => source.used).map((source) => {
                    const where = describeLocation(source.location);
                    return (
                      <li key={source.rank} className="flex items-start gap-1.5 text-xs text-muted-foreground">
                        <FileText aria-hidden="true" className="mt-px size-3.5 shrink-0" />
                        <span className="break-words">
                          <span className="font-medium text-foreground">{source.document_title}</span>
                          {where && ` · ${where}`}
                        </span>
                      </li>
                    );
                  })}
                </ul>
              ) : (
                <p className="flex items-start gap-1.5 text-xs text-warning">
                  <TriangleAlert aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
                  No document backs this draft. Check any facts in it before you send it.
                </p>
              )}
              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  size="sm"
                  onClick={() => {
                    setBody(draft.draft.slice(0, MAX_LENGTH));
                    setDraft(null);
                    setSent("Draft added. Edit it before sending.");
                  }}
                >
                  {body.trim() ? "Replace my text with this" : "Use this draft"}
                </Button>
              </div>
            </section>
          )}
          {(sendMutation.isError || suggestMutation.isError) && (
            <Notice tone="error">{(sendMutation.error ?? suggestMutation.error)?.message}</Notice>
          )}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p aria-live="polite" className="text-xs text-muted-foreground">
              {sent || "Press Ctrl+Enter to send."}
            </p>
            <div className="flex flex-wrap items-center gap-2">
            {isStaff && !note && (
              <Button type="button" variant="outline" onClick={() => suggestMutation.mutate()} disabled={suggestMutation.isPending}>
                {suggestMutation.isPending ? <LoaderCircle aria-hidden="true" className="animate-spin" /> : <Sparkles aria-hidden="true" />}
                Suggest a reply
              </Button>
            )}
            <Button type="submit" variant={note ? "outline" : "default"} disabled={!body.trim() || sendMutation.isPending}>
              {sendMutation.isPending ? <LoaderCircle aria-hidden="true" className="animate-spin" /> : note ? <Lock aria-hidden="true" /> : <Send aria-hidden="true" />}
              {note ? "Add note" : "Send reply"}
            </Button>
            </div>
          </div>
        </>
      )}
    </form>
  );
}
