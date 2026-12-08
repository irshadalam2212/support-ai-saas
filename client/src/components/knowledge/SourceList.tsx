import { FileText } from "lucide-react";

import SourceStatusBadge from "@/components/knowledge/SourceStatusBadge";
import { SourceVisibilityBadge } from "@/components/knowledge/SourceVisibility";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDate } from "@/lib/format";
import { formatBytes, type KnowledgeSource } from "@/lib/knowledge.api";

function OpenButton({ source, onOpen }: { source: KnowledgeSource; onOpen: (source: KnowledgeSource) => void }) {
  return (
    <button
      type="button"
      onClick={() => onOpen(source)}
      className="block max-w-full truncate rounded-sm text-left font-medium hover:underline pointer-coarse:-my-2 pointer-coarse:py-3"
      title={source.title}
    >
      {source.title}
    </button>
  );
}

/** A table on wider screens and a stacked list on smaller ones. */
export default function SourceList({ sources, onOpen }: { sources: KnowledgeSource[]; onOpen: (source: KnowledgeSource) => void }) {
  return (
    <>
      <div className="hidden md:block">
        <Table className="table-fixed">
          <TableHeader className="bg-muted/40">
            <TableRow>
              <TableHead className="px-5 text-muted-foreground">Document</TableHead>
              <TableHead className="w-36 px-3 text-muted-foreground">Status</TableHead>
              <TableHead className="w-32 px-3 text-muted-foreground">Answers for</TableHead>
              <TableHead className="w-24 px-3 text-muted-foreground">Size</TableHead>
              <TableHead className="w-24 px-3 text-muted-foreground">Sections</TableHead>
              <TableHead className="w-32 px-5 text-muted-foreground">Uploaded</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {sources.map((source) => (
              <TableRow key={source.id}>
                <TableCell className="px-5 py-3">
                  <div className="flex min-w-0 items-center gap-3">
                    <FileText aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
                    <div className="min-w-0">
                      <OpenButton source={source} onOpen={onOpen} />
                      <p className="truncate text-xs text-muted-foreground">{source.file_name}</p>
                    </div>
                  </div>
                </TableCell>
                <TableCell className="px-3 py-3"><SourceStatusBadge status={source.status} /></TableCell>
                <TableCell className="px-3 py-3"><SourceVisibilityBadge visibility={source.visibility} /></TableCell>
                <TableCell className="px-3 py-3 text-muted-foreground">{formatBytes(source.size_bytes)}</TableCell>
                <TableCell className="px-3 py-3 text-muted-foreground tabular-nums">{source.chunk_count ?? "—"}</TableCell>
                <TableCell className="px-5 py-3 text-muted-foreground">{formatDate(source.created_at)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <ul className="divide-y md:hidden">
        {sources.map((source) => (
          <li key={source.id} className="space-y-2 px-5 py-3.5">
            <OpenButton source={source} onOpen={onOpen} />
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <SourceStatusBadge status={source.status} />
              <SourceVisibilityBadge visibility={source.visibility} />
              <span>{formatBytes(source.size_bytes)}</span>
              <span>Uploaded {formatDate(source.created_at)}</span>
            </div>
          </li>
        ))}
      </ul>
    </>
  );
}
