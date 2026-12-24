import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { CircleHelp, Plus, ShieldCheck, ShieldX } from "lucide-react";
import { toast } from "sonner";

import { DeleteButton, EditButton, ListState, PageHeader, Pagination, RefreshButton } from "@/components/admin/ListPage";
import { DeleteDialog } from "@/components/common/ConfirmDialog";
import { ENABLED_OPTIONS, OptionSelect } from "@/components/common/OptionSelect";
import { RelativeTime } from "@/components/RelativeTime";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, QUIET_FOCUS } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { usePagedList } from "@/hooks/usePagedList";
import { useSelection } from "@/hooks/useSelection";
import {
  batchToggleChunks,
  createChunk,
  deleteChunk,
  getChunksPage,
  getDocument,
  getKnowledgeBase,
  toggleChunk,
  updateChunk,
  type KnowledgeChunk
} from "@/services/knowledgeService";
import { showError } from "@/utils/error";

const STATUS_FILTERS = [{ value: "all" as const, label: "全部状态" }, ...ENABLED_OPTIONS];

const preview = (content?: string | null) => (content && content.length > 120 ? `${content.slice(0, 120)}...` : content || "-");

export function KnowledgeChunksPage() {
  const { kbId = "", docId = "" } = useParams();
  const navigate = useNavigate();
  const [docName, setDocName] = useState("");
  const [kbName, setKbName] = useState("");
  // undefined 是没打开，null 是新建
  const [editing, setEditing] = useState<KnowledgeChunk | null | undefined>();
  const [deleting, setDeleting] = useState<KnowledgeChunk | null>(null);

  const fetchPage = useCallback(
    (current: number, size: number, enabled?: boolean) =>
      getChunksPage(docId, { current, size, enabled: enabled === undefined ? undefined : Number(enabled) }),
    [docId]
  );
  const list = usePagedList(fetchPage, undefined, "加载分块失败");
  const selection = useSelection(list.records.map((chunk) => chunk.id));

  useEffect(() => {
    getDocument(docId).then((doc) => setDocName(doc.docName)).catch((error) => showError(error, "加载文档失败"));
    getKnowledgeBase(kbId).then((kb) => setKbName(kb.name)).catch(console.error);
  }, [docId, kbId]);

  const toggleSelected = async (enabled: boolean) => {
    try {
      await batchToggleChunks(docId, enabled, [...selection.selected]);
      toast.success(`批量${enabled ? "启用" : "禁用"}成功`);
      selection.clear();
      list.reload();
    } catch (error) {
      showError(error, `批量${enabled ? "启用" : "禁用"}失败`);
    }
  };

  const toggleOne = async (chunk: KnowledgeChunk) => {
    try {
      await toggleChunk(docId, chunk.id, !chunk.enabled);
      toast.success(chunk.enabled ? "已禁用" : "已启用");
      list.reload();
    } catch (error) {
      showError(error, "操作失败");
    }
  };

  return (
    <div className="admin-page">
      <PageHeader title="分块管理" subtitle={`${docName || docId} ${kbName ? `（知识库: ${kbName}）` : ""}`}>
        <Button variant="outline" onClick={() => navigate(-1)}>返回文档</Button>
        <Button className="admin-primary-gradient" onClick={() => setEditing(null)}>
          <Plus className="mr-2 h-4 w-4" />
          新建分块
        </Button>
      </PageHeader>

      <Card>
        <CardHeader>
          <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
            <div>
              <CardTitle>Chunk 列表</CardTitle>
              <CardDescription>支持编辑、启停、批量操作</CardDescription>
            </div>
            <div className="flex flex-1 flex-wrap items-center justify-end gap-2">
              <OptionSelect
                value={list.query ?? "all"}
                options={STATUS_FILTERS}
                onChange={(value) => {
                  selection.clear();
                  list.search(value === "all" ? undefined : Boolean(value));
                }}
                className="w-[160px]"
              />
              <RefreshButton onClick={list.reloadFirst} />
              <Button variant="outline" onClick={() => void toggleSelected(true)} disabled={selection.selected.size === 0}>
                <ShieldCheck className="mr-2 h-4 w-4" />
                批量启用
              </Button>
              <Button variant="outline" onClick={() => void toggleSelected(false)} disabled={selection.selected.size === 0}>
                <ShieldX className="mr-2 h-4 w-4" />
                批量禁用
              </Button>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          <ListState loading={list.loading} empty={list.records.length === 0 && "暂无分块"}>
            <Table className="min-w-[960px]">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[48px]">
                    <input type="checkbox" checked={selection.allSelected} onChange={selection.toggleAll} />
                  </TableHead>
                  <TableHead className="w-[70px]">序号</TableHead>
                  <TableHead>内容</TableHead>
                  <TableHead className="w-[90px]">状态</TableHead>
                  <TableHead className="w-[90px]">字符数</TableHead>
                  <TableHead className="w-[90px]">
                    <span className="inline-flex items-center gap-1">
                      Token
                      <TooltipProvider delayDuration={0}>
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <CircleHelp className="h-3.5 w-3.5 text-muted-foreground" />
                          </TooltipTrigger>
                          <TooltipContent side="top">
                            <span className="text-xs font-normal">预估Token数，仅提供参考</span>
                          </TooltipContent>
                        </Tooltip>
                      </TooltipProvider>
                    </span>
                  </TableHead>
                  <TableHead className="w-[170px]">更新时间</TableHead>
                  <TableHead className="w-[220px]">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.records.map((chunk) => (
                  <TableRow key={chunk.id}>
                    <TableCell>
                      <input
                        type="checkbox"
                        checked={selection.selected.has(chunk.id)}
                        onChange={() => selection.toggle(chunk.id)}
                      />
                    </TableCell>
                    <TableCell>{chunk.chunkIndex ?? "-"}</TableCell>
                    <TableCell className="max-w-[360px] break-all text-sm text-muted-foreground">{preview(chunk.content)}</TableCell>
                    <TableCell>
                      <Badge variant={chunk.enabled ? "default" : "outline"}>{chunk.enabled ? "启用" : "禁用"}</Badge>
                    </TableCell>
                    <TableCell>{chunk.charCount ?? "-"}</TableCell>
                    <TableCell>{chunk.tokenCount ?? "-"}</TableCell>
                    <TableCell><RelativeTime value={chunk.updateTime} /></TableCell>
                    <TableCell>
                      <div className="flex gap-2">
                        <EditButton onClick={() => setEditing(chunk)} />
                        <Button size="sm" variant="outline" onClick={() => void toggleOne(chunk)}>
                          {chunk.enabled ? "禁用" : "启用"}
                        </Button>
                        <DeleteButton onClick={() => setDeleting(chunk)} />
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </ListState>
          <Pagination page={list.page} onPageChange={list.setPageNo} />
        </CardContent>
      </Card>

      {editing !== undefined ? (
        <ChunkDialog
          docId={docId}
          chunk={editing}
          onClose={() => setEditing(undefined)}
          onSaved={() => {
            setEditing(undefined);
            list.reload();
          }}
        />
      ) : null}

      <DeleteDialog
        target={deleting}
        title="确认删除分块？"
        description={() => "该分块将被删除且向量会清理。"}
        remove={(chunk) => deleteChunk(docId, chunk.id)}
        onDeleted={list.reload}
        onClose={() => setDeleting(null)}
      />
    </div>
  );
}

function ChunkDialog({ docId, chunk, onClose, onSaved }: {
  docId: string;
  chunk: KnowledgeChunk | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [content, setContent] = useState(chunk?.content ?? "");
  const [index, setIndex] = useState("");
  const [saving, setSaving] = useState(false);

  const handleSave = async () => {
    const text = content.trim();
    if (!text) {
      toast.error("请输入内容");
      return;
    }
    if (!/^\d*$/.test(index.trim())) {
      toast.error("序号必须为非负整数");
      return;
    }
    setSaving(true);
    try {
      if (chunk) await updateChunk(docId, chunk.id, { content: text });
      else await createChunk(docId, { content: text, index: index.trim() ? Number(index) : null });
      toast.success(chunk ? "更新成功" : "创建成功");
      onSaved();
    } catch (error) {
      showError(error, chunk ? "更新失败" : "创建失败");
      setSaving(false);
    }
  };

  return (
    <Dialog open onOpenChange={onClose}>
      <DialogContent className="flex max-h-[85vh] flex-col overflow-hidden sm:max-w-[760px]" {...QUIET_FOCUS}>
        <DialogHeader>
          <DialogTitle>{chunk ? "编辑分块" : "新建分块"}</DialogTitle>
          <DialogDescription>手动维护分块内容</DialogDescription>
        </DialogHeader>
        <div className="sidebar-scroll flex flex-1 flex-col gap-4 overflow-y-auto px-2 pb-3">
          {chunk ? null : (
            <div className="flex items-baseline gap-3 pt-1">
              <label className="shrink-0 text-sm font-medium" htmlFor="chunk-index">序号</label>
              <Input
                id="chunk-index"
                inputMode="numeric"
                placeholder="0、1..."
                className="h-8 w-24"
                value={index}
                onChange={(event) => setIndex(event.target.value)}
              />
              <span className="text-xs text-muted-foreground">留空则自动追加到末尾</span>
            </div>
          )}
          <div className="flex min-h-0 flex-1 flex-col">
            <label className="text-sm font-medium">内容</label>
            <Textarea
              className="chunk-editor-textarea mt-2 min-h-[280px] flex-1 resize-none"
              value={content}
              onChange={(event) => setContent(event.target.value)}
            />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={saving}>取消</Button>
          <Button onClick={() => void handleSave()} disabled={saving}>{saving ? "保存中..." : "保存"}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
