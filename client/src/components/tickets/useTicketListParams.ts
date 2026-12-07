import { useCallback } from "react";
import { useSearchParams } from "react-router";

import {
  TICKET_PRIORITIES,
  TICKET_STATUSES,
  type TicketListQuery,
  type TicketPriority,
  type TicketSort,
  type TicketStatus,
} from "@/lib/tickets.api";

export type StatusFilter = "all" | "active" | TicketStatus;
export type PriorityFilter = "all" | TicketPriority;
export type AssigneeFilter = "all" | "me" | "unassigned";

const ACTIVE: TicketStatus[] = ["OPEN", "IN_PROGRESS", "WAITING_FOR_CUSTOMER"];
const SORTS: TicketSort[] = ["-updated_at", "-created_at", "created_at", "priority"];
const DEFAULTS: Record<string, string> = { status: "all", priority: "all", assignee: "all", sort: "-updated_at", page: "1", q: "" };

function pick<T extends string>(value: string | null, allowed: readonly T[], fallback: T): T {
  return allowed.find((option) => option === value) ?? fallback;
}

/** Filters, sort, and page live in the address, so they survive reloads and can be shared. */
export function useTicketListParams() {
  const [searchParams, setSearchParams] = useSearchParams();
  const status = pick<StatusFilter>(searchParams.get("status"), ["all", "active", ...TICKET_STATUSES], "all");
  const priority = pick<PriorityFilter>(searchParams.get("priority"), ["all", ...TICKET_PRIORITIES], "all");
  const assignee = pick<AssigneeFilter>(searchParams.get("assignee"), ["all", "me", "unassigned"], "all");
  const sort = pick(searchParams.get("sort"), SORTS, "-updated_at");
  const q = (searchParams.get("q") ?? "").slice(0, 200);
  const requested = Number(searchParams.get("page"));
  const page = Number.isInteger(requested) && requested > 0 ? Math.min(requested, 100_000) : 1;

  const update = useCallback(
    (changes: Partial<Record<"q" | "status" | "priority" | "assignee" | "sort" | "page", string | number>>) => {
      setSearchParams(
        () => {
          // React Router passes a possibly outdated copy, which would undo a change made
          // while a delayed search update was waiting. The address bar is always current.
          const next = new URLSearchParams(window.location.search);
          // Any change other than the page starts again from the first page.
          if (!("page" in changes)) next.delete("page");
          for (const [key, value] of Object.entries(changes)) {
            if (String(value) === DEFAULTS[key]) next.delete(key);
            else next.set(key, String(value));
          }
          return next;
        },
        { replace: true },
      );
    },
    [setSearchParams],
  );

  const setQuery = useCallback((value: string) => update({ q: value }), [update]);
  const filtered = status !== "all" || priority !== "all" || assignee !== "all" || q.trim() !== "";

  const query: Omit<TicketListQuery, "pageSize"> = {
    q,
    statuses: status === "all" ? [] : status === "active" ? ACTIVE : [status],
    priority: priority === "all" ? null : priority,
    assignee: assignee === "all" ? null : assignee,
    sort,
    page,
  };

  return { status, priority, assignee, sort, q, page, query, filtered, update, setQuery };
}
