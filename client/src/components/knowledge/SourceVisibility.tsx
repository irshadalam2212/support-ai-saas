import { Lock, Users } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Switch } from "@/components/ui/switch";
import type { SourceVisibility } from "@/lib/knowledge.api";

/** Shows who can get answers from a document. The icon and word carry the meaning as well as the colour. */
export function SourceVisibilityBadge({ visibility }: { visibility: SourceVisibility }) {
  return visibility === "CUSTOMERS" ? (
    <Badge variant="accent">
      <Users aria-hidden="true" />
      Customers
    </Badge>
  ) : (
    <Badge variant="secondary">
      <Lock aria-hidden="true" />
      Staff only
    </Badge>
  );
}

type VisibilitySwitchProps = {
  id: string;
  visibility: SourceVisibility;
  onChange: (visibility: SourceVisibility) => void;
  disabled?: boolean;
};

/** Lets owners and admins choose whether customers may get answers from a document. */
export function VisibilitySwitch({ id, visibility, onChange, disabled }: VisibilitySwitchProps) {
  return (
    <div className="flex items-start justify-between gap-4 rounded-lg border p-3">
      <div className="min-w-0 space-y-0.5">
        <label htmlFor={id} className="text-sm font-medium">Customers can get answers from this document</label>
        <p id={`${id}-hint`} className="text-xs leading-5 text-muted-foreground">
          {visibility === "CUSTOMERS"
            ? "Customers asking for help may see answers and quotes from it."
            : "Only your team's assistant uses it. Keep internal notes and private details staff only."}
        </p>
      </div>
      <Switch
        id={id}
        className="mt-0.5"
        aria-describedby={`${id}-hint`}
        checked={visibility === "CUSTOMERS"}
        disabled={disabled}
        onCheckedChange={(checked) => onChange(checked ? "CUSTOMERS" : "INTERNAL")}
      />
    </div>
  );
}
