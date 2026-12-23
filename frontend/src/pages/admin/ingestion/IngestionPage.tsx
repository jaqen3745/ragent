import { useCallback, useEffect, useState } from "react";
import { ChevronRight, Pencil, Plus, RefreshCw, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { RelativeTime } from "@/components/RelativeTime";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { describePipeline } from "@/lib/ingestionPipeline";
import {
  createIngestionPipeline,
  deleteIngestionPipeline,
  getIngestionPipelines,
  updateIngestionPipeline,
  type IngestionPipeline,
  type IngestionPipelinePayload,
  type PageResult
} from "@/services/ingestionService";
import { getErrorMessage } from "@/utils/error";
import { PipelineDialog } from "./PipelineDialog";

const PAGE_SIZE = 10;

export function IngestionPage() {
  const [page, setPage] = useState<PageResult<IngestionPipeline> | null>(null);
  const [pageNo, setPageNo] = useState(1);
  const [keyword, setKeyword] = useState("");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(false);
  // undefined 是没打开，null 是新建
  const [editing, setEditing] = useState<IngestionPipeline | null | undefined>();
  const [deleting, setDeleting] = useState<IngestionPipeline | null>(null);
  const pipelines = page?.records ?? [];

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setPage(await getIngestionPipelines(pageNo, PAGE_SIZE, keyword || undefined));
    } catch (error) {
      toast.error(getErrorMessage(error, "加载数据通道失败"));
    } finally {
      setLoading(false);
    }
  }, [pageNo, keyword]);

  useEffect(() => {
    load();
  }, [load]);

  const save = async (payload: IngestionPipelinePayload) => {
    if (editing) {
      await updateIngestionPipeline(editing.id, payload);
    } else {
      await createIngestionPipeline(payload);
    }
    toast.success("保存成功");
    setEditing(undefined);
    await load();
  };

  const remove = async () => {
    if (!deleting) return;
    try {
      await deleteIngestionPipeline(deleting.id);
      toast.success("删除成功");
      await load();
    } catch (error) {
      toast.error(getErrorMessage(error, "删除失败"));
    } finally {
      setDeleting(null);
    }
  };

  return (
    <div className="admin-page">
      <div className="admin-page-header">
        <div>
          <h1 className="admin-page-title">数据通道</h1>
          <p className="admin-page-subtitle">在直接分块的基础上，分块前后再让模型加工内容。上传文档时选用</p>
        </div>
      </div>

      <Card>
        <CardHeader>
          <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
            <div>
              <CardTitle>全部通道</CardTitle>
              <CardDescription>步骤的顺序固定，可以选要不要加工、加工什么</CardDescription>
            </div>
            <form
              className="flex flex-1 items-center justify-end gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                setPageNo(1);
                setKeyword(search.trim());
              }}
            >
              <Input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="搜索名称" className="max-w-xs" />
              <Button type="submit" variant="outline">搜索</Button>
              <Button type="button" variant="outline" onClick={load}>
                <RefreshCw className="mr-2 h-4 w-4" />
                刷新
              </Button>
              <Button type="button" className="admin-primary-gradient" onClick={() => setEditing(null)}>
                <Plus className="mr-2 h-4 w-4" />
                新建
              </Button>
            </form>
          </div>
        </CardHeader>
        <CardContent>
          {pipelines.length === 0 ? (
            <div className="py-10 text-center text-muted-foreground">{loading ? "加载中..." : "还没有数据通道"}</div>
          ) : (
            <Table className="min-w-[920px]">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[220px]">名称</TableHead>
                  <TableHead>处理步骤</TableHead>
                  <TableHead className="w-[110px]">负责人</TableHead>
                  <TableHead className="w-[150px]">更新时间</TableHead>
                  <TableHead className="w-[170px]">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {pipelines.map((pipeline) => (
                  <TableRow key={pipeline.id}>
                    <TableCell>
                      <div className="font-medium">{pipeline.name}</div>
                      {pipeline.description ? <div className="text-xs text-muted-foreground">{pipeline.description}</div> : null}
                    </TableCell>
                    <TableCell>
                      <div className="flex flex-wrap items-center gap-1 text-sm text-muted-foreground">
                        {describePipeline(pipeline).map((step, index) => (
                          <span key={step} className="flex items-center gap-1">
                            {index > 0 ? <ChevronRight className="h-3.5 w-3.5 text-muted-foreground/50" /> : null}
                            {step}
                          </span>
                        ))}
                      </div>
                    </TableCell>
                    <TableCell>{pipeline.createdBy || "-"}</TableCell>
                    <TableCell><RelativeTime value={pipeline.updateTime} /></TableCell>
                    <TableCell>
                      <div className="flex gap-2">
                        <Button size="sm" variant="outline" onClick={() => setEditing(pipeline)}>
                          <Pencil className="mr-1 h-4 w-4" />
                          编辑
                        </Button>
                        <Button size="sm" variant="ghost" className="text-destructive hover:text-destructive" onClick={() => setDeleting(pipeline)}>
                          <Trash2 className="mr-1 h-4 w-4" />
                          删除
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
          {page && page.pages > 1 ? (
            <div className="mt-4 flex items-center justify-end gap-3 text-sm text-muted-foreground">
              <span>共 {page.total} 条，第 {page.current} / {page.pages} 页</span>
              <Button size="sm" variant="outline" disabled={pageNo <= 1} onClick={() => setPageNo(pageNo - 1)}>上一页</Button>
              <Button size="sm" variant="outline" disabled={pageNo >= page.pages} onClick={() => setPageNo(pageNo + 1)}>下一页</Button>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <PipelineDialog open={editing !== undefined} pipeline={editing ?? null} onClose={() => setEditing(undefined)} onSubmit={save} />

      <AlertDialog open={Boolean(deleting)} onOpenChange={(open) => (!open ? setDeleting(null) : null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>删除数据通道“{deleting?.name}”？</AlertDialogTitle>
            <AlertDialogDescription>已入库的内容不受影响，但还选着它的文档不能再分块，要改选别的。</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction onClick={remove}>删除</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
