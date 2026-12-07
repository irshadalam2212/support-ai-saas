import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { useAuth } from "@/components/auth/AuthContext";
import SearchInput from "@/components/shared/SearchInput";
import UserAvatar from "@/components/shared/UserAvatar";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { listCustomers, type Customer } from "@/lib/customers.api";
import { cn } from "@/lib/utils";

const RESULTS = 6;

type CustomerPickerProps = {
  workspaceId: string;
  value: Customer | null;
  onChange: (customer: Customer | null) => void;
  error?: string;
};

/** Search the workspace's customers and choose one. */
export default function CustomerPicker({ workspaceId, value, onChange, error }: CustomerPickerProps) {
  const { session } = useAuth();
  const [q, setQ] = useState("");
  const customersQuery = useQuery({
    queryKey: ["customers", workspaceId, { q, sort: "name", page: 1, pageSize: RESULTS }],
    queryFn: () => listCustomers(session!.access_token, workspaceId, { q, sort: "name", page: 1, pageSize: RESULTS }),
    enabled: Boolean(session?.access_token) && value === null,
  });

  return (
    <fieldset className="space-y-2" aria-describedby={error ? "customer-error" : undefined}>
      <legend className="mb-2 text-sm font-medium">Customer</legend>

      {value ? (
        <div className="flex items-center gap-3 rounded-lg border p-3">
          <UserAvatar name={value.name} />
          <div className="min-w-0 flex-1">
            <p className="truncate font-medium">{value.name}</p>
            <p className="truncate text-xs text-muted-foreground">{value.email}</p>
          </div>
          <Button type="button" variant="outline" size="sm" onClick={() => onChange(null)}>Change</Button>
        </div>
      ) : (
        <>
          <SearchInput value={q} onChange={setQ} label="Find a customer" placeholder="Search name, email, or company" />
          <div className={cn("rounded-lg border", error && "border-destructive")}>
            {customersQuery.isPending ? (
              <div role="status" className="space-y-2 p-3">
                <span className="sr-only">Loading customers</span>
                <Skeleton className="h-9" />
                <Skeleton className="h-9 w-2/3" />
              </div>
            ) : customersQuery.isError ? (
              <p className="p-3 text-sm text-destructive">{customersQuery.error.message}</p>
            ) : customersQuery.data.total === 0 ? (
              <p className="p-3 text-sm text-muted-foreground">
                {q.trim() ? "No customers match. " : "There are no customers yet. "}
                <Link to="/customers" className="font-medium text-primary hover:underline">Add a customer</Link>
              </p>
            ) : (
              <ul className="divide-y">
                {customersQuery.data.items.map((customer) => (
                  <li key={customer.id}>
                    <button
                      type="button"
                      onClick={() => onChange(customer)}
                      className="flex w-full items-center gap-3 px-3 py-2 text-left hover:bg-muted/50 focus-visible:-outline-offset-2 pointer-coarse:py-3"
                    >
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-medium">{customer.name}</span>
                        <span className="block truncate text-xs text-muted-foreground">{customer.email}</span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
          {customersQuery.data && customersQuery.data.total > RESULTS && (
            <p className="text-xs text-muted-foreground">Showing {RESULTS} of {customersQuery.data.total}. Search to narrow down.</p>
          )}
        </>
      )}
      {error && <p id="customer-error" className="text-xs text-destructive">{error}</p>}
    </fieldset>
  );
}
