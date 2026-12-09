import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useAuth } from "@/components/auth/AuthContext";
import Notice from "@/components/shared/Notice";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { WorkspaceSummary } from "@/lib/fastapi.api";
import { getMemberName } from "@/lib/format";
import { canManageWorkspace } from "@/lib/roles";
import { CATEGORY_LABELS, PRIORITY_LABELS, STATUS_LABELS } from "@/lib/ticketLabels";
import {
  listAssignees,
  TICKET_CATEGORIES,
  TICKET_PRIORITIES,
  TICKET_STATUSES,
  updateTicket,
  type TicketCategory,
  type TicketChanges,
  type TicketDetail,
} from "@/lib/tickets.api";

const UNASSIGNED = "unassigned";
const NO_CATEGORY = "none";

type Option = { value: string; label: string; disabled?: boolean };

function Field({ id, label, options, value, onChange, disabled, hint }: {
  id: string;
  label: string;
  options: Option[];
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  hint?: string;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Select items={options} value={value} onValueChange={(next) => next && next !== value && onChange(next)} disabled={disabled}>
        <SelectTrigger id={id} className="w-full" aria-describedby={hint ? `${id}-hint` : undefined}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent alignItemWithTrigger={false}>
          {options.map((option) => (
            <SelectItem key={option.value} value={option.value} disabled={option.disabled}>{option.label}</SelectItem>
          ))}
        </SelectContent>
      </Select>
      {hint && <p id={`${id}-hint`} className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}

/** Status, priority, and assignee. Each change is saved straight away. */
export default function TicketControls({ workspace, ticket }: { workspace: WorkspaceSummary; ticket: TicketDetail }) {
  const { session } = useAuth();
  const queryClient = useQueryClient();
  const isManager = canManageWorkspace(workspace.role);
  const me = session?.user.id;

  const assigneesQuery = useQuery({
    queryKey: ["assignees", workspace.id],
    queryFn: () => listAssignees(session!.access_token, workspace.id),
    enabled: Boolean(session?.access_token),
    staleTime: 60_000,
  });

  const changeMutation = useMutation({
    mutationFn: (changes: TicketChanges) => updateTicket(session!.access_token, workspace.id, ticket.number, changes),
    onSuccess: async (updated) => {
      queryClient.setQueryData(["tickets", workspace.id, "detail", ticket.number], updated);
      await queryClient.invalidateQueries({ queryKey: ["tickets", workspace.id] });
    },
  });

  const lockedClosed = ticket.status === "CLOSED" && !isManager;
  const current = ticket.assignee?.id ?? UNASSIGNED;
  const staff = assigneesQuery.data ?? [];
  const personOption = (id: string, label: string, disabled = false): Option => ({ value: id, label, disabled });

  // Agents may only take a ticket or let go of their own; the server enforces this too.
  const assigneeOptions: Option[] = isManager
    ? [personOption(UNASSIGNED, "Unassigned"), ...staff.map((p) => personOption(p.id, p.id === me ? `${getMemberName({ full_name: p.name, email: p.email })} (you)` : getMemberName({ full_name: p.name, email: p.email })))]
    : [
        personOption(UNASSIGNED, "Unassigned", current !== UNASSIGNED && current !== me),
        personOption(me ?? "", "Me"),
        ...(ticket.assignee && ticket.assignee.id !== me
          ? [personOption(ticket.assignee.id, getMemberName({ full_name: ticket.assignee.name, email: ticket.assignee.email }), true)]
          : []),
      ];
  if (current !== UNASSIGNED && !assigneeOptions.some((option) => option.value === current) && ticket.assignee) {
    assigneeOptions.push(personOption(current, getMemberName({ full_name: ticket.assignee.name, email: ticket.assignee.email }), true));
  }

  return (
    <div className="space-y-4">
      <Field
        id="ticket-status"
        label="Status"
        value={ticket.status}
        options={TICKET_STATUSES.map((value) => ({ value, label: STATUS_LABELS[value] }))}
        onChange={(value) => changeMutation.mutate({ status: value as TicketDetail["status"] })}
        disabled={lockedClosed || changeMutation.isPending}
        hint={lockedClosed ? "Only owners and admins can reopen a closed ticket." : undefined}
      />
      <Field
        id="ticket-priority-edit"
        label="Priority"
        value={ticket.priority}
        options={[...TICKET_PRIORITIES].reverse().map((value) => ({ value, label: PRIORITY_LABELS[value] }))}
        onChange={(value) => changeMutation.mutate({ priority: value as TicketDetail["priority"] })}
        disabled={changeMutation.isPending}
      />
      <Field
        id="ticket-category"
        label="Category"
        value={ticket.category ?? NO_CATEGORY}
        options={[
          { value: NO_CATEGORY, label: "Not set" },
          ...TICKET_CATEGORIES.map((value) => ({ value, label: CATEGORY_LABELS[value] })),
        ]}
        onChange={(value) => changeMutation.mutate({ category: value === NO_CATEGORY ? null : (value as TicketCategory) })}
        disabled={changeMutation.isPending}
      />
      <Field
        id="ticket-assignee"
        label="Assignee"
        value={current}
        options={assigneeOptions}
        onChange={(value) => changeMutation.mutate({ assignee_id: value === UNASSIGNED ? null : value })}
        disabled={changeMutation.isPending || (isManager && assigneesQuery.isPending)}
        hint={isManager ? undefined : "Agents can take a ticket or release their own."}
      />
      {changeMutation.isError && <Notice tone="error">{changeMutation.error.message}</Notice>}
      {changeMutation.isSuccess && <p role="status" className="sr-only">Ticket updated.</p>}
    </div>
  );
}
