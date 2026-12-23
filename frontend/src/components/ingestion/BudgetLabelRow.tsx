import type { ReactNode } from "react";
import { Info } from "lucide-react";

import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import type { BudgetFieldSchema } from "@/services/knowledgeService";

/**
 * 预算字段的标签行：字段名 + 悬浮详解 + 建议区间
 *
 * 四个字段并排，长说明各占三行就是一堵墙，"调大调小会怎样"因此收进悬浮层；区间不另写一句话，
 * 直接排在标签右侧。展示的是建议值而非合法值——1 或 8192 合法但没人该这么填，摆出来只会误导，
 * 真正越界仍由后端 ChunkBudget 构造期拦下。标签本体由调用方传入：上传弹窗要 FormLabel
 * 关联输入框与错误态，详情弹窗只需一段静态文字
 */
export const BudgetLabelRow = ({ field, children }: { field: BudgetFieldSchema; children: ReactNode }) => (
  <div className="flex items-center gap-1">
    {children}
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
);
