import { useState } from "react";
import { Plus } from "lucide-react";
import { toast } from "sonner";

import { DeleteButton, EditButton, ListState, PageHeader, Pagination, RefreshButton, SearchBox } from "@/components/admin/ListPage";
import { DeleteDialog } from "@/components/common/ConfirmDialog";
import { Field } from "@/components/common/Field";
import { FormDialog } from "@/components/common/FormDialog";
import { RelativeTime } from "@/components/RelativeTime";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { usePagedList } from "@/hooks/usePagedList";
import {
  createSampleQuestion,
  deleteSampleQuestion,
  getSampleQuestionsPage,
  updateSampleQuestion,
  type SampleQuestion
} from "@/services/sampleQuestionService";

export function SampleQuestionPage() {
  const list = usePagedList(getSampleQuestionsPage, "", "加载示例问题失败");
  // undefined 是没打开，null 是新建
  const [editing, setEditing] = useState<SampleQuestion | null | undefined>();
  const [deleting, setDeleting] = useState<SampleQuestion | null>(null);

  return (
    <div className="admin-page">
      <PageHeader title="示例问题管理" subtitle="配置欢迎页的示例问题与推荐问法">
        <SearchBox placeholder="搜索标题/描述/问题" onSearch={list.search} className="w-[240px]" />
        <RefreshButton onClick={list.reloadFirst} />
        <Button className="admin-primary-gradient" onClick={() => setEditing(null)}>
          <Plus className="mr-2 h-4 w-4" />
          新增示例
        </Button>
      </PageHeader>

      <Card>
        <CardContent className="pt-6">
          <ListState loading={list.loading} empty={list.records.length === 0 && "暂无示例问题，点击上方按钮新增"}>
            <Table className="min-w-[860px]">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[180px]">标题</TableHead>
                  <TableHead className="w-[220px]">描述</TableHead>
                  <TableHead>示例问题</TableHead>
                  <TableHead className="w-[170px]">更新时间</TableHead>
                  <TableHead className="w-[160px]">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.records.map((item) => (
                  <TableRow key={item.id}>
                    <TableCell className="max-w-[160px] truncate font-medium" title={item.title || ""}>
                      {item.title || "-"}
                    </TableCell>
                    <TableCell className="max-w-[200px] truncate" title={item.description || ""}>
                      {item.description || "-"}
                    </TableCell>
                    <TableCell className="max-w-[360px] truncate" title={item.question}>
                      {item.question}
                    </TableCell>
                    <TableCell className="text-muted-foreground">
                      <RelativeTime value={item.updateTime || item.createTime} />
                    </TableCell>
                    <TableCell>
                      <div className="flex gap-2">
                        <EditButton onClick={() => setEditing(item)} />
                        <DeleteButton onClick={() => setDeleting(item)} />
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

      <DeleteDialog
        target={deleting}
        description={() => "删除后该示例问题将不会出现在欢迎页，是否继续？"}
        remove={(item) => deleteSampleQuestion(item.id)}
        onDeleted={list.reloadFirst}
        onClose={() => setDeleting(null)}
      />

      {editing !== undefined ? (
        <QuestionDialog
          item={editing}
          onClose={() => setEditing(undefined)}
          onSaved={() => {
            setEditing(undefined);
            if (editing) list.reload();
            else list.reloadFirst();
          }}
        />
      ) : null}
    </div>
  );
}

function QuestionDialog({ item, onClose, onSaved }: { item: SampleQuestion | null; onClose: () => void; onSaved: () => void }) {
  const [form, setForm] = useState({
    title: item?.title ?? "",
    description: item?.description ?? "",
    question: item?.question ?? ""
  });
  const patch = (change: Partial<typeof form>) => setForm((prev) => ({ ...prev, ...change }));

  const handleSave = async () => {
    // 清空的内容传空字符串，后端把 null 当成不修改
    const payload = { title: form.title.trim(), description: form.description.trim(), question: form.question.trim() };
    if (!payload.question) {
      toast.error("请输入示例问题内容");
      return;
    }
    await (item ? updateSampleQuestion(item.id, payload) : createSampleQuestion(payload));
    toast.success(item ? "更新成功" : "创建成功");
    onSaved();
  };

  return (
    <FormDialog
      title={item ? "编辑示例问题" : "新增示例问题"}
      description="配置欢迎页的示例问题和推荐问法"
      className="sm:max-w-[520px]"
      onSave={handleSave}
      onClose={onClose}
    >
      <Field label="标题">
        <Input value={form.title} onChange={(event) => patch({ title: event.target.value })} placeholder="例如：任务拆解" />
      </Field>
      <Field label="描述">
        <Input
          value={form.description}
          onChange={(event) => patch({ description: event.target.value })}
          placeholder="例如：把目标拆成可执行步骤与优先级"
        />
      </Field>
      <Field label="示例问题">
        <Textarea
          value={form.question}
          onChange={(event) => patch({ question: event.target.value })}
          placeholder="请输入示例问题内容"
          className="min-h-[120px]"
        />
      </Field>
    </FormDialog>
  );
}
