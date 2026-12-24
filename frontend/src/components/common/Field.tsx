import { cloneElement, isValidElement, useId, type ReactNode } from "react";

import { cn } from "@/lib/utils";

/** 表单的一项：标题在上，输入框在下，再往下是说明和错误。点标题会选中输入框 */
export function Field({ label, hint, error, className, children }: {
  label: ReactNode;
  hint?: ReactNode;
  error?: string;
  className?: string;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <div className={cn("space-y-2", className)}>
      <label htmlFor={id} className="block text-sm font-medium">{label}</label>
      {isValidElement<{ id?: string }>(children) ? cloneElement(children, { id }) : children}
      {hint ? <p className="text-sm text-muted-foreground">{hint}</p> : null}
      {error ? <p className="text-sm font-medium text-destructive">{error}</p> : null}
    </div>
  );
}
