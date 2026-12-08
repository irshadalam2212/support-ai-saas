import { useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Upload } from "lucide-react";

import { useAuth } from "@/components/auth/AuthContext";
import TextField from "@/components/auth/TextField";
import FileDropZone from "@/components/knowledge/FileDropZone";
import { VisibilitySwitch } from "@/components/knowledge/SourceVisibility";
import Notice from "@/components/shared/Notice";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { isNotConnected, uploadSource, type KnowledgeSource, type SourceVisibility } from "@/lib/knowledge.api";

type UploadFormProps = {
  workspaceId: string;
  /** False until the server supports uploads: the form can be tried but not sent. */
  connected: boolean;
  onUploaded: (source: KnowledgeSource) => void;
  onCancel: () => void;
};

function UploadForm({ workspaceId, connected, onUploaded, onCancel }: UploadFormProps) {
  const { session } = useAuth();
  const queryClient = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [visibility, setVisibility] = useState<SourceVisibility>("INTERNAL");
  const [progress, setProgress] = useState(0);
  const cancel = useRef<AbortController | null>(null);

  const uploadMutation = useMutation({
    mutationFn: () => {
      cancel.current = new AbortController();
      setProgress(0);
      return uploadSource(session!.access_token, workspaceId, file!, title, visibility, setProgress, cancel.current.signal);
    },
    onSuccess: async (source) => {
      onUploaded(source);
      await queryClient.invalidateQueries({ queryKey: ["knowledge", workspaceId] });
    },
  });

  const cancelled = uploadMutation.error instanceof DOMException && uploadMutation.error.name === "AbortError";
  const notConnected = !connected || isNotConnected(uploadMutation.error);

  return (
    <form
      noValidate
      className="flex min-h-0 flex-1 flex-col"
      onSubmit={(event) => {
        event.preventDefault();
        if (file && connected) uploadMutation.mutate();
      }}
    >
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 pb-4">
        {notConnected && (
          <Notice tone="info">
            The API server doesn't have the knowledge base yet. You can try choosing a file, but nothing will be sent or saved.
          </Notice>
        )}
        {uploadMutation.isError && !cancelled && !notConnected && <Notice tone="error">{uploadMutation.error.message}</Notice>}
        {cancelled && <Notice tone="info">Upload cancelled.</Notice>}

        <FileDropZone
          file={file}
          disabled={uploadMutation.isPending}
          onChange={(next) => {
            setFile(next);
            uploadMutation.reset();
            if (next && !title) setTitle(next.name.replace(/\.[^.]+$/, "").replace(/[-_]+/g, " "));
          }}
        />
        <TextField
          id="source-title"
          label="Title (optional)"
          maxLength={200}
          autoComplete="off"
          placeholder="Shown in the list and in answer sources"
          value={title}
          disabled={uploadMutation.isPending}
          onChange={(event) => setTitle(event.target.value)}
        />
        <VisibilitySwitch
          id="source-visibility"
          visibility={visibility}
          onChange={setVisibility}
          disabled={uploadMutation.isPending}
        />

        {uploadMutation.isPending && (
          <div className="space-y-1.5" aria-live="polite">
            <Progress value={progress} aria-label="Upload progress" />
            <p className="text-xs text-muted-foreground">
              {progress < 100 ? `Uploading… ${progress}%` : "Upload complete. Preparing the document…"}
            </p>
          </div>
        )}

        <div className="rounded-lg border bg-muted/30 p-3 text-xs leading-5 text-muted-foreground">
          After uploading, the text is read, split into sections, and prepared for search in the background. The
          document shows <strong className="font-medium text-foreground">Ready</strong> when the AI assistant can use
          it. Scanned PDFs without
          text and password-protected PDFs cannot be read.
        </div>
      </div>
      <div className="flex flex-col-reverse gap-2 border-t p-4 sm:flex-row sm:justify-end">
        {uploadMutation.isPending ? (
          <Button type="button" variant="outline" onClick={() => cancel.current?.abort()}>Cancel upload</Button>
        ) : (
          <Button type="button" variant="outline" onClick={onCancel}>Close</Button>
        )}
        <Button type="submit" disabled={!file || !connected || uploadMutation.isPending}>
          {uploadMutation.isPending ? <LoaderCircle aria-hidden="true" className="animate-spin" /> : <Upload aria-hidden="true" />}
          Upload
        </Button>
      </div>
    </form>
  );
}

type UploadSourceSheetProps = Omit<UploadFormProps, "onCancel"> & { open: boolean; onOpenChange: (open: boolean) => void };

export default function UploadSourceSheet({ open, onOpenChange, ...formProps }: UploadSourceSheetProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="data-[side=right]:w-full data-[side=right]:sm:max-w-md">
        <SheetHeader>
          <SheetTitle>Upload a document</SheetTitle>
          <SheetDescription>Add an FAQ, guide, or policy to this workspace's knowledge base.</SheetDescription>
        </SheetHeader>
        {/* Rendered only while open, so each upload starts fresh. */}
        {open && <UploadForm {...formProps} onCancel={() => onOpenChange(false)} />}
      </SheetContent>
    </Sheet>
  );
}
