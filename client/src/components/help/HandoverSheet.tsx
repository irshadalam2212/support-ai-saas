import { useState } from "react";
import { Link } from "react-router";
import { useMutation } from "@tanstack/react-query";
import { Headset, LoaderCircle } from "lucide-react";

import { useAuth } from "@/components/auth/AuthContext";
import Notice from "@/components/shared/Notice";
import { Button, buttonVariants } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import { handOver, MAX_HANDOVER_CHARS } from "@/lib/help.api";
import { cn } from "@/lib/utils";

type HandoverFormProps = {
  workspaceId: string;
  conversationId: string;
  /** The message box starts with this, usually the customer's last question. */
  suggestedMessage: string;
  onDone: () => void;
  onClose: () => void;
};

function HandoverForm({ workspaceId, conversationId, suggestedMessage, onDone, onClose }: HandoverFormProps) {
  const { session } = useAuth();
  const [message, setMessage] = useState(suggestedMessage);
  const mutation = useMutation({
    mutationFn: () => handOver(session!.access_token, workspaceId, conversationId, message.trim()),
    onSuccess: onDone,
  });
  const tooLong = message.length > MAX_HANDOVER_CHARS;

  if (mutation.isSuccess) {
    return (
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 pb-4">
        <Notice tone="success">
          Request #{mutation.data} was sent to the support team. They'll reply on the request, and you'll see it in My
          requests.
        </Notice>
        <div className="flex flex-col gap-2 sm:flex-row">
          <Link to={`/tickets/${mutation.data}`} className={buttonVariants()}>View request</Link>
          <Button variant="outline" onClick={onClose}>Back to the conversation</Button>
        </div>
      </div>
    );
  }

  return (
    <form
      noValidate
      className="flex min-h-0 flex-1 flex-col"
      onSubmit={(event) => {
        event.preventDefault();
        if (message.trim() && !tooLong) mutation.mutate();
      }}
    >
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 pb-4">
        {mutation.isError && <Notice tone="error">{mutation.error.message}</Notice>}
        <div className="space-y-1.5">
          <label htmlFor="handover-message" className="text-sm font-medium">What should the team know?</label>
          <Textarea
            id="handover-message"
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            rows={6}
            aria-invalid={tooLong || undefined}
            aria-describedby="handover-message-help"
            disabled={mutation.isPending}
          />
          <p id="handover-message-help" className={cn("text-xs text-muted-foreground", tooLong && "text-destructive")}>
            {tooLong
              ? `${message.length.toLocaleString()} / ${MAX_HANDOVER_CHARS.toLocaleString()} characters. Shorten your message.`
              : "Add order numbers or anything else that helps."}
          </p>
        </div>
        <div className="rounded-lg border bg-muted/30 p-3 text-xs leading-5 text-muted-foreground">
          A request is opened with your message. The support team can also read this conversation with the assistant,
          so you don't need to repeat it.
        </div>
      </div>
      <div className="flex flex-col-reverse gap-2 border-t p-4 sm:flex-row sm:justify-end">
        <Button type="button" variant="outline" onClick={onClose} disabled={mutation.isPending}>Cancel</Button>
        <Button type="submit" disabled={!message.trim() || tooLong || mutation.isPending}>
          {mutation.isPending ? <LoaderCircle aria-hidden="true" className="animate-spin" /> : <Headset aria-hidden="true" />}
          Send to support team
        </Button>
      </div>
    </form>
  );
}

type HandoverSheetProps = Omit<HandoverFormProps, "onClose"> & { open: boolean; onOpenChange: (open: boolean) => void };

/** Passes the conversation to the support team, only after the customer confirms with their own message. */
export default function HandoverSheet({ open, onOpenChange, ...formProps }: HandoverSheetProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="data-[side=right]:w-full data-[side=right]:sm:max-w-md">
        <SheetHeader>
          <SheetTitle>Contact the support team</SheetTitle>
          <SheetDescription>A person from the team will reply to you.</SheetDescription>
        </SheetHeader>
        {/* Rendered only while open, so each attempt starts fresh. */}
        {open && <HandoverForm {...formProps} onClose={() => onOpenChange(false)} />}
      </SheetContent>
    </Sheet>
  );
}
