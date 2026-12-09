import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChartNoAxesCombined } from "lucide-react";

import { BarList, DailyBars, Stat } from "@/components/analytics/charts";
import { useAuth } from "@/components/auth/AuthContext";
import EmptyState from "@/components/shared/EmptyState";
import ErrorState from "@/components/shared/ErrorState";
import LoadingState from "@/components/shared/LoadingState";
import PageHeader from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useWorkspace } from "@/components/workspace/WorkspaceContext";
import { getAnalytics, PERIODS, type Analytics, type Period } from "@/lib/analytics.api";
import { getMemberName } from "@/lib/format";
import { isStaff } from "@/lib/roles";
import { CATEGORY_LABELS, PRIORITY_LABELS, STATUS_LABELS } from "@/lib/ticketLabels";
import { TICKET_CATEGORIES, TICKET_PRIORITIES, TICKET_STATUSES } from "@/lib/tickets.api";

const OUTCOME_LABELS: Record<string, string> = {
  ANSWERED: "Answered and checked",
  CLARIFY: "Asked a question back",
  NOT_FOUND: "Nothing found",
  UNVERIFIED: "Failed the check",
  TICKET_STATUS: "Ticket status",
  HANDOVER: "Wanted a person",
  CHAT: "Greeting or thanks",
};

function hours(value: number | null) {
  if (value === null) return "—";
  return value < 1 ? `${Math.round(value * 60)} min` : `${value} h`;
}

function Section({ title, description, children }: { title: string; description?: string; children: React.ReactNode }) {
  return (
    <Card>
      <div className="border-b px-5 py-4">
        <h2 className="font-semibold">{title}</h2>
        {description && <p className="mt-0.5 text-sm text-muted-foreground">{description}</p>}
      </div>
      <div className="p-5">{children}</div>
    </Card>
  );
}

function TicketSection({ data }: { data: Analytics }) {
  const { tickets, agents } = data;
  return (
    <>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <Stat label="Tickets opened" value={tickets.created} />
        <Stat label="Resolved" value={tickets.resolved} />
        <Stat label="Open now" value={tickets.open_now} note="All open tickets, whenever opened" />
        <Stat label="First reply" value={hours(tickets.avg_first_response_hours)} note={`Average, ${tickets.answered} answered`} />
        <Stat label="Time to resolve" value={hours(tickets.avg_resolution_hours)} note="Average, tickets resolved" />
      </div>

      <Section title="Tickets per day" description="Opened and resolved each day (UTC).">
        <DailyBars
          caption="Tickets opened and resolved per day"
          points={tickets.daily}
          series={[
            { key: "created", label: "Opened", className: "bg-primary", fill: "fill-primary" },
            { key: "resolved", label: "Resolved", className: "bg-success", fill: "fill-success" },
          ]}
        />
      </Section>

      <div className="grid gap-6 lg:grid-cols-3">
        <Section title="Status now">
          <BarList rows={TICKET_STATUSES.map((s) => ({ label: STATUS_LABELS[s], value: tickets.by_status[s] }))} />
        </Section>
        <Section title="Priority" description="Of tickets opened in the period.">
          <BarList rows={[...TICKET_PRIORITIES].reverse().map((p) => ({ label: PRIORITY_LABELS[p], value: tickets.by_priority[p] }))} />
        </Section>
        <Section title="Category" description="Of tickets opened in the period.">
          <BarList
            rows={[
              ...TICKET_CATEGORIES.map((c) => ({ label: CATEGORY_LABELS[c], value: tickets.by_category[c] })),
              { label: "Not set", value: tickets.uncategorised },
            ]}
          />
        </Section>
      </div>

      <Section title="Team workload" description="Tickets assigned to each person: open now, and resolved in the period.">
        {agents.length === 0 ? (
          <p className="text-sm text-muted-foreground">No tickets are assigned yet.</p>
        ) : (
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-muted-foreground">
                <th scope="col" className="pb-2 font-medium">Person</th>
                <th scope="col" className="pb-2 text-right font-medium">Open</th>
                <th scope="col" className="pb-2 text-right font-medium">Resolved</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {agents.map((a) => (
                <tr key={a.user_id}>
                  <th scope="row" className="py-2 text-left font-normal">{getMemberName({ full_name: a.name, email: a.email })}</th>
                  <td className="py-2 text-right tabular-nums">{a.open}</td>
                  <td className="py-2 text-right tabular-nums">{a.resolved}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>
    </>
  );
}

function AISection({ ai }: { ai: NonNullable<Analytics["ai"]> }) {
  const outcomes = (audience: "STAFF" | "CUSTOMER") =>
    ai.outcomes.filter((o) => o.audience === audience).map((o) => ({ label: OUTCOME_LABELS[o.outcome] ?? o.outcome, value: o.count }));
  const rated = (audience: "STAFF" | "CUSTOMER", rating: "UP" | "DOWN") =>
    ai.feedback.find((f) => f.audience === audience && f.rating === rating)?.count ?? 0;
  const tokens = ai.input_tokens + ai.output_tokens;
  return (
    <>
      <h2 className="pt-2 text-lg font-semibold">AI assistant</h2>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Team questions" value={ai.questions_staff} />
        <Stat label="Customer questions" value={ai.questions_customer} />
        <Stat label="Handed to the team" value={ai.handovers} note="Customer conversations that became tickets" />
        <Stat label="Tokens used" value={tokens.toLocaleString()} note={`${ai.model_calls} model calls`} />
      </div>
      <Section title="Questions per day">
        <DailyBars
          caption="Questions asked of the AI assistant per day"
          points={ai.daily}
          series={[
            { key: "staff", label: "Team", className: "bg-primary", fill: "fill-primary" },
            { key: "customer", label: "Customers", className: "bg-chart-2", fill: "fill-chart-2" },
          ]}
        />
      </Section>
      <div className="grid gap-6 lg:grid-cols-2">
        <Section title="How customers' questions ended">
          {outcomes("CUSTOMER").length ? <BarList rows={outcomes("CUSTOMER")} /> : <p className="text-sm text-muted-foreground">No customer questions in this period.</p>}
        </Section>
        <Section title="How the team's questions ended">
          {outcomes("STAFF").length ? <BarList rows={outcomes("STAFF")} /> : <p className="text-sm text-muted-foreground">No team questions in this period.</p>}
        </Section>
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <Section title="Answer ratings" description="Thumbs up and down on answers.">
          <BarList
            rows={[
              { label: "Customers: helpful", value: rated("CUSTOMER", "UP") },
              { label: "Customers: not helpful", value: rated("CUSTOMER", "DOWN") },
              { label: "Team: helpful", value: rated("STAFF", "UP") },
              { label: "Team: not helpful", value: rated("STAFF", "DOWN") },
            ]}
          />
        </Section>
        <Section title="Ticket tools" description="Used by the team on tickets.">
          <BarList
            rows={[
              { label: "Summaries", value: ai.summaries },
              { label: "Suggested replies", value: ai.reply_suggestions },
              { label: "Priority and category", value: ai.classifications },
            ]}
          />
        </Section>
      </div>
    </>
  );
}

/** Ticket volume, response times and workload for the team, and AI usage for owners and admins. */
export default function AnalyticsPage() {
  const { session } = useAuth();
  const { activeWorkspace } = useWorkspace();
  const [days, setDays] = useState<Period>(30);
  const query = useQuery({
    queryKey: ["analytics", activeWorkspace?.id, days],
    queryFn: () => getAnalytics(session!.access_token, activeWorkspace!.id, days),
    enabled: Boolean(session?.access_token && activeWorkspace && isStaff(activeWorkspace.role)),
  });
  if (!activeWorkspace) return null;

  if (!isStaff(activeWorkspace.role)) {
    return (
      <Card className="mx-auto max-w-xl">
        <EmptyState headingLevel="h1" icon={ChartNoAxesCombined} title="Analytics is for the support team" description="Owners, admins and agents can see ticket and AI numbers here." />
      </Card>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Analytics"
        description="Ticket volume, response and resolution times, workload, and how the AI assistant is used."
        actions={
          <div role="group" aria-label="Period" className="inline-flex rounded-lg border bg-background p-0.5">
            {PERIODS.map((period) => (
              <Button key={period} size="sm" variant={days === period ? "secondary" : "ghost"} aria-pressed={days === period} onClick={() => setDays(period)}>
                {period} days
              </Button>
            ))}
          </div>
        }
      />
      {query.isPending ? (
        <LoadingState label="Loading analytics" rows={4} />
      ) : query.isError ? (
        <Card>
          <ErrorState title="Couldn't load analytics" message={query.error.message} onRetry={() => void query.refetch()} retrying={query.isFetching} />
        </Card>
      ) : (
        <>
          <TicketSection data={query.data} />
          {query.data.ai && <AISection ai={query.data.ai} />}
        </>
      )}
    </div>
  );
}
