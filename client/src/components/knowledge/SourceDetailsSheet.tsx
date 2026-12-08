import type { ReactNode } from "react";
import { Download, LoaderCircle, RotateCw, Trash2 } from "lucide-react";

import SourceStatusBadge from "@/components/knowledge/SourceStatusBadge";
import { SourceVisibilityBadge, VisibilitySwitch } from "@/components/knowledge/SourceVisibility";
import Notice from "@/components/shared/Notice";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { formatDateTime, getMemberName } from "@/lib/format";
import { formatBytes, isStuck, type KnowledgeSource, type SourceVisibility } from "@/lib/knowledge.api";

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
  /** Every staff member may download the original file. */
  onDownload?: (source: KnowledgeSource) => void;
  downloading?: boolean;
  /** Omitted when the signed-in user may not change who can get answers from documents. */
  onVisibilityChange?: (source: KnowledgeSource, visibility: SourceVisibility) => void;
  changingVisibility?: boolean;
  /** Why the last action failed, shown above the buttons. */
  actionError?: string;
  /** Why the actions cannot be used right now, such as sample documents being shown. */
  actionsUnavailable?: string;
};

export default function SourceDetailsSheet({
  source, open, onOpenChange, onRetry, onDelete, retrying = false, onDownload, downloading = false, onVisibilityChange,
  changingVisibility = false, actionError, actionsUnavailable,
}: SourceDetailsSheetProps) {
  const stuck = source ? isStuck(source) : false;
  const canRetry = Boolean(onRetry && source && (source.status === "FAILED" || stuck));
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
              <div className="flex flex-wrap gap-2">
                <SourceStatusBadge status={source.status} />
                <SourceVisibilityBadge visibility={source.visibility} />
              </div>
              {onVisibilityChange && (
                <VisibilitySwitch
                  id="source-details-visibility"
                  visibility={source.visibility}
                  disabled={Boolean(actionsUnavailable) || changingVisibility}
                  onChange={(visibility) => onVisibilityChange(source, visibility)}
                />
              )}
              {source.status === "FAILED" && (
                <Notice tone="error">{source.error_message ?? "Processing failed for an unknown reason."}</Notice>
              )}
              {(source.status === "PENDING" || source.status === "PROCESSING") && (
                stuck ? (
                  <Notice tone="warning">
                    This document has been waiting for over 15 minutes. The background worker may not be running.
                    {onRetry ? " You can try processing it again." : " An owner or admin can try processing it again."}
                  </Notice>
                ) : (
                  <Notice tone="info">This document is being prepared. This page updates on its own.</Notice>
                )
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
            {(onRetry || onDelete || onDownload) && (
              <div className="space-y-2 border-t p-4">
                {actionsUnavailable && <p className="text-xs text-muted-foreground">{actionsUnavailable}</p>}
                {actionError && <Notice tone="error">{actionError}</Notice>}
                <div className="flex flex-col-reverse gap-2 sm:flex-row sm:flex-wrap sm:justify-end">
                  {onDownload && (
                    <Button variant="outline" disabled={Boolean(actionsUnavailable) || downloading} onClick={() => onDownload(source)}>
                      {downloading ? <LoaderCircle aria-hidden="true" className="animate-spin" /> : <Download aria-hidden="true" />}
                      Download original
                    </Button>
                  )}
                  {onDelete && (
                    <Button variant="destructive" disabled={Boolean(actionsUnavailable)} onClick={() => onDelete(source)}>
                      <Trash2 aria-hidden="true" />
                      Delete
                    </Button>
                  )}
                  {onRetry && canRetry && (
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
