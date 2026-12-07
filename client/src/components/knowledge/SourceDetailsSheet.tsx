import type { ReactNode } from "react";
import { LoaderCircle, RotateCw, Trash2 } from "lucide-react";

import SourceStatusBadge from "@/components/knowledge/SourceStatusBadge";
import Notice from "@/components/shared/Notice";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { formatDateTime, getMemberName } from "@/lib/format";
import { formatBytes, type KnowledgeSource } from "@/lib/knowledge.api";

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 py-2.5">
      <dt className="shrink-0 text-muted-foreground">{label}</dt>
      <dd className="min-w-0 text-right break-words">{children}</dd>
    </div>
  );
}

type SourceDetailsSheetProps = {
  source: KnowledgeSource | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Omitted when the signed-in user may not manage documents. */
  onRetry?: (source: KnowledgeSource) => void;
  onDelete?: (source: KnowledgeSource) => void;
  retrying?: boolean;
  /** Why the actions cannot be used right now, such as the server not being connected. */
  actionsUnavailable?: string;
};

export default function SourceDetailsSheet({
  source, open, onOpenChange, onRetry, onDelete, retrying = false, actionsUnavailable,
}: SourceDetailsSheetProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="data-[side=right]:w-full data-[side=right]:sm:max-w-md">
        {source && (
          <>
            <SheetHeader>
              <SheetTitle className="pr-8 break-words">{source.title}</SheetTitle>
              <SheetDescription className="break-all">{source.file_name}</SheetDescription>
            </SheetHeader>
            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 pb-4">
              <SourceStatusBadge status={source.status} />
              {source.status === "FAILED" && (
                <Notice tone="error">{source.error_message ?? "Processing failed for an unknown reason."}</Notice>
              )}
              {(source.status === "PENDING" || source.status === "PROCESSING") && (
                <Notice tone="info">This document is being prepared. This page updates on its own.</Notice>
              )}
              <dl className="divide-y text-sm">
                <Row label="Size">{formatBytes(source.size_bytes)}</Row>
                <Row label="Sections">{source.chunk_count ?? "—"}</Row>
                <Row label="Uploaded by">
                  {source.uploaded_by ? getMemberName({ full_name: source.uploaded_by.name, email: source.uploaded_by.email }) : "Former member"}
                </Row>
                <Row label="Uploaded">{formatDateTime(source.created_at)}</Row>
                <Row label="Ready since">{source.processed_at ? formatDateTime(source.processed_at) : "—"}</Row>
              </dl>
            </div>
            {(onRetry || onDelete) && (
              <div className="space-y-2 border-t p-4">
                {actionsUnavailable && <p className="text-xs text-muted-foreground">{actionsUnavailable}</p>}
                <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
                  {onDelete && (
                    <Button variant="destructive" disabled={Boolean(actionsUnavailable)} onClick={() => onDelete(source)}>
                      <Trash2 aria-hidden="true" />
                      Delete
                    </Button>
                  )}
                  {onRetry && source.status === "FAILED" && (
                    <Button disabled={Boolean(actionsUnavailable) || retrying} onClick={() => onRetry(source)}>
                      {retrying ? <LoaderCircle aria-hidden="true" className="animate-spin" /> : <RotateCw aria-hidden="true" />}
                      Retry processing
                    </Button>
                  )}
                </div>
              </div>
            )}
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}
