import { useState } from "react";

import { cn } from "@/lib/utils";
import type { IngestionStep, KnowledgeDocumentChunkLog } from "@/services/knowledgeService";

const STEP_LABELS: Record<string, string> = {
  parse: "解析",
  enhance: "全文加工",
  chunk: "分块",
  enrich: "分块加工",
  embed: "向量化",
  persist: "写库"
};

const STATUS_STYLES: Record<string, { label: string; dot: string }> = {
  success: { label: "完成", dot: "bg-emerald-500" },
  failed: { label: "失败", dot: "bg-red-500" },
  skipped: { label: "跳过", dot: "bg-slate-300" }
};

const SAMPLE_LABELS: Record<string, string> = {
  keywords: "关键词",
  summary: "摘要",
  questions: "问题",
  metadata: "元数据"
};

const formatDuration = (ms?: number | null) => {
  if (ms === null || ms === undefined) return "-";
  return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(2)}s`;
};

const formatSample = (value: unknown) => {
  if (Array.isArray(value)) return value.join("、");
  return typeof value === "string" ? value : JSON.stringify(value);
};

/** 早期的日志只有几个耗时，也按同样的样子列出来 */
const stepsOf = (log: KnowledgeDocumentChunkLog): IngestionStep[] => {
  if (log.steps?.length) return log.steps;
  const durations: Array<[string, number | null | undefined]> = [
    ["parse", log.extractDuration],
    ["chunk", log.chunkDuration],
    ["embed", log.embedDuration],
    ["persist", log.persistDuration]
  ];
  return durations.flatMap(([name, durationMs]) =>
    durationMs ? [{ name, status: "success" as const, durationMs, message: "" }] : []
  );
};

const StepRow = ({ step }: { step: IngestionStep }) => {
  const [open, setOpen] = useState(false);
  const status = STATUS_STYLES[step.status] ?? STATUS_STYLES.success;
  return (
    <li className="px-4 py-3">
      <div className="flex items-start gap-3">
        <span className={cn("mt-1.5 h-2 w-2 shrink-0 rounded-full", status.dot)} />
        <span className="w-16 shrink-0 text-sm font-medium">{STEP_LABELS[step.name] ?? step.name}</span>
        <span className={cn("min-w-0 flex-1 break-words text-sm", step.status === "failed" ? "text-red-600" : "text-muted-foreground")}>
          {step.message || status.label}
          {step.sample ? (
            <button type="button" className="ml-2 text-blue-600 hover:underline" onClick={() => setOpen((v) => !v)}>
              {open ? "收起" : "看第一块的结果"}
            </button>
          ) : null}
        </span>
        <span className="shrink-0 text-sm tabular-nums">{step.status === "skipped" ? "跳过" : formatDuration(step.durationMs)}</span>
      </div>
      {open && step.sample ? (
        <dl className="ml-[92px] mt-2 space-y-1 rounded-lg bg-slate-50 p-3 text-sm">
          {Object.entries(step.sample).map(([key, value]) => (
            <div key={key} className="flex gap-2">
              <dt className="w-12 shrink-0 text-muted-foreground">{SAMPLE_LABELS[key] ?? key}</dt>
              <dd className="min-w-0 break-words">{formatSample(value)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </li>
  );
};

/** 一次入库每一步做了什么、花了多久 */
export function IngestionSteps({ log }: { log: KnowledgeDocumentChunkLog }) {
  const steps = stepsOf(log);
  return (
    <div className="rounded-lg border">
      {steps.length > 0 ? (
        <ul className="divide-y">
          {steps.map((step) => (
            <StepRow key={step.name} step={step} />
          ))}
        </ul>
      ) : null}
      <div className={cn("flex items-center gap-3 px-4 py-3 text-sm", steps.length > 0 && "border-t bg-slate-50/50")}>
        <span className="flex-1 text-muted-foreground">
          总耗时
          {log.otherDuration ? `（含读文件等 ${formatDuration(log.otherDuration)}）` : ""}
        </span>
        <span className="font-semibold tabular-nums">{formatDuration(log.totalDuration)}</span>
      </div>
    </div>
  );
}
