import { CircleAlert, CircleCheck, Clock, LoaderCircle, type LucideIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { SourceStatus } from "@/lib/knowledge.api";
import { cn } from "@/lib/utils";

const STYLES: Record<SourceStatus, { label: string; variant: "secondary" | "info" | "success" | "destructive"; icon: LucideIcon }> = {
  PENDING: { label: "Pending", variant: "secondary", icon: Clock },
  PROCESSING: { label: "Processing", variant: "info", icon: LoaderCircle },
  READY: { label: "Ready", variant: "success", icon: CircleCheck },
  FAILED: { label: "Failed", variant: "destructive", icon: CircleAlert },
};

/** The icon and word carry the meaning as well as the colour. */
export default function SourceStatusBadge({ status }: { status: SourceStatus }) {
  const { label, variant, icon: Icon } = STYLES[status];
  return (
    <Badge variant={variant}>
      <Icon aria-hidden="true" className={cn(status === "PROCESSING" && "animate-spin")} />
      {label}
    </Badge>
  );
}
