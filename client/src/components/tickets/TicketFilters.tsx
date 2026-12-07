import SearchInput from "@/components/shared/SearchInput";
import { PRIORITY_LABELS, STATUS_LABELS } from "@/lib/ticketLabels";
import type { useTicketListParams } from "@/components/tickets/useTicketListParams";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { TICKET_PRIORITIES, TICKET_STATUSES } from "@/lib/tickets.api";

type Option = { value: string; label: string };

const STATUS_OPTIONS: Option[] = [
  { value: "all", label: "All statuses" },
  { value: "active", label: "Active" },
  ...TICKET_STATUSES.map((value) => ({ value, label: STATUS_LABELS[value] })),
];
const PRIORITY_OPTIONS: Option[] = [
  { value: "all", label: "All priorities" },
  ...[...TICKET_PRIORITIES].reverse().map((value) => ({ value, label: PRIORITY_LABELS[value] })),
];
const ASSIGNEE_OPTIONS: Option[] = [
  { value: "all", label: "Anyone" },
  { value: "me", label: "Assigned to me" },
  { value: "unassigned", label: "Unassigned" },
];
const SORT_OPTIONS: Option[] = [
  { value: "-updated_at", label: "Recently updated" },
  { value: "-created_at", label: "Newest first" },
  { value: "created_at", label: "Oldest first" },
  { value: "priority", label: "Priority" },
];

function FilterSelect({ label, options, value, onChange }: {
  label: string;
  options: Option[];
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <Select items={options} value={value} onValueChange={(next) => next && onChange(next)}>
      <SelectTrigger aria-label={label} className="w-full">
        <SelectValue />
      </SelectTrigger>
      <SelectContent alignItemWithTrigger={false}>
        {options.map((option) => (
          <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

export default function TicketFilters({ params }: { params: ReturnType<typeof useTicketListParams> }) {
  const { q, status, priority, assignee, sort, update, setQuery } = params;

  return (
    <div className="space-y-3">
      <SearchInput
        value={q}
        onChange={setQuery}
        label="Search tickets"
        placeholder="Search by number, subject, or customer"
      />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <FilterSelect label="Filter by status" options={STATUS_OPTIONS} value={status} onChange={(v) => update({ status: v })} />
        <FilterSelect label="Filter by priority" options={PRIORITY_OPTIONS} value={priority} onChange={(v) => update({ priority: v })} />
        <FilterSelect label="Filter by assignee" options={ASSIGNEE_OPTIONS} value={assignee} onChange={(v) => update({ assignee: v })} />
        <FilterSelect label="Sort tickets" options={SORT_OPTIONS} value={sort} onChange={(v) => update({ sort: v })} />
      </div>
    </div>
  );
}
