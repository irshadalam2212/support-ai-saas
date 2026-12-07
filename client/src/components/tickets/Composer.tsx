import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Lock, Send } from "lucide-react";

import { useAuth } from "@/components/auth/AuthContext";
import Notice from "@/components/shared/Notice";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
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
  const note = mode === "INTERNAL";
  const blocked = closed && !note;

  const sendMutation = useMutation({
    mutationFn: () => postMessage(session!.access_token, workspaceId, number, body.trim(), isStaff ? mode : undefined),
    onSuccess: async () => {
      setBody("");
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
          {sendMutation.isError && <Notice tone="error">{sendMutation.error.message}</Notice>}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p aria-live="polite" className="text-xs text-muted-foreground">
              {sent || "Press Ctrl+Enter to send."}
            </p>
            <Button type="submit" variant={note ? "outline" : "default"} disabled={!body.trim() || sendMutation.isPending}>
              {sendMutation.isPending ? <LoaderCircle aria-hidden="true" className="animate-spin" /> : note ? <Lock aria-hidden="true" /> : <Send aria-hidden="true" />}
              {note ? "Add note" : "Send reply"}
            </Button>
          </div>
        </>
      )}
    </form>
  );
}
