import type { ReactNode } from "react";
import { Lock } from "lucide-react";
import { Link } from "react-router";

import EmptyState from "@/components/shared/EmptyState";
import { buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useWorkspace } from "@/components/workspace/WorkspaceContext";
import type { WorkspaceSummary } from "@/lib/fastapi.api";
import { isStaff } from "@/lib/roles";

/** Shows its content only to owners, admins, and agents. The API enforces the same rule. */
export default function StaffOnly({ title, children }: { title: string; children: (workspace: WorkspaceSummary) => ReactNode }) {
  const { activeWorkspace } = useWorkspace();
  if (!activeWorkspace) return null;

  if (!isStaff(activeWorkspace.role)) {
    return (
      <Card className="mx-auto max-w-xl">
        <EmptyState
          headingLevel="h1"
          icon={Lock}
          title={title}
          description="Only the support team can view this."
          action={<Link to="/overview" className={buttonVariants({ variant: "outline" })}>Back to overview</Link>}
        />
      </Card>
    );
  }
  return children(activeWorkspace);
}
