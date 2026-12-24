import { useState } from "react";
import { ChevronRight, Plus } from "lucide-react";
import { toast } from "sonner";

import { DeleteButton, EditButton, ListState, PageHeader, Pagination, RefreshButton, SearchBox } from "@/components/admin/ListPage";
import { DeleteDialog } from "@/components/common/ConfirmDialog";
import { RelativeTime } from "@/components/RelativeTime";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { usePagedList } from "@/hooks/usePagedList";
import { describePipeline } from "@/lib/ingestionPipeline";
import {
  createIngestionPipeline,
  deleteIngestionPipeline,
  getIngestionPipelines,
  updateIngestionPipeline,
  type IngestionPipeline,
  type IngestionPipelinePayload
} from "@/services/ingestionService";
import { PipelineDialog } from "./PipelineDialog";

export function IngestionPage() {
  const list = usePagedList(getIngestionPipelines, "", "加载数据通道失败");
  // undefined 是没打开，null 是新建
  const [editing, setEditing] = useState<IngestionPipeline | null | undefined>();
  const [deleting, setDeleting] = useState<IngestionPipeline | null>(null);

  const save = async (payload: IngestionPipelinePayload) => {
    await (editing ? updateIngestionPipeline(editing.id, payload) : createIngestionPipeline(payload));
    toast.success("保存成功");
    setEditing(undefined);
    list.reload();
  };

  return (
    <div className="admin-page">
      <PageHeader title="数据通道" subtitle="在直接分块的基础上，分块前后再让模型加工内容。上传文档时选用">
        <SearchBox placeholder="搜索名称" onSearch={list.search} className="w-[220px]" />
        <RefreshButton onClick={list.reload} />
        <Button className="admin-primary-gradient" onClick={() => setEditing(null)}>
          <Plus className="mr-2 h-4 w-4" />
          新建
        </Button>
      </PageHeader>

      <Card>
        <CardContent className="pt-6">
          <ListState loading={list.loading} empty={list.records.length === 0 && "还没有数据通道"}>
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
                {list.records.map((pipeline) => (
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
                        <EditButton onClick={() => setEditing(pipeline)} />
                        <DeleteButton onClick={() => setDeleting(pipeline)} />
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </ListState>
        </CardContent>
      </Card>

      <Pagination page={list.page} onPageChange={list.setPageNo} />

      <PipelineDialog open={editing !== undefined} pipeline={editing ?? null} onClose={() => setEditing(undefined)} onSubmit={save} />

      <DeleteDialog
        target={deleting}
        description={(pipeline) => `删除「${pipeline.name}」后，已入库的内容不受影响，但还选着它的文档不能再分块，要改选别的。`}
        remove={(pipeline) => deleteIngestionPipeline(pipeline.id)}
        onDeleted={list.reload}
        onClose={() => setDeleting(null)}
      />
    </div>
  );
}
