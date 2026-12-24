import { useState } from "react";
import { Plus } from "lucide-react";
import { toast } from "sonner";

import { DeleteButton, EditButton, ListState, PageHeader, Pagination, RefreshButton, SearchBox } from "@/components/admin/ListPage";
import { DeleteDialog } from "@/components/common/ConfirmDialog";
import { Field } from "@/components/common/Field";
import { FormDialog } from "@/components/common/FormDialog";
import { ENABLED_OPTIONS, OptionSelect } from "@/components/common/OptionSelect";
import { RelativeTime } from "@/components/RelativeTime";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { usePagedList } from "@/hooks/usePagedList";
import {
  createQueryTermMapping,
  deleteQueryTermMapping,
  getQueryTermMappingsPage,
  updateQueryTermMapping,
  type QueryTermMapping
} from "@/services/queryTermMappingService";

const MATCH_TYPES = [
  { value: 1, label: "精确匹配", hint: "问题里出现原始词就替换" },
  { value: 2, label: "前缀匹配", hint: "只替换问题开头的原始词" },
  { value: 3, label: "正则匹配", hint: "原始词写正则表达式，匹配到的内容都换成目标词，不支持 $1" },
  { value: 4, label: "整词匹配", hint: "前后紧挨英文字母、数字、下划线时不替换，适合 AI 这类缩写" }
];

const matchTypeOf = (value: number) => MATCH_TYPES.find((item) => item.value === value);

export function QueryTermMappingPage() {
  const list = usePagedList(getQueryTermMappingsPage, "", "加载映射规则失败");
  // undefined 是没打开，null 是新建
  const [editing, setEditing] = useState<QueryTermMapping | null | undefined>();
  const [deleting, setDeleting] = useState<QueryTermMapping | null>(null);

  return (
    <div className="admin-page">
      <PageHeader title="关键词映射管理" subtitle="配置查询归一化的关键词映射规则">
        <SearchBox placeholder="搜索原始词/目标词" onSearch={list.search} className="w-[240px]" />
        <RefreshButton onClick={list.reloadFirst} />
        <Button className="admin-primary-gradient" onClick={() => setEditing(null)}>
          <Plus className="mr-2 h-4 w-4" />
          新增映射
        </Button>
      </PageHeader>

      <Card>
        <CardContent className="pt-6">
          <ListState loading={list.loading} empty={list.records.length === 0 && "暂无映射规则，点击上方按钮新增"}>
            <Table className="min-w-[980px]">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[170px]">原始词</TableHead>
                  <TableHead className="w-[170px]">目标词</TableHead>
                  <TableHead className="w-[100px]">匹配类型</TableHead>
                  <TableHead className="w-[80px]">优先级</TableHead>
                  <TableHead className="w-[80px]">状态</TableHead>
                  <TableHead className="w-[180px]">备注</TableHead>
                  <TableHead className="w-[160px]">创建时间</TableHead>
                  <TableHead className="w-[160px]">更新时间</TableHead>
                  <TableHead className="w-[160px]">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.records.map((item) => (
                  <TableRow key={item.id}>
                    <TableCell className="max-w-[160px] truncate font-medium" title={item.sourceTerm}>
                      {item.sourceTerm}
                    </TableCell>
                    <TableCell className="max-w-[160px] truncate" title={item.targetTerm}>
                      {item.targetTerm}
                    </TableCell>
                    <TableCell>
                      <Badge variant="secondary">{matchTypeOf(item.matchType)?.label}</Badge>
                    </TableCell>
                    <TableCell>{item.priority}</TableCell>
                    <TableCell>
                      <Badge variant={item.enabled ? "default" : "outline"}>{item.enabled ? "启用" : "禁用"}</Badge>
                    </TableCell>
                    <TableCell className="max-w-[160px] truncate text-muted-foreground" title={item.remark || ""}>
                      {item.remark || "-"}
                    </TableCell>
                    <TableCell><RelativeTime value={item.createTime} /></TableCell>
                    <TableCell><RelativeTime value={item.updateTime} /></TableCell>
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
        description={() => "删除后该映射规则将不再生效，是否继续？"}
        remove={(item) => deleteQueryTermMapping(item.id)}
        onDeleted={list.reloadFirst}
        onClose={() => setDeleting(null)}
      />

      {editing !== undefined ? (
        <MappingDialog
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

function MappingDialog({ item, onClose, onSaved }: { item: QueryTermMapping | null; onClose: () => void; onSaved: () => void }) {
  const [form, setForm] = useState({
    sourceTerm: item?.sourceTerm ?? "",
    targetTerm: item?.targetTerm ?? "",
    matchType: item?.matchType ?? 1,
    priority: item?.priority ?? 0,
    enabled: item?.enabled ?? true,
    remark: item?.remark ?? ""
  });
  const patch = (change: Partial<typeof form>) => setForm((prev) => ({ ...prev, ...change }));

  const handleSave = async () => {
    const payload = {
      ...form,
      sourceTerm: form.sourceTerm.trim(),
      targetTerm: form.targetTerm.trim(),
      // 清空时传空字符串，后端把 null 当成不修改
      remark: form.remark.trim()
    };
    if (!payload.sourceTerm || !payload.targetTerm) {
      toast.error(payload.sourceTerm ? "请输入目标词" : "请输入原始词");
      return;
    }
    await (item ? updateQueryTermMapping(item.id, payload) : createQueryTermMapping(payload));
    toast.success(item ? "更新成功" : "创建成功");
    onSaved();
  };

  return (
    <FormDialog
      title={item ? "编辑映射规则" : "新增映射规则"}
      description="配置查询归一化的关键词映射"
      className="sm:max-w-[520px]"
      onSave={handleSave}
      onClose={onClose}
    >
      <Field label="原始词 *">
        <Input
          value={form.sourceTerm}
          onChange={(event) => patch({ sourceTerm: event.target.value })}
          placeholder="用户输入的原始关键词"
        />
      </Field>
      <Field label="目标词 *">
        <Input
          value={form.targetTerm}
          onChange={(event) => patch({ targetTerm: event.target.value })}
          placeholder="归一化后的目标关键词"
        />
      </Field>
      <div className="grid grid-cols-2 gap-4">
        <Field label="匹配类型">
          <OptionSelect value={form.matchType} options={MATCH_TYPES} onChange={(matchType) => patch({ matchType })} />
        </Field>
        <Field label="优先级">
          <Input
            type="number"
            value={form.priority}
            onChange={(event) => patch({ priority: Number(event.target.value) })}
            placeholder="数值越小优先级越高"
          />
        </Field>
      </div>
      <p className="text-xs text-muted-foreground">{matchTypeOf(form.matchType)?.hint}</p>
      <div className="grid grid-cols-2 gap-4">
        <Field label="启用状态">
          <OptionSelect value={form.enabled} options={ENABLED_OPTIONS} onChange={(enabled) => patch({ enabled })} />
        </Field>
      </div>
      <Field label="备注">
        <Input value={form.remark} onChange={(event) => patch({ remark: event.target.value })} placeholder="可选备注信息" />
      </Field>
    </FormDialog>
  );
}
