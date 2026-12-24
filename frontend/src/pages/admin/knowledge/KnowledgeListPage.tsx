import { useCallback, useEffect, useState } from "react";
import { Database, FileBarChart, FolderOpen, Layers, Plus } from "lucide-react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";

import { DeleteButton, EditButton, ListState, PageHeader, Pagination, RefreshButton, SearchBox } from "@/components/admin/ListPage";
import { DeleteDialog } from "@/components/common/ConfirmDialog";
import { Field } from "@/components/common/Field";
import { FormDialog } from "@/components/common/FormDialog";
import { RelativeTime } from "@/components/RelativeTime";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { usePagedList } from "@/hooks/usePagedList";
import { cn } from "@/lib/utils";
import {
  deleteKnowledgeBase,
  getKnowledgeBasesPage,
  renameKnowledgeBase,
  type KnowledgeBase
} from "@/services/knowledgeService";
import { CreateKnowledgeBaseDialog } from "./CreateKnowledgeBaseDialog";

const collectionBadgeClass = (name: string) => {
  if (name.includes("biz")) return "border-blue-200 bg-blue-50 text-blue-700";
  if (name.includes("group")) return "border-purple-200 bg-purple-50 text-purple-700";
  return "border-slate-200 bg-slate-100 text-slate-600";
};

/** 模型名最后一段单独一行，如 text-embedding / v4 */
function EmbeddingModel({ name }: { name: string }) {
  const split = name.lastIndexOf("-");
  if (split < 0) return <span className="text-sm text-slate-700">{name || "-"}</span>;
  return (
    <div className="flex flex-col text-xs text-slate-500">
      <span className="font-medium text-slate-700">{name.slice(0, split)}</span>
      <span>{name.slice(split + 1)}</span>
    </div>
  );
}

/** 顶上四个数按搜索条件统计全部知识库，不只是当前页 */
async function loadStats(name: string) {
  const all: KnowledgeBase[] = [];
  for (let current = 1, pages = 1; current <= pages; current += 1) {
    const page = await getKnowledgeBasesPage(current, 200, name);
    all.push(...page.records);
    pages = page.pages;
  }
  return {
    total: all.length,
    documents: all.reduce((sum, kb) => sum + (kb.documentCount ?? 0), 0),
    active: all.filter((kb) => kb.documentCount).length,
    creators: new Set(all.map((kb) => kb.createdBy).filter(Boolean)).size
  };
}

/** 顶部全局搜索会带着 ?name= 跳过来，名字变了就整页按新名字重新开始 */
export function KnowledgeListPage() {
  const [searchParams] = useSearchParams();
  const name = searchParams.get("name")?.trim() ?? "";
  return <KnowledgeList key={name} initialName={name} />;
}

function KnowledgeList({ initialName }: { initialName: string }) {
  const navigate = useNavigate();
  const list = usePagedList(getKnowledgeBasesPage, initialName, "加载知识库列表失败");
  const [stats, setStats] = useState<Awaited<ReturnType<typeof loadStats>> | null>(null);
  const [creating, setCreating] = useState(false);
  const [renaming, setRenaming] = useState<KnowledgeBase | null>(null);
  const [deleting, setDeleting] = useState<KnowledgeBase | null>(null);
  const keyword = list.query ?? "";

  const refreshStats = useCallback(async () => {
    setStats(null);
    try {
      setStats(await loadStats(keyword));
    } catch (error) {
      console.error(error);
    }
  }, [keyword]);

  useEffect(() => {
    void refreshStats();
  }, [refreshStats]);

  const refreshAll = () => {
    list.reloadFirst();
    void refreshStats();
  };

  return (
    <div className="admin-page">
      <PageHeader title="知识库管理" subtitle="管理所有知识库及其文档">
        <SearchBox placeholder="搜索知识库名称" initialValue={initialName} onSearch={list.search} className="w-[220px]" />
        <RefreshButton onClick={refreshAll} />
        <Button className="admin-primary-gradient" onClick={() => setCreating(true)}>
          <Plus className="mr-2 h-4 w-4" />
          新建知识库
        </Button>
      </PageHeader>

      <div className="admin-stat-grid">
        {[
          { label: "知识库", value: stats?.total, Icon: Database },
          { label: "文档数", value: stats?.documents, Icon: FileBarChart },
          { label: "含文档知识库", value: stats?.active, Icon: FolderOpen },
          { label: "创建用户数", value: stats?.creators, Icon: Layers }
        ].map(({ label, value, Icon }) => (
          <div key={label} className="admin-stat-card">
            <div className="flex items-center gap-3">
              <div className="admin-stat-icon">
                <Icon className="h-5 w-5" />
              </div>
              <div>
                <div className="admin-stat-label">{label}</div>
                <div className="admin-stat-value">{value?.toLocaleString("zh-CN") ?? "--"}</div>
              </div>
            </div>
            <span className="admin-stat-scope admin-stat-scope--stamp">全部</span>
          </div>
        ))}
      </div>

      <Card>
        <CardContent className="pt-6">
          <ListState loading={list.loading} empty={list.records.length === 0 && "暂无知识库，点击上方按钮创建"}>
            <Table className="min-w-[980px]">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[200px]">名称</TableHead>
                  <TableHead className="w-[180px]">Embedding模型</TableHead>
                  <TableHead className="w-[220px]">Collection</TableHead>
                  <TableHead className="w-[90px]">文档数</TableHead>
                  <TableHead className="w-[120px]">负责人</TableHead>
                  <TableHead className="w-[160px]">创建时间</TableHead>
                  <TableHead className="w-[160px]">修改时间</TableHead>
                  <TableHead className="w-[160px]">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.records.map((kb) => (
                  <TableRow key={kb.id}>
                    <TableCell className="font-medium">
                      <button
                        type="button"
                        className="admin-link max-w-[200px] truncate"
                        onClick={() => navigate(`/admin/knowledge/${kb.id}`)}
                      >
                        {kb.name}
                      </button>
                    </TableCell>
                    <TableCell><EmbeddingModel name={kb.embeddingModel} /></TableCell>
                    <TableCell>
                      <Badge variant="outline" className={cn("px-3 py-1", collectionBadgeClass(kb.collectionName))}>
                        {kb.collectionName}
                      </Badge>
                    </TableCell>
                    <TableCell>{kb.documentCount ?? "-"}</TableCell>
                    <TableCell>{kb.createdBy || "-"}</TableCell>
                    <TableCell><RelativeTime value={kb.createTime} /></TableCell>
                    <TableCell><RelativeTime value={kb.updateTime} /></TableCell>
                    <TableCell>
                      <div className="flex gap-2">
                        <EditButton onClick={() => setRenaming(kb)} />
                        <DeleteButton onClick={() => setDeleting(kb)} />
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
        description={() => "知识库删除后当前不提供恢复入口。确定要继续吗？"}
        remove={(kb) => deleteKnowledgeBase(kb.id)}
        onDeleted={refreshAll}
        onClose={() => setDeleting(null)}
      />

      {renaming ? (
        <RenameDialog
          kb={renaming}
          onClose={() => setRenaming(null)}
          onSaved={() => {
            setRenaming(null);
            list.reload();
          }}
        />
      ) : null}

      {creating ? (
        <CreateKnowledgeBaseDialog
          onClose={() => setCreating(false)}
          onCreated={() => {
            setCreating(false);
            refreshAll();
          }}
        />
      ) : null}
    </div>
  );
}

function RenameDialog({ kb, onClose, onSaved }: { kb: KnowledgeBase; onClose: () => void; onSaved: () => void }) {
  const [name, setName] = useState(kb.name);

  const handleSave = async () => {
    const next = name.trim();
    if (!next) {
      toast.error("请输入知识库名称");
      return;
    }
    if (next === kb.name) {
      onClose();
      return;
    }
    await renameKnowledgeBase(kb.id, next);
    toast.success("重命名成功");
    onSaved();
  };

  return (
    <FormDialog
      title="重命名知识库"
      description="修改知识库名称"
      className="sm:max-w-[420px]"
      onSave={handleSave}
      onClose={onClose}
    >
      <Field label="名称">
        <Input value={name} onChange={(event) => setName(event.target.value)} />
      </Field>
    </FormDialog>
  );
}
