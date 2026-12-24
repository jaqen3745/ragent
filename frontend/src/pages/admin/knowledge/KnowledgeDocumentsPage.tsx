import { useCallback, useEffect, useState, type ReactNode } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import {
  Check,
  Download,
  Eye,
  FileBarChart,
  FileImage,
  FileSpreadsheet,
  FileText,
  FileUp,
  Link as LinkIcon,
  MoreHorizontal,
  PlayCircle,
  Trash2,
  X,
  type LucideIcon
} from "lucide-react";
import { toast } from "sonner";

import { EditButton, ListState, PageHeader, Pagination, RefreshButton, SearchBox } from "@/components/admin/ListPage";
import { ConfirmDialog, DeleteDialog } from "@/components/common/ConfirmDialog";
import { OptionSelect } from "@/components/common/OptionSelect";
import { isPreviewable } from "@/components/document/DocumentPreview";
import { DocumentPreviewDialog } from "@/components/document/DocumentPreviewDialog";
import { RelativeTime } from "@/components/RelativeTime";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { usePagedList } from "@/hooks/usePagedList";
import { useSelection } from "@/hooks/useSelection";
import { downloadDocument } from "@/lib/downloadDocument";
import { docExtension, hasParseProfile, parseProfileOf, parseSpec } from "@/lib/ingestionSpec";
import { cn } from "@/lib/utils";
import { getIngestionPipelines, type IngestionPipeline } from "@/services/ingestionService";
import {
  deleteDocument,
  enableDocument,
  getDocument,
  getDocumentsPage,
  getIngestionSpecSchema,
  getKnowledgeBase,
  startDocumentChunk,
  type IngestionSpecSchema,
  type KnowledgeBase,
  type KnowledgeDocument
} from "@/services/knowledgeService";
import { showError } from "@/utils/error";
import { formatBytes } from "@/utils/format";
import { ChunkLogDialog } from "./ChunkLogDialog";
import { DocumentDialog } from "./DocumentDialog";

const STATUS_DOTS: Record<string, string> = {
  pending: "bg-slate-400",
  running: "bg-amber-500",
  failed: "bg-red-500",
  success: "bg-emerald-500"
};
const STATUS_FILTERS = [{ value: "", label: "全部状态" }, ...Object.keys(STATUS_DOTS).map((status) => ({ value: status, label: status }))];

const SOURCE_LABELS: Record<string, string> = { url: "Remote URL", file: "Local File" };

const FILE_ICONS: Array<{ types: string[]; Icon: LucideIcon; color: string }> = [
  { types: ["pdf"], Icon: FileText, color: "text-red-500" },
  { types: ["markdown"], Icon: FileText, color: "text-blue-500" },
  { types: ["doc", "docx"], Icon: FileText, color: "text-blue-600" },
  { types: ["txt"], Icon: FileText, color: "text-slate-500" },
  { types: ["xlsx", "xls"], Icon: FileSpreadsheet, color: "text-green-600" },
  { types: ["csv"], Icon: FileSpreadsheet, color: "text-emerald-500" },
  { types: ["png", "jpg", "jpeg", "gif", "webp", "svg"], Icon: FileImage, color: "text-emerald-500" }
];

function FileIcon({ doc }: { doc: KnowledgeDocument }) {
  const fallback = doc.sourceType === "url"
    ? { Icon: LinkIcon, color: "text-purple-500" }
    : { Icon: FileText, color: "text-slate-400" };
  const { Icon, color } = FILE_ICONS.find(({ types }) => types.includes(doc.fileType?.toLowerCase() ?? "")) ?? fallback;
  return <Icon className={cn("h-4 w-4 shrink-0", color)} />;
}

/** 处理模式，悬停看解析档位或通道名 */
function ProcessMode({ doc, schema, pipelines }: {
  doc: KnowledgeDocument;
  schema: IngestionSpecSchema | null;
  pipelines: IngestionPipeline[];
}) {
  const isPipeline = doc.processMode === "pipeline";
  const profile = hasParseProfile(schema, docExtension(doc)) ? parseProfileOf(schema, parseSpec(doc.ingestionSpec).parseProfile) : undefined;
  const detail = isPipeline
    ? pipelines.find(({ id }) => id === doc.pipelineId)?.name
    : profile && `${schema?.parseProfileLabel}：${profile.label}`;
  const label = <span className="cursor-default text-sm">{isPipeline ? "Data Pipeline" : "Chunk"}</span>;
  if (!detail) return label;
  return (
    <TooltipProvider delayDuration={300}>
      <Tooltip>
        <TooltipTrigger asChild>{label}</TooltipTrigger>
        <TooltipContent><p>{detail}</p></TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}

export function KnowledgeDocumentsPage() {
  const { kbId = "" } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const [kb, setKb] = useState<KnowledgeBase | null>(null);
  const [schema, setSchema] = useState<IngestionSpecSchema | null>(null);
  const [pipelines, setPipelines] = useState<IngestionPipeline[]>([]);
  // undefined 是没打开，null 是上传
  const [editing, setEditing] = useState<KnowledgeDocument | null | undefined>();
  const [previewing, setPreviewing] = useState<KnowledgeDocument | null>(null);
  const [chunking, setChunking] = useState<KnowledgeDocument | null>(null);
  const [logging, setLogging] = useState<KnowledgeDocument | null>(null);
  const [deleting, setDeleting] = useState<KnowledgeDocument | null>(null);
  const [confirmingBatch, setConfirmingBatch] = useState(false);
  const [batchRunning, setBatchRunning] = useState(false);

  // 页码存在浏览历史里，从分块页返回时还在原来那一页
  const pageNo = (location.state as { page?: number } | null)?.page ?? 1;
  const setPageNo = (page: number) => {
    if (page !== pageNo) navigate(location.pathname, { replace: true, state: { page } });
  };
  const fetchPage = useCallback(
    (current: number, size: number, query: { status: string; keyword: string }) =>
      getDocumentsPage(kbId, { current, size, ...query }),
    [kbId]
  );
  const list = usePagedList(fetchPage, { status: "", keyword: "" }, "加载文档失败", [pageNo, setPageNo]);
  const selection = useSelection(list.records.map((doc) => doc.id));

  useEffect(() => {
    getKnowledgeBase(kbId).then(setKb).catch((error) => showError(error, "加载知识库失败"));
  }, [kbId]);

  useEffect(() => {
    getIngestionSpecSchema().then(setSchema).catch(console.error);
    getIngestionPipelines(1, 200).then((page) => setPipelines(page.records)).catch(console.error);
  }, []);

  const openEdit = async (doc: KnowledgeDocument) => {
    try {
      setEditing(await getDocument(doc.id));
    } catch (error) {
      showError(error, "加载文档详情失败");
    }
  };

  const toggleEnabled = async (doc: KnowledgeDocument) => {
    try {
      await enableDocument(doc.id, !doc.enabled);
      toast.success(doc.enabled ? "已禁用" : "已启用");
      list.reload();
    } catch (error) {
      showError(error, "操作失败");
    }
  };

  const startChunk = async (doc: KnowledgeDocument) => {
    try {
      await startDocumentChunk(doc.id);
      toast.success("已开始分块");
      list.reload();
    } catch (error) {
      showError(error, "分块失败");
    }
  };

  /** 逐个处理勾选的文档，出错就停下，已处理的照样生效 */
  const runBatch = async (action: (id: string) => Promise<unknown>, doneText: (count: number) => string, reload: () => void) => {
    const ids = [...selection.selected];
    let done = 0;
    setBatchRunning(true);
    try {
      for (const id of ids) {
        await action(id);
        done += 1;
      }
      toast.success(doneText(done));
      selection.clear();
    } catch (error) {
      showError(error, `已处理 ${done}/${ids.length}，操作中断`);
    } finally {
      setBatchRunning(false);
      reload();
    }
  };

  return (
    <div className="admin-page">
      <PageHeader title="文档管理" subtitle={kb ? `${kb.name}（${kb.collectionName}）` : kbId}>
        <Button variant="outline" onClick={() => navigate("/admin/knowledge")}>返回知识库</Button>
        <Button className="admin-primary-gradient" onClick={() => setEditing(null)}>
          <FileUp className="mr-2 h-4 w-4" />
          上传文档
        </Button>
      </PageHeader>

      <Card>
        <CardHeader>
          <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
            <div>
              <CardTitle>文档列表</CardTitle>
              <CardDescription>支持筛选与分块管理</CardDescription>
            </div>
            <div className="flex flex-1 flex-wrap items-center justify-end gap-2">
              <SearchBox
                placeholder="搜索文档名称"
                onSearch={(keyword) => list.search({ ...list.query, keyword })}
                className="max-w-xs"
              />
              <OptionSelect
                aria-label="状态筛选"
                value={list.query.status}
                options={STATUS_FILTERS}
                onChange={(status) => list.search({ ...list.query, status })}
                placeholder="全部状态"
                className="w-[160px]"
              />
              <RefreshButton onClick={list.reload} />
            </div>
          </div>
        </CardHeader>
        <CardContent>
          <ListState loading={list.loading} empty={list.records.length === 0 && "暂无文档"}>
            <Table className="min-w-[910px]">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[40px]">
                    <Checkbox checked={selection.allSelected} onCheckedChange={selection.toggleAll} />
                  </TableHead>
                  <TableHead className="w-[280px]">文档</TableHead>
                  <TableHead className="w-[110px]">状态</TableHead>
                  <TableHead className="w-[70px]">启用</TableHead>
                  <TableHead className="w-[80px]">分块数</TableHead>
                  <TableHead className="w-[120px]">处理模式</TableHead>
                  <TableHead className="w-[170px]">更新时间</TableHead>
                  <TableHead className="w-[170px]">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.records.map((doc) => (
                  <TableRow key={doc.id}>
                    <TableCell>
                      <Checkbox checked={selection.selected.has(doc.id)} onCheckedChange={() => selection.toggle(doc.id)} />
                    </TableCell>
                    <TableCell>
                      <div className="flex min-w-0 max-w-[320px] items-center gap-2.5">
                        <FileIcon doc={doc} />
                        <div className="min-w-0 flex-1">
                          <div className="flex min-w-0 items-center gap-1.5">
                            <button
                              type="button"
                              className="block min-w-0 truncate text-left font-medium text-slate-900 underline-offset-4 transition-colors hover:text-indigo-600 hover:underline"
                              title={doc.docName}
                              onClick={() => navigate(`/admin/knowledge/${kbId}/docs/${doc.id}`)}
                            >
                              {doc.docName}
                            </button>
                            {doc.chunksEdited ? (
                              <span
                                className="shrink-0 rounded-full bg-amber-50 px-1.5 py-px text-[10px] font-medium text-amber-700 ring-1 ring-amber-200"
                                title="该文档存在被手工编辑过的分块，重新分块会丢失"
                              >
                                已编辑
                              </span>
                            ) : null}
                          </div>
                          <div className="mt-0.5 truncate text-xs text-muted-foreground">
                            {[doc.fileType, doc.fileSize ? formatBytes(doc.fileSize) : null, SOURCE_LABELS[doc.sourceType ?? ""]]
                              .filter(Boolean)
                              .join(" · ")}
                          </div>
                        </div>
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="inline-flex items-center gap-2 text-xs text-muted-foreground">
                        <span className={cn("h-2 w-2 rounded-full", STATUS_DOTS[doc.status ?? ""])} />
                        <span>{doc.status || "-"}</span>
                      </div>
                    </TableCell>
                    <TableCell>
                      <Switch
                        checked={Boolean(doc.enabled)}
                        onChange={() => void toggleEnabled(doc)}
                        aria-label={doc.enabled ? "已启用，点击禁用" : "已禁用，点击启用"}
                      />
                    </TableCell>
                    <TableCell>
                      {doc.chunkCount ? (
                        <span className="tabular-nums">{doc.chunkCount}</span>
                      ) : (
                        <span className="text-muted-foreground/50">-</span>
                      )}
                    </TableCell>
                    <TableCell><ProcessMode doc={doc} schema={schema} pipelines={pipelines} /></TableCell>
                    <TableCell><RelativeTime value={doc.updateTime} updatedBy={doc.updatedBy} /></TableCell>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        {isPreviewable(doc.fileType) ? (
                          <Button size="sm" variant="outline" onClick={() => setPreviewing(doc)}>
                            <Eye className="mr-0.5 h-4 w-4" />
                            预览
                          </Button>
                        ) : null}
                        <EditButton onClick={() => void openEdit(doc)} />
                        <Button size="sm" variant="outline" onClick={() => setChunking(doc)}>
                          <PlayCircle className="mr-0.5 h-4 w-4" />
                          分块
                        </Button>
                        <DropdownMenu>
                          <DropdownMenuTrigger asChild>
                            <Button size="icon" variant="ghost" className="h-8 w-8" title="更多">
                              <MoreHorizontal className="h-3.5 w-3.5" />
                            </Button>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end">
                            <DropdownMenuItem onClick={() => void downloadDocument(doc)}>
                              <Download className="mr-2 h-4 w-4" />
                              下载文件
                            </DropdownMenuItem>
                            <DropdownMenuItem onClick={() => setLogging(doc)}>
                              <FileBarChart className="mr-2 h-4 w-4" />
                              分块详情
                            </DropdownMenuItem>
                            <DropdownMenuItem className="text-destructive focus:text-destructive" onClick={() => setDeleting(doc)}>
                              <Trash2 className="mr-2 h-4 w-4" />
                              删除
                            </DropdownMenuItem>
                          </DropdownMenuContent>
                        </DropdownMenu>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </ListState>
          <Pagination page={list.page} onPageChange={setPageNo} />
        </CardContent>
      </Card>

      {editing !== undefined ? (
        <DocumentDialog
          kbId={kbId}
          doc={editing}
          schema={schema}
          pipelines={pipelines}
          onClose={() => setEditing(undefined)}
          onSaved={() => {
            setEditing(undefined);
            if (editing) list.reload();
            else list.reloadFirst();
          }}
        />
      ) : null}

      {previewing ? <DocumentPreviewDialog doc={previewing} onClose={() => setPreviewing(null)} /> : null}
      {logging ? <ChunkLogDialog doc={logging} schema={schema} onClose={() => setLogging(null)} /> : null}

      <DeleteDialog
        target={deleting}
        title="确认删除文档？"
        description={(doc) => `文档 [${doc.docName}] 将被删除，且向量数据会清理。`}
        remove={(doc) => deleteDocument(doc.id)}
        onDeleted={list.reloadFirst}
        onClose={() => setDeleting(null)}
      />

      <ConfirmDialog
        open={confirmingBatch}
        title="确认批量删除？"
        description={`将删除选中的 ${selection.selected.size} 个文档，且向量数据会清理。`}
        confirmText={`删除 ${selection.selected.size} 个文档`}
        danger
        onConfirm={() => void runBatch(deleteDocument, (count) => `已删除 ${count} 个文档`, list.reloadFirst)}
        onClose={() => setConfirmingBatch(false)}
      />

      <ConfirmDialog
        open={chunking !== null}
        title={chunking?.chunkCount ? "重新分块？" : "开始分块？"}
        description={chunking ? <ChunkWarning doc={chunking} /> : null}
        confirmText={chunking?.chunkCount ? "确认" : "开始"}
        danger={Boolean(chunking?.chunksEdited)}
        onConfirm={() => chunking && void startChunk(chunking)}
        onClose={() => setChunking(null)}
      />

      {selection.selected.size > 0 ? (
        <div className="fixed inset-x-0 bottom-6 z-50 flex justify-center">
          <div className="flex animate-fade-up items-center gap-3 rounded-2xl bg-slate-900 px-5 py-3 text-sm text-white shadow-[0_10px_40px_rgba(0,0,0,0.15)]">
            <Check className="h-4 w-4 text-emerald-400" />
            <span className="font-medium tabular-nums">已选 {selection.selected.size} 项</span>
            <div className="mx-1 h-5 w-px bg-white/20" />
            <BatchButton
              disabled={batchRunning}
              onClick={() => void runBatch(startDocumentChunk, (count) => `已触发 ${count} 个文档分块`, list.reload)}
            >
              <PlayCircle className="h-4 w-4" />
              批量分块
            </BatchButton>
            <BatchButton danger disabled={batchRunning} onClick={() => setConfirmingBatch(true)}>
              <Trash2 className="h-4 w-4" />
              删除
            </BatchButton>
            <div className="mx-1 h-5 w-px bg-white/20" />
            <button
              type="button"
              aria-label="取消勾选"
              onClick={selection.clear}
              className="rounded-lg p-1.5 text-white/50 transition-colors hover:bg-white/10 hover:text-white/80"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function BatchButton({ danger, disabled, onClick, children }: {
  danger?: boolean;
  disabled: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium transition-colors hover:bg-white/10 disabled:opacity-50",
        danger ? "text-red-400 hover:text-red-300" : "text-white/80 hover:text-white"
      )}
    >
      {children}
    </button>
  );
}

function ChunkWarning({ doc }: { doc: KnowledgeDocument }) {
  if (!doc.chunkCount) return <>文档 [{doc.docName}] 将开始分块并写入向量库。</>;
  return (
    <div className="space-y-2">
      <div>文档 [{doc.docName}] 已有 {doc.chunkCount} 个分块记录。</div>
      <div className="font-medium text-amber-600">重新分块会清空原有 Chunk 记录及向量数据。</div>
      {doc.chunksEdited ? (
        <div className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
          <span className="font-semibold">注意：</span>
          该文档存在被手工编辑过的分块，重新分块会从源文件重新生成，
          <span className="font-semibold">所有手动修改将丢失且无法恢复</span>。
        </div>
      ) : null}
    </div>
  );
}
