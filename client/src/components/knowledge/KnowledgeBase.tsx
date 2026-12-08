import { useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, Eye, PlugZap, SearchX, Upload } from "lucide-react";

import { useAuth } from "@/components/auth/AuthContext";
import SourceDetailsSheet from "@/components/knowledge/SourceDetailsSheet";
import SourceList from "@/components/knowledge/SourceList";
import UploadSourceSheet from "@/components/knowledge/UploadSourceSheet";
import ConfirmDialog from "@/components/shared/ConfirmDialog";
import EmptyState from "@/components/shared/EmptyState";
import ErrorState from "@/components/shared/ErrorState";
import LoadingState from "@/components/shared/LoadingState";
import Notice from "@/components/shared/Notice";
import PageHeader from "@/components/shared/PageHeader";
import Pagination from "@/components/shared/Pagination";
import SearchInput from "@/components/shared/SearchInput";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { WorkspaceSummary } from "@/lib/fastapi.api";
import {
  ACCEPTED_FILES,
  deleteSource,
  getDownloadLink,
  isNotConnected,
  listSources,
  retrySource,
  updateSourceVisibility,
  type KnowledgeSource,
  type SourceStatus,
  type SourceVisibility,
} from "@/lib/knowledge.api";
import { SAMPLE_SOURCES } from "@/lib/knowledge.samples";
import { canManageWorkspace } from "@/lib/roles";

const PAGE_SIZE = 25;
const STATUS_OPTIONS = [
  { value: "all", label: "All statuses" },
  { value: "READY", label: "Ready" },
  { value: "PROCESSING", label: "Processing" },
  { value: "PENDING", label: "Pending" },
  { value: "FAILED", label: "Failed" },
];
const SAMPLE_REASON = "These are sample documents, so nothing can be changed, downloaded, retried, or deleted.";

export default function KnowledgeBase({ workspace }: { workspace: WorkspaceSummary }) {
  const { session } = useAuth();
  const queryClient = useQueryClient();
  const canManage = canManageWorkspace(workspace.role);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<"all" | SourceStatus>("all");
  const [page, setPage] = useState(1);
  const [preview, setPreview] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [selected, setSelected] = useState<KnowledgeSource | null>(null);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [message, setMessage] = useState("");

  const sourcesQuery = useQuery({
    queryKey: ["knowledge", workspace.id, { q, status, page }],
    queryFn: () =>
      listSources(session!.access_token, workspace.id, { q, status: status === "all" ? null : status, page, pageSize: PAGE_SIZE }),
    enabled: Boolean(session?.access_token),
    placeholderData: keepPreviousData,
    retry: (count, error) => !isNotConnected(error) && count < 2,
    // Keep checking while documents are being prepared.
    refetchInterval: (query) =>
      query.state.data?.items.some((s) => s.status === "PENDING" || s.status === "PROCESSING") ? 4000 : false,
  });
  const notConnected = isNotConnected(sourcesQuery.error);

  const retryMutation = useMutation({
    mutationFn: (source: KnowledgeSource) => retrySource(session!.access_token, workspace.id, source.id),
    onSuccess: (source) => {
      setSelected(source);
      setMessage(source.status === "FAILED" ? "" : `Processing ${source.title} again.`);
      return queryClient.invalidateQueries({ queryKey: ["knowledge", workspace.id] });
    },
  });
  const visibilityMutation = useMutation({
    mutationFn: ({ source, visibility }: { source: KnowledgeSource; visibility: SourceVisibility }) =>
      updateSourceVisibility(session!.access_token, workspace.id, source.id, visibility),
    onSuccess: (source) => {
      setSelected(source);
      setMessage(
        source.visibility === "CUSTOMERS"
          ? `Customers can now get answers from ${source.title}.`
          : `${source.title} is now for staff only.`,
      );
      return queryClient.invalidateQueries({ queryKey: ["knowledge", workspace.id] });
    },
  });
  const downloadMutation = useMutation({
    mutationFn: (source: KnowledgeSource) => getDownloadLink(session!.access_token, workspace.id, source.id),
    // The link makes the browser save the file, so the page stays where it is.
    onSuccess: (url) => window.location.assign(url),
  });
  const deleteMutation = useMutation({
    mutationFn: (source: KnowledgeSource) => deleteSource(session!.access_token, workspace.id, source.id),
    onSuccess: (_result, source) => {
      setDeleteOpen(false);
      setDetailsOpen(false);
      setMessage(`${source.title} was deleted.`);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["knowledge", workspace.id] }),
  });

  // Sample documents are filtered here, in the browser, only in preview mode.
  const sampleItems = SAMPLE_SOURCES.filter(
    (s) => (status === "all" || s.status === status) && `${s.title} ${s.file_name}`.toLowerCase().includes(q.trim().toLowerCase()),
  );
  const showingSamples = notConnected && preview;
  const items = showingSamples ? sampleItems : sourcesQuery.data?.items ?? [];
  // The open panel follows the list as it refreshes, so its status stays current.
  const current = (selected && items.find((s) => s.id === selected.id)) ?? selected;

  function open(source: KnowledgeSource) {
    retryMutation.reset();
    downloadMutation.reset();
    visibilityMutation.reset();
    setSelected(source);
    setDetailsOpen(true);
  }

  const uploadButton = canManage && (
    <Button onClick={() => setUploading(true)}>
      <Upload aria-hidden="true" />
      Upload document
    </Button>
  );

  function results() {
    if (sourcesQuery.isPending) return <LoadingState label="Loading documents" rows={4} className="p-5" />;
    if (notConnected && !preview) {
      return (
        <EmptyState
          icon={PlugZap}
          title="The knowledge base isn't connected yet"
          description="The API server you're connected to doesn't have the knowledge base yet. Restart it with the latest code and reload this page. Meanwhile, you can preview the screen with sample documents."
          action={
            <Button variant="outline" onClick={() => setPreview(true)}>
              <Eye aria-hidden="true" />
              Preview with sample documents
            </Button>
          }
        />
      );
    }
    if (sourcesQuery.isError && !notConnected) {
      return (
        <ErrorState
          title="Couldn't load documents"
          message={sourcesQuery.error.message}
          onRetry={() => void sourcesQuery.refetch()}
          retrying={sourcesQuery.isFetching}
        />
      );
    }
    const total = showingSamples ? sampleItems.length : sourcesQuery.data?.total ?? 0;
    const filtered = q.trim() !== "" || status !== "all";
    if (total === 0) {
      return filtered ? (
        <EmptyState
          icon={SearchX}
          title="No matching documents"
          description="Try a different search or status."
          action={<Button variant="outline" onClick={() => { setQ(""); setStatus("all"); }}>Clear filters</Button>}
        />
      ) : (
        <EmptyState
          icon={BookOpen}
          title="No documents yet"
          description={canManage ? `Upload FAQs, guides, and policies. ${ACCEPTED_FILES.label}.` : "Owners and admins can upload documents here."}
          action={uploadButton || undefined}
        />
      );
    }
    return (
      <div aria-busy={sourcesQuery.isPlaceholderData} className={sourcesQuery.isPlaceholderData ? "opacity-60" : ""}>
        <SourceList sources={items} onOpen={open} />
        <Pagination page={showingSamples ? 1 : sourcesQuery.data!.page} pageSize={PAGE_SIZE} total={total} onPageChange={setPage} />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Knowledge base"
        description="FAQs, guides, and policies your support answers are based on."
        actions={uploadButton || undefined}
      />

      {showingSamples && (
        <Notice tone="warning">
          <span className="flex flex-wrap items-center gap-2">
            <Badge variant="warning">Sample data</Badge>
            These documents are examples for previewing the screen. They are not real, and nothing here is saved.
            <Button variant="link" className="h-auto p-0" onClick={() => setPreview(false)}>Hide samples</Button>
          </span>
        </Notice>
      )}
      {message && <Notice tone="success">{message}</Notice>}

      {(!notConnected || preview) && (
        <div className="flex flex-col gap-3 sm:flex-row">
          <SearchInput value={q} onChange={(value) => { setQ(value); setPage(1); }} label="Search documents" placeholder="Search by title or file name" />
          <Select items={STATUS_OPTIONS} value={status} onValueChange={(value) => { if (value) { setStatus(value as typeof status); setPage(1); } }}>
            <SelectTrigger aria-label="Filter by status" className="w-full sm:w-44">
              <SelectValue />
            </SelectTrigger>
            <SelectContent alignItemWithTrigger={false}>
              {STATUS_OPTIONS.map((option) => (
                <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      )}

      <Card>{results()}</Card>

      {canManage && (
        <UploadSourceSheet
          open={uploading}
          onOpenChange={setUploading}
          workspaceId={workspace.id}
          connected={!notConnected}
          onUploaded={(source) => {
            setUploading(false);
            setMessage(
              source.status === "FAILED"
                ? `${source.title} was uploaded, but couldn't be prepared: ${source.error_message ?? "unknown reason"}`
                : `${source.title} was uploaded and is being prepared.`,
            );
          }}
        />
      )}

      <SourceDetailsSheet
        source={current}
        open={detailsOpen}
        onOpenChange={setDetailsOpen}
        onRetry={canManage ? (source) => retryMutation.mutate(source) : undefined}
        onDelete={canManage ? (source) => { deleteMutation.reset(); setSelected(source); setDeleteOpen(true); } : undefined}
        retrying={retryMutation.isPending}
        onDownload={(source) => downloadMutation.mutate(source)}
        downloading={downloadMutation.isPending}
        onVisibilityChange={canManage ? (source, visibility) => visibilityMutation.mutate({ source, visibility }) : undefined}
        changingVisibility={visibilityMutation.isPending}
        actionError={retryMutation.error?.message ?? downloadMutation.error?.message ?? visibilityMutation.error?.message}
        actionsUnavailable={notConnected ? SAMPLE_REASON : undefined}
      />

      {selected && (
        <ConfirmDialog
          open={deleteOpen}
          onOpenChange={setDeleteOpen}
          title={`Delete ${selected.title}?`}
          description="The file and everything prepared from it are removed. The AI assistant will no longer use it."
          confirmLabel="Delete document"
          destructive
          pending={deleteMutation.isPending}
          error={deleteMutation.error?.message}
          onConfirm={() => deleteMutation.mutate(selected)}
        />
      )}
    </div>
  );
}
