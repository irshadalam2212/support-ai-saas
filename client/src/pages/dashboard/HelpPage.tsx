import { Bot } from "lucide-react";
import { Link } from "react-router";

import HelpChat from "@/components/help/HelpChat";
import EmptyState from "@/components/shared/EmptyState";
import { buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useWorkspace } from "@/components/workspace/WorkspaceContext";
import { isStaff } from "@/lib/roles";

/** Customers ask the help assistant here. The support team uses the AI assistant instead. */
export default function HelpPage() {
  const { activeWorkspace } = useWorkspace();
  if (!activeWorkspace) return null;

  if (isStaff(activeWorkspace.role)) {
    return (
      <Card className="mx-auto max-w-xl">
        <EmptyState
          headingLevel="h1"
          icon={Bot}
          title="Get help is for customers"
          description="Customers ask questions here and get answers from documents shared with them. Your team uses the AI assistant, which can also search staff-only documents."
          action={<Link to="/assistant" className={buttonVariants({ variant: "outline" })}>Open the AI assistant</Link>}
        />
      </Card>
    );
  }
  // Keyed so a conversation never carries over to another workspace.
  return <HelpChat key={activeWorkspace.id} workspace={activeWorkspace} />;
}
