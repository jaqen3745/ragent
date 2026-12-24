import { useId } from "react";
import { Info } from "lucide-react";

import { Input } from "@/components/ui/input";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import type { BudgetFieldSchema } from "@/services/knowledgeService";

interface BudgetInputsProps {
  fields: BudgetFieldSchema[];
  /** 空着就用默认值 */
  values: Record<string, string>;
  errors?: Record<string, string>;
  disabled?: boolean;
  onChange: (values: Record<string, string>) => void;
}

/** 分块参数，文档弹窗和数据通道共用 */
export function BudgetInputs({ fields, values, errors = {}, disabled, onChange }: BudgetInputsProps) {
  return (
    <div className={cn("grid gap-4", fields.length % 3 === 0 ? "md:grid-cols-3" : "md:grid-cols-2")}>
      {fields.map((field) => (
        <BudgetInput
          key={field.key}
          field={field}
          value={values[field.key] ?? ""}
          error={errors[field.key]}
          disabled={disabled}
          onChange={(value) => onChange({ ...values, [field.key]: value })}
        />
      ))}
    </div>
  );
}

function BudgetInput({ field, value, error, disabled, onChange }: {
  field: BudgetFieldSchema;
  value: string;
  error?: string;
  disabled?: boolean;
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-1">
        <label htmlFor={id} className="text-sm font-medium">{field.label}</label>
        {field.detail ? (
          <TooltipProvider delayDuration={200}>
            <Tooltip>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  tabIndex={-1}
                  aria-label={`${field.label}说明`}
                  className="text-muted-foreground/50 transition-colors hover:text-foreground"
                >
                  <Info className="h-3.5 w-3.5" />
                </button>
              </TooltipTrigger>
              <TooltipContent side="top" className="max-w-64">
                <p className="leading-relaxed">{field.detail}</p>
              </TooltipContent>
            </Tooltip>
          </TooltipProvider>
        ) : null}
        <span className="ml-auto whitespace-nowrap text-xs tabular-nums text-muted-foreground/60">
          建议 {field.recommendedMin} ~ {field.recommendedMax}
        </span>
      </div>
      <Input
        id={id}
        type="number"
        min={field.min}
        max={field.max}
        placeholder={`默认 ${field.defaultValue}`}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
      />
      {field.hint ? <p className="text-xs text-muted-foreground">{field.hint}</p> : null}
      {error ? <p className="text-xs font-medium text-destructive">{error}</p> : null}
    </div>
  );
}
