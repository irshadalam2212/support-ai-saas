import { forwardRef } from "react";
import { ChevronDown, FileText } from "lucide-react";

import { describeLocation, type AnswerSource } from "@/lib/assistant.api";
import { cn } from "@/lib/utils";

type AnswerSourcesProps = {
  sources: AnswerSource[];
  /** Ranks whose excerpt is shown. */
  openRanks: ReadonlySet<number>;
  onToggle: (rank: number) => void;
  /** Sections the model was given but did not cite are folded away until asked for. */
  showOthers: boolean;
  onToggleOthers: () => void;
  /** The source of the citation the person clicked last. */
  highlighted: number | null;
};

function SourceItem({ source, open, highlighted, onToggle }: {
  source: AnswerSource;
  open: boolean;
  highlighted: boolean;
  onToggle: () => void;
}) {
  const location = describeLocation(source.location);
  const panelId = `source-${source.chunk_id ?? "deleted"}-${source.rank}`;
  return (
    <li data-rank={source.rank} className={cn("rounded-lg border bg-background transition-shadow", highlighted && "ring-2 ring-primary/40")}>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={onToggle}
        className="flex w-full items-start gap-2.5 rounded-lg px-3 py-2 text-left text-sm hover:bg-muted/50 focus-visible:ring-3 focus-visible:ring-ring/40 focus-visible:outline-none"
      >
        <span
          className={cn(
            "mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-md text-[0.7rem] font-semibold",
            source.cited ? "bg-primary/10 text-primary" : "bg-muted text-muted-foreground",
          )}
        >
          {source.rank}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium">{source.document_title}</span>
          <span className="block truncate text-xs text-muted-foreground">
            {[location, `${Math.round(source.similarity * 100)}% match`, source.source_id && source.excerpt ? null : "Document deleted"]
              .filter(Boolean)
              .join(" · ")}
          </span>
        </span>
        <ChevronDown aria-hidden="true" className={cn("mt-1 size-4 shrink-0 text-muted-foreground transition-transform", open && "rotate-180")} />
      </button>
      {open && (
        <div id={panelId} className="border-t px-3 py-2.5">
          {source.excerpt ? (
            <p className="max-h-56 overflow-y-auto text-xs leading-5 whitespace-pre-wrap text-muted-foreground">{source.excerpt}</p>
          ) : (
            <p className="text-xs text-muted-foreground italic">The document was deleted, so the text quoted from it is no longer kept.</p>
          )}
        </div>
      )}
    </li>
  );
}

const AnswerSources = forwardRef<HTMLDivElement, AnswerSourcesProps>(function AnswerSources(
  { sources, openRanks, onToggle, showOthers, onToggleOthers, highlighted },
  ref,
) {
  if (sources.length === 0) return null;
  const cited = sources.filter((s) => s.cited);
  const others = sources.filter((s) => !s.cited);
  const item = (source: AnswerSource) => (
    <SourceItem
      key={source.rank}
      source={source}
      open={openRanks.has(source.rank)}
      highlighted={highlighted === source.rank}
      onToggle={() => onToggle(source.rank)}
    />
  );

  return (
    <div ref={ref} className="space-y-2">
      {cited.length > 0 && (
        <>
          <p className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            <FileText aria-hidden="true" className="size-3.5" />
            {cited.length === 1 ? "Source" : `Sources (${cited.length})`}
          </p>
          <ul className="space-y-1.5">{cited.map(item)}</ul>
        </>
      )}
      {others.length > 0 && (
        <>
          <button
            type="button"
            aria-expanded={showOthers}
            onClick={onToggleOthers}
            className="flex items-center gap-1 rounded text-xs text-muted-foreground hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/40 focus-visible:outline-none"
          >
            <ChevronDown aria-hidden="true" className={cn("size-3.5 transition-transform", showOthers && "rotate-180")} />
            {cited.length > 0 ? "Also searched" : "Sections searched"} ({others.length})
          </button>
          {showOthers && <ul className="space-y-1.5">{others.map(item)}</ul>}
        </>
      )}
    </div>
  );
});

export default AnswerSources;
