import { Lock } from "lucide-react";
import { Link } from "react-router";

import KnowledgeBase from "@/components/knowledge/KnowledgeBase";
import EmptyState from "@/components/shared/EmptyState";
import { buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useWorkspace } from "@/components/workspace/WorkspaceContext";
import { isStaff } from "@/lib/roles";

export default function KnowledgeBasePage() {
  const { activeWorkspace } = useWorkspace();
  if (!activeWorkspace) return null;

  if (!isStaff(activeWorkspace.role)) {
    return (
      <Card className="mx-auto max-w-xl">
        <EmptyState
          headingLevel="h1"
          icon={Lock}
          title="Knowledge base"
          description="Only the support team can view the knowledge base."
          action={<Link to="/overview" className={buttonVariants({ variant: "outline" })}>Back to overview</Link>}
        />
      </Card>
    );
  }
  // Keyed so open panels and messages never carry over to another workspace.
  return <KnowledgeBase key={activeWorkspace.id} workspace={activeWorkspace} />;
}
