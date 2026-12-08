import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

/**
 * Shows an answer with light formatting: paragraphs, "-" / "1." lists, **bold**, `code`,
 * and [n] citations as buttons. Everything is built as React elements, never as HTML,
 * so text from a model or a document cannot add markup to the page.
 */

const INLINE = /(`[^`\n]+`|\*\*[^*\n]+\*\*|\[\d{1,2}\])/g;
const BULLET = /^\s*[-*•]\s+/;
const NUMBERED = /^\s*\d{1,2}[.)]\s+/;

type AnswerTextProps = {
  text: string;
  /** Citations shown as buttons; others stay plain text. */
  sourceCount: number;
  onCite?: (rank: number) => void;
};

function inline(text: string, sourceCount: number, onCite?: (rank: number) => void): ReactNode[] {
  return text.split(INLINE).map((part, index) => {
    if (!part) return null;
    if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) {
      return <code key={index} className="rounded bg-muted px-1 py-0.5 font-mono text-[0.85em] break-all">{part.slice(1, -1)}</code>;
    }
    if (part.startsWith("**") && part.endsWith("**")) {
      return <strong key={index} className="font-semibold">{part.slice(2, -2)}</strong>;
    }
    const citation = /^\[(\d{1,2})\]$/.exec(part);
    if (citation) {
      const rank = Number(citation[1]);
      if (rank >= 1 && rank <= sourceCount && onCite) {
        return (
          <button
            key={index}
            type="button"
            onClick={() => onCite(rank)}
            aria-label={`Source ${rank}`}
            className="mx-0.5 inline-flex h-5 min-w-5 -translate-y-px items-center justify-center rounded-md bg-primary/10 px-1 align-middle text-[0.7rem] font-semibold text-primary transition-colors hover:bg-primary/20 focus-visible:ring-3 focus-visible:ring-ring/40 focus-visible:outline-none"
          >
            {rank}
          </button>
        );
      }
    }
    return part;
  });
}

type Block = { kind: "p"; lines: string[] } | { kind: "ul" | "ol"; items: string[] };

function blocks(text: string): Block[] {
  const result: Block[] = [];
  for (const line of text.split("\n")) {
    const last = result.at(-1);
    if (!line.trim()) {
      if (last) result.push({ kind: "p", lines: [] });
      continue;
    }
    const kind = BULLET.test(line) ? "ul" : NUMBERED.test(line) ? "ol" : null;
    if (kind) {
      const item = line.replace(kind === "ul" ? BULLET : NUMBERED, "");
      if (last?.kind === kind) last.items.push(item);
      else result.push({ kind, items: [item] });
    } else if (last?.kind === "p") {
      last.lines.push(line.trim());
    } else {
      result.push({ kind: "p", lines: [line.trim()] });
    }
  }
  return result.filter((block) => (block.kind === "p" ? block.lines.length > 0 : block.items.length > 0));
}

export default function AnswerText({ text, sourceCount, onCite }: AnswerTextProps) {
  return (
    <div className="space-y-2.5 text-sm leading-6 break-words">
      {blocks(text).map((block, index) => {
        if (block.kind === "p") return <p key={index}>{inline(block.lines.join(" "), sourceCount, onCite)}</p>;
        const List = block.kind;
        return (
          <List key={index} className={cn("space-y-1 pl-5", List === "ul" ? "list-disc" : "list-decimal")}>
            {block.items.map((item, itemIndex) => <li key={itemIndex}>{inline(item, sourceCount, onCite)}</li>)}
          </List>
        );
      })}
    </div>
  );
}
