import { useEffect, useState } from "react";

import { ListState } from "@/components/admin/ListPage";
import { IngestionSteps } from "@/components/ingestion/IngestionSteps";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, QUIET_FOCUS } from "@/components/ui/dialog";
import { parseProfileOf } from "@/lib/ingestionSpec";
import { cn } from "@/lib/utils";
import {
  getChunkLogsPage,
  type IngestionSpecSchema,
  type KnowledgeDocument,
  type KnowledgeDocumentChunkLog
} from "@/services/knowledgeService";
import { showError } from "@/utils/error";
import { formatFullDateTime } from "@/utils/time";

const STATUS: Record<string, { label: string; className: string }> = {
  success: { label: "成功", className: "bg-emerald-50 text-emerald-700" },
  failed: { label: "失败", className: "bg-red-50 text-red-700" },
  running: { label: "进行中", className: "bg-amber-50 text-amber-700" }
};

/** 文档最近一次分块的执行情况 */
export function ChunkLogDialog({ doc, schema, onClose }: {
  doc: KnowledgeDocument;
  schema: IngestionSpecSchema | null;
  onClose: () => void;
}) {
  const [log, setLog] = useState<KnowledgeDocumentChunkLog>();
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    getChunkLogsPage(doc.id, 1, 1)
      .then((page) => setLog(page.records[0]))
      .catch((error) => showError(error, "加载分块日志失败"))
      .finally(() => setLoading(false));
  }, [doc.id]);

  const status = STATUS[log?.status ?? ""];
  const way = log?.processMode === "pipeline"
    ? ["数据通道", log.pipelineName || log.pipelineId]
    : ["直接分块", parseProfileOf(schema, log?.parseProfile)?.label];

  return (
    <Dialog open onOpenChange={onClose}>
      <DialogContent className="sidebar-scroll max-h-[90vh] overflow-y-auto sm:max-w-[800px]" {...QUIET_FOCUS}>
        <DialogHeader>
          <DialogTitle>分块详情</DialogTitle>
          <DialogDescription>文档 [{doc.docName}] 的分块执行日志</DialogDescription>
        </DialogHeader>
        <ListState loading={loading} empty={!log && "暂无分块日志"}>
          {log ? (
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-3">
                  <span className={cn("inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium", status?.className)}>
                    {status?.label}
                  </span>
                  <span className="text-sm text-muted-foreground">{way.filter(Boolean).join(" · ")}</span>
                </div>
                <span className="text-2xl font-semibold tabular-nums">
                  {log.chunkCount ?? 0} <span className="text-sm font-normal text-muted-foreground">块</span>
                </span>
              </div>

              <IngestionSteps log={log} />

              <div className="flex items-center gap-2 text-sm text-slate-500">
                <span>执行时间</span>
                <span className="tabular-nums text-slate-700">{formatFullDateTime(log.startTime)}</span>
                <span>~</span>
                <span className="tabular-nums text-slate-700">{log.endTime ? formatFullDateTime(log.endTime) : "进行中"}</span>
              </div>

              {log.errorMessage ? (
                <div className="rounded-lg bg-red-50 p-3 text-sm text-red-600">
                  <div className="mb-1 font-medium">错误信息</div>
                  <div className="text-xs">{log.errorMessage}</div>
                </div>
              ) : null}
            </div>
          ) : null}
        </ListState>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>关闭</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
