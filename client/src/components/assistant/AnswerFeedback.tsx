import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { ThumbsDown, ThumbsUp } from "lucide-react";

import { useAuth } from "@/components/auth/AuthContext";
import { FEEDBACK_REASONS, rateAnswer, takeBackRating, type Feedback, type FeedbackReason } from "@/lib/assistant.api";
import { cn } from "@/lib/utils";

const REASON_LABELS: Record<FeedbackReason, string> = {
  INCORRECT: "Incorrect",
  INCOMPLETE: "Incomplete",
  NOT_RELEVANT: "Not relevant",
  OTHER: "Something else",
};

type AnswerFeedbackProps = {
  area: "assistant" | "help";
  workspaceId: string;
  messageId: string;
  /** The person's saved rating, when they gave one. */
  initial: Feedback | null;
  /** Called after the rating was saved or taken back, so cached conversations stay in step. */
  onChange: (feedback: Feedback | null) => void;
};

/** A thumbs up or down on one answer, with an optional reason after a thumbs down. */
export default function AnswerFeedback({ area, workspaceId, messageId, initial, onChange }: AnswerFeedbackProps) {
  const { session } = useAuth();
  const token = session?.access_token;
  const [value, setValue] = useState<Feedback | null>(initial);

  const save = useMutation({
    mutationFn: (next: Feedback) => rateAnswer(token!, area, workspaceId, messageId, next),
    onSuccess: (saved) => {
      setValue(saved);
      onChange(saved);
    },
  });
  const clear = useMutation({
    mutationFn: () => takeBackRating(token!, area, workspaceId, messageId),
    onSuccess: () => {
      setValue(null);
      onChange(null);
    },
  });
  const busy = save.isPending || clear.isPending;
  const failed = save.isError || clear.isError;

  function rate(rating: "UP" | "DOWN") {
    save.reset();
    clear.reset();
    if (value?.rating === rating) clear.mutate();
    else save.mutate({ rating, reason: null });
  }

  function chooseReason(reason: FeedbackReason) {
    save.reset();
    // Choosing the chosen reason again removes it, keeping the thumbs down.
    save.mutate({ rating: "DOWN", reason: value?.reason === reason ? null : reason });
  }

  const button = "inline-flex size-7 items-center justify-center rounded-md border border-transparent text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none disabled:opacity-50";

  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5" role="group" aria-label="Rate this answer">
      <span className="text-xs text-muted-foreground">Was this helpful?</span>
      <button
        type="button"
        className={cn(button, value?.rating === "UP" && "bg-success/10 text-success hover:bg-success/15 hover:text-success")}
        aria-label="Helpful"
        aria-pressed={value?.rating === "UP"}
        disabled={busy}
        onClick={() => rate("UP")}
      >
        <ThumbsUp aria-hidden="true" className="size-3.5" />
      </button>
      <button
        type="button"
        className={cn(button, value?.rating === "DOWN" && "bg-destructive/10 text-destructive hover:bg-destructive/15 hover:text-destructive")}
        aria-label="Not helpful"
        aria-pressed={value?.rating === "DOWN"}
        disabled={busy}
        onClick={() => rate("DOWN")}
      >
        <ThumbsDown aria-hidden="true" className="size-3.5" />
      </button>
      {value?.rating === "DOWN" && (
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="What was wrong?">
          <span className="text-xs text-muted-foreground">What was wrong?</span>
          {FEEDBACK_REASONS.map((reason) => (
            <button
              key={reason}
              type="button"
              aria-pressed={value.reason === reason}
              disabled={busy}
              onClick={() => chooseReason(reason)}
              className={cn(
                "rounded-full border px-2.5 py-0.5 text-xs transition-colors hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none disabled:opacity-50",
                value.reason === reason && "border-primary bg-primary/10 text-primary",
              )}
            >
              {REASON_LABELS[reason]}
            </button>
          ))}
        </div>
      )}
      {value && !failed && !busy && <span className="sr-only" role="status">Thanks for the feedback</span>}
      {failed && (
        <span className="text-xs text-destructive" role="alert">
          Couldn't save your rating. Try again.
        </span>
      )}
    </div>
  );
}
