import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle } from "lucide-react";
import { useNavigate } from "react-router";

import { useAuth } from "@/components/auth/AuthContext";
import TextField from "@/components/auth/TextField";
import Notice from "@/components/shared/Notice";
import CustomerPicker from "@/components/tickets/CustomerPicker";
import { PRIORITY_LABELS } from "@/lib/ticketLabels";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import type { Customer } from "@/lib/customers.api";
import { createTicket, TICKET_PRIORITIES, type TicketPriority } from "@/lib/tickets.api";

const PRIORITY_ITEMS = TICKET_PRIORITIES.map((value) => ({ value, label: PRIORITY_LABELS[value] }));

function NewTicketForm({ workspaceId, onCancel }: { workspaceId: string; onCancel: () => void }) {
  const { session } = useAuth();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [customer, setCustomer] = useState<Customer | null>(null);
  const [subject, setSubject] = useState("");
  const [priority, setPriority] = useState<TicketPriority>("MEDIUM");
  const [errors, setErrors] = useState<{ customer?: string; subject?: string }>({});

  const createMutation = useMutation({
    mutationFn: () =>
      createTicket(session!.access_token, workspaceId, { customerId: customer!.id, subject: subject.trim(), priority }),
    onSuccess: async (ticket) => {
      await queryClient.invalidateQueries({ queryKey: ["tickets", workspaceId] });
      navigate(`/tickets/${ticket.number}`, { state: { created: true } });
    },
  });

  function submit(event: React.FormEvent) {
    event.preventDefault();
    const next = {
      customer: customer ? undefined : "Choose a customer",
      subject: !subject.trim() ? "Subject is required" : subject.trim().length > 200 ? "Subject is too long" : undefined,
    };
    setErrors(next);
    if (next.customer || next.subject) {
      document.getElementById(next.customer ? "customer-error" : "ticket-subject")?.focus();
      return;
    }
    createMutation.mutate();
  }

  return (
    <form onSubmit={submit} className="flex min-h-0 flex-1 flex-col" noValidate>
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 pb-4">
        {createMutation.isError && <Notice tone="error">{createMutation.error.message}</Notice>}
        <CustomerPicker
          workspaceId={workspaceId}
          value={customer}
          onChange={(next) => {
            setCustomer(next);
            setErrors((current) => ({ ...current, customer: undefined }));
          }}
          error={errors.customer}
        />
        <TextField
          id="ticket-subject"
          label="Subject"
          autoComplete="off"
          maxLength={200}
          placeholder="What does the customer need help with?"
          value={subject}
          onChange={(event) => setSubject(event.target.value)}
          error={errors.subject}
        />
        <div className="flex flex-col gap-2">
          <Label htmlFor="ticket-priority">Priority</Label>
          <Select items={PRIORITY_ITEMS} value={priority} onValueChange={(value) => value && setPriority(value)}>
            <SelectTrigger id="ticket-priority" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent alignItemWithTrigger={false}>
              {PRIORITY_ITEMS.map(({ value, label }) => (
                <SelectItem key={value} value={value}>{label}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>
      <div className="flex flex-col-reverse gap-2 border-t p-4 sm:flex-row sm:justify-end">
        <Button type="button" variant="outline" onClick={onCancel}>Cancel</Button>
        <Button type="submit" disabled={createMutation.isPending}>
          {createMutation.isPending && <LoaderCircle aria-hidden="true" className="animate-spin" />}
          Create ticket
        </Button>
      </div>
    </form>
  );
}

type NewTicketSheetProps = { open: boolean; onOpenChange: (open: boolean) => void; workspaceId: string };

export default function NewTicketSheet({ open, onOpenChange, workspaceId }: NewTicketSheetProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="data-[side=right]:w-full data-[side=right]:sm:max-w-md">
        <SheetHeader>
          <SheetTitle>New ticket</SheetTitle>
          <SheetDescription>Open a ticket for one of your customers.</SheetDescription>
        </SheetHeader>
        {/* Rendered only while open, so each ticket starts with an empty form. */}
        {open && <NewTicketForm workspaceId={workspaceId} onCancel={() => onOpenChange(false)} />}
      </SheetContent>
    </Sheet>
  );
}
