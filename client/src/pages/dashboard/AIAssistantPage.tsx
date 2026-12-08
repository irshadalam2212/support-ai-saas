import { Lock } from "lucide-react";
import { Link } from "react-router";

import Assistant from "@/components/assistant/Assistant";
import EmptyState from "@/components/shared/EmptyState";
import { buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useWorkspace } from "@/components/workspace/WorkspaceContext";
import { isStaff } from "@/lib/roles";

export default function AIAssistantPage() {
  const { activeWorkspace } = useWorkspace();
  if (!activeWorkspace) return null;

  if (!isStaff(activeWorkspace.role)) {
    return (
      <Card className="mx-auto max-w-xl">
        <EmptyState
          headingLevel="h1"
          icon={Lock}
          title="AI assistant"
          description="Only the support team can use the AI assistant."
          action={<Link to="/overview" className={buttonVariants({ variant: "outline" })}>Back to overview</Link>}
        />
      </Card>
    );
  }
  // Keyed so a conversation never carries over to another workspace.
  return <Assistant key={activeWorkspace.id} workspace={activeWorkspace} />;
}
