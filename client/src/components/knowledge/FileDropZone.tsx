import { useId, useRef, useState } from "react";
import { FileText, Upload, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ACCEPTED_FILES, checkFile, formatBytes } from "@/lib/knowledge.api";
import { cn } from "@/lib/utils";

type FileDropZoneProps = {
  file: File | null;
  onChange: (file: File | null) => void;
  disabled?: boolean;
};

/** Choose one file by clicking or by dropping it here. Unsupported files are explained at once. */
export default function FileDropZone({ file, onChange, disabled = false }: FileDropZoneProps) {
  const inputId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [problem, setProblem] = useState("");

  function take(candidate: File | undefined) {
    if (!candidate) return;
    const reason = checkFile(candidate);
    setProblem(reason ?? "");
    onChange(reason ? null : candidate);
  }

  if (file) {
    return (
      <div className="flex items-center gap-3 rounded-lg border p-3">
        <span className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
          <FileText aria-hidden="true" className="size-5" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium" title={file.name}>{file.name}</p>
          <p className="text-xs text-muted-foreground">{formatBytes(file.size)}</p>
        </div>
        <Button type="button" variant="ghost" size="icon" disabled={disabled} aria-label={`Remove ${file.name}`} onClick={() => onChange(null)}>
          <X aria-hidden="true" />
        </Button>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <label
        htmlFor={inputId}
        onDragOver={(event) => {
          event.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          if (!disabled) take(event.dataTransfer.files[0]);
        }}
        className={cn(
          "flex cursor-pointer flex-col items-center gap-2 rounded-xl border-2 border-dashed px-6 py-10 text-center transition-colors",
          "has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-ring",
          dragging ? "border-primary bg-primary/5" : "hover:border-primary/50 hover:bg-muted/40",
          problem && "border-destructive/50",
          disabled && "cursor-not-allowed opacity-60",
        )}
      >
        <span className="flex size-11 items-center justify-center rounded-xl bg-primary/10 text-primary">
          <Upload aria-hidden="true" className="size-5" />
        </span>
        <span className="font-medium">
          <span className="text-primary">Choose a file</span> or drag it here
        </span>
        <span className="text-xs text-muted-foreground">{ACCEPTED_FILES.label}</span>
        <input
          ref={input}
          id={inputId}
          type="file"
          className="sr-only"
          accept={[...ACCEPTED_FILES.extensions, ...ACCEPTED_FILES.mimeTypes].join(",")}
          disabled={disabled}
          aria-describedby={problem ? `${inputId}-problem` : undefined}
          onChange={(event) => {
            take(event.target.files?.[0]);
            // Allows choosing the same file again after removing it.
            event.target.value = "";
          }}
        />
      </label>
      {problem && <p id={`${inputId}-problem`} role="alert" className="text-xs text-destructive">{problem}</p>}
    </div>
  );
}
