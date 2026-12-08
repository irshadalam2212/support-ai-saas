import { BookOpen, ChevronDown } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { MAX_SEARCH_SOURCES } from "@/lib/assistant.api";
import type { KnowledgeSource } from "@/lib/knowledge.api";

type DocumentPickerProps = {
  /** Ready documents in the workspace. */
  documents: KnowledgeSource[];
  /** Chosen document ids; empty means every document. */
  selected: string[];
  onChange: (ids: string[]) => void;
  disabled?: boolean;
};

/** Limits the next questions to some documents. The server checks the choice again. */
export default function DocumentPicker({ documents, selected, onChange, disabled }: DocumentPickerProps) {
  const chosen = documents.filter((d) => selected.includes(d.id));
  const label =
    chosen.length === 0 ? "All documents" : chosen.length === 1 ? chosen[0].title : `${chosen.length} documents`;
  const full = selected.length >= MAX_SEARCH_SOURCES;

  function toggle(id: string, on: boolean) {
    onChange(on ? [...selected, id] : selected.filter((value) => value !== id));
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={<Button type="button" variant="ghost" size="xs" className="max-w-full text-muted-foreground" />}
        disabled={disabled || documents.length === 0}
        aria-label={`Search in: ${label}. Change documents`}
      >
        <BookOpen aria-hidden="true" />
        <span className="truncate">Search in: {label}</span>
        <ChevronDown aria-hidden="true" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-80 w-72 overflow-y-auto">
        <DropdownMenuGroup>
          <DropdownMenuLabel>Ready documents</DropdownMenuLabel>
          <DropdownMenuItem onClick={() => onChange([])} disabled={selected.length === 0}>
            All documents
          </DropdownMenuItem>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuGroup>
          {documents.map((document) => {
            const checked = selected.includes(document.id);
            return (
              <DropdownMenuCheckboxItem
                key={document.id}
                checked={checked}
                disabled={!checked && full}
                closeOnClick={false}
                onCheckedChange={(on) => toggle(document.id, on)}
              >
                <span className="truncate">{document.title}</span>
              </DropdownMenuCheckboxItem>
            );
          })}
        </DropdownMenuGroup>
        {full && (
          <p className="px-2 py-1.5 text-xs text-muted-foreground">You can choose up to {MAX_SEARCH_SOURCES} documents.</p>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
