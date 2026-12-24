import { useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronRight, Pencil, Plus, Trash2 } from "lucide-react";
import { useSearchParams } from "react-router-dom";

import { ListState, PageHeader, RefreshButton } from "@/components/admin/ListPage";
import { DeleteDialog } from "@/components/common/ConfirmDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import { deleteIntentNode, getIntentTree, type IntentNodeTree } from "@/services/intentTreeService";
import { getKnowledgeBases, type KnowledgeBase } from "@/services/knowledgeService";
import { showError } from "@/utils/error";
import { flattenIntentTree, KINDS, LEVELS, parseExamples } from "./intentNode";
import { IntentNodeForm } from "./IntentNodeForm";

function NodeBadges({ node }: { node: IntentNodeTree }) {
  const kind = KINDS[node.kind ?? 0];
  return (
    <>
      <Badge variant="outline">{LEVELS[node.level]?.label}</Badge>
      <Badge variant={kind?.badge}>{kind?.label}</Badge>
    </>
  );
}

function TreeNode({ node, depth = 0, selectedCode, onSelect }: {
  node: IntentNodeTree;
  depth?: number;
  selectedCode?: string;
  onSelect: (code: string) => void;
}) {
  const [expanded, setExpanded] = useState(true);
  const children = node.children ?? [];
  const Chevron = expanded ? ChevronDown : ChevronRight;
  return (
    <div>
      <div
        className={cn(
          "group flex cursor-pointer items-center justify-between rounded-xl px-3 py-2 transition-colors",
          selectedCode === node.intentCode ? "bg-slate-100 text-slate-900" : "hover:bg-slate-50"
        )}
        style={{ paddingLeft: `${depth * 16 + 12}px` }}
        onClick={() => onSelect(node.intentCode)}
      >
        <div className="flex items-center gap-2">
          {children.length > 0 ? (
            <button
              type="button"
              className="flex h-5 w-5 items-center justify-center rounded-md text-muted-foreground hover:text-foreground"
              onClick={(event) => {
                event.stopPropagation();
                setExpanded(!expanded);
              }}
              aria-label={expanded ? "收起节点" : "展开节点"}
            >
              <Chevron className="h-4 w-4" />
            </button>
          ) : (
            <span className="h-5 w-5" />
          )}
          <span className="text-sm font-medium text-foreground">{node.name}</span>
          <NodeBadges node={node} />
        </div>
        <span className="hidden truncate text-xs text-muted-foreground group-hover:inline">{node.intentCode}</span>
      </div>
      {expanded
        ? children.map((child) => (
            <TreeNode key={child.intentCode} node={child} depth={depth + 1} selectedCode={selectedCode} onSelect={onSelect} />
          ))
        : null}
    </div>
  );
}

export function IntentTreePage() {
  const [searchParams] = useSearchParams();
  const [tree, setTree] = useState<IntentNodeTree[]>([]);
  const [loading, setLoading] = useState(true);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([]);
  const [selectedCode, setSelectedCode] = useState(searchParams.get("intentCode"));
  // node 为空是新建，parent 是新节点挂在谁下面
  const [dialog, setDialog] = useState<{ node: IntentNodeTree | null; parent: IntentNodeTree | null } | null>(null);
  const [deleting, setDeleting] = useState<IntentNodeTree | null>(null);

  const loadTree = useCallback(async () => {
    setLoading(true);
    try {
      setTree(await getIntentTree());
    } catch (error) {
      showError(error, "加载意图树失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadTree();
    getKnowledgeBases().then(setKnowledgeBases).catch(console.error);
  }, [loadTree]);

  // 没选过，或选中的已经删了，就看第一个
  const selected = flattenIntentTree(tree).find((node) => node.intentCode === selectedCode) ?? tree[0];

  return (
    <div className="admin-page">
      <PageHeader title="意图树配置" subtitle="配置意图层级、类型和节点关系">
        <RefreshButton onClick={() => void loadTree()} />
        <Button className="admin-primary-gradient" onClick={() => setDialog({ node: null, parent: null })}>
          <Plus className="mr-2 h-4 w-4" />
          新建根节点
        </Button>
      </PageHeader>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
        <Card>
          <CardHeader>
            <CardTitle>意图树结构</CardTitle>
            <CardDescription>点击节点查看详情或进行编辑</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {/* 刷新时保留原来的树，展开状态和滚动位置才不会丢 */}
            <ListState loading={loading && tree.length === 0} empty={tree.length === 0 && "暂无节点，请先创建"}>
              {tree.map((node) => (
                <TreeNode key={node.intentCode} node={node} selectedCode={selected?.intentCode} onSelect={setSelectedCode} />
              ))}
            </ListState>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>节点详情</CardTitle>
            <CardDescription>查看并管理当前选择的节点</CardDescription>
          </CardHeader>
          <CardContent>
            {selected ? (
              <NodeDetail
                node={selected}
                knowledgeBases={knowledgeBases}
                onAddChild={() => setDialog({ node: null, parent: selected })}
                onEdit={() => setDialog({ node: selected, parent: null })}
                onDelete={() => setDeleting(selected)}
              />
            ) : (
              <div className="py-8 text-center text-muted-foreground">请选择左侧节点</div>
            )}
          </CardContent>
        </Card>
      </div>

      {dialog ? (
        <Dialog open onOpenChange={() => setDialog(null)}>
          <DialogContent className="sidebar-scroll max-h-[85vh] overflow-y-auto sm:max-w-[640px]">
            <DialogHeader>
              <DialogTitle>{dialog.node ? "编辑意图节点" : "新建意图节点"}</DialogTitle>
              <DialogDescription>{dialog.node ? "更新节点基础信息" : "配置意图节点的层级、类型与描述信息"}</DialogDescription>
            </DialogHeader>
            <IntentNodeForm
              {...dialog}
              tree={tree}
              knowledgeBases={knowledgeBases}
              onCancel={() => setDialog(null)}
              onSaved={() => {
                setDialog(null);
                void loadTree();
              }}
            />
          </DialogContent>
        </Dialog>
      ) : null}

      <DeleteDialog
        target={deleting}
        title="确认删除节点？"
        description={(node) => `节点 [${node.name}] 将被永久删除，无法恢复。`}
        remove={(node) => deleteIntentNode(node.id)}
        onDeleted={() => void loadTree()}
        onClose={() => setDeleting(null)}
      />
    </div>
  );
}

function NodeDetail({ node, knowledgeBases, onAddChild, onEdit, onDelete }: {
  node: IntentNodeTree;
  knowledgeBases: KnowledgeBase[];
  onAddChild: () => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const examples = parseExamples(node.examples);
  const kbNameOf = (collection: string) =>
    knowledgeBases.find((kb) => kb.collectionName === collection)?.name ?? collection;
  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-semibold text-foreground">{node.name}</h2>
            <NodeBadges node={node} />
            <Badge variant={node.enabled === 0 ? "secondary" : "default"}>{node.enabled === 0 ? "停用" : "启用"}</Badge>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">{node.intentCode}</p>
        </div>
        <div className="flex flex-col gap-2">
          <Button size="sm" onClick={onAddChild}>
            <Plus className="mr-2 h-4 w-4" />
            新建子节点
          </Button>
          <Button size="sm" variant="outline" onClick={onEdit}>
            <Pencil className="mr-2 h-4 w-4" />
            编辑节点
          </Button>
          <Button size="sm" variant="ghost" className="text-destructive hover:text-destructive" onClick={onDelete}>
            <Trash2 className="mr-2 h-4 w-4" />
            删除节点
          </Button>
        </div>
      </div>

      <div className="space-y-2 text-sm">
        <div className="flex items-center justify-between">
          <span className="text-muted-foreground">父节点</span>
          <span>{node.parentCode || "ROOT"}</span>
        </div>
        <div className="flex items-center justify-between">
          <span className="text-muted-foreground">排序</span>
          <span>{node.sortOrder ?? 0}</span>
        </div>
        <div className="flex items-start justify-between gap-3">
          <span className="shrink-0 text-muted-foreground">知识库</span>
          <div className="flex max-w-[75%] flex-wrap justify-end gap-1">
            {node.collectionNames.length === 0 ? <span className="text-muted-foreground">-</span> : null}
            {node.collectionNames.map((collection) => (
              <Badge key={collection} variant="secondary" className="max-w-[12rem] truncate font-normal" title={collection}>
                {kbNameOf(collection)}
              </Badge>
            ))}
          </div>
        </div>
        <div className="flex items-center justify-between">
          <span className="text-muted-foreground">节点 TopK</span>
          <span>{node.topK ?? "默认（全局）"}</span>
        </div>
      </div>

      <div>
        <p className="text-sm font-medium">描述</p>
        <p className="mt-1 text-sm text-muted-foreground">{node.description || "暂无描述"}</p>
      </div>

      <div>
        <p className="text-sm font-medium">示例问题</p>
        <div className="mt-2 flex flex-wrap gap-2">
          {examples.length === 0 ? <span className="text-sm text-muted-foreground">暂无示例</span> : null}
          {examples.map((example) => (
            <Badge key={example} variant="secondary">{example}</Badge>
          ))}
        </div>
      </div>
    </div>
  );
}
