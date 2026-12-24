import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { GitBranch, Search, X } from "lucide-react";
import { toast } from "sonner";

import { EditButton, FILTER_CONTROL_CLASS, ListState, PageHeader, Pagination, RefreshButton } from "@/components/admin/ListPage";
import { ConfirmDialog } from "@/components/common/ConfirmDialog";
import { OptionSelect } from "@/components/common/OptionSelect";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useSelection } from "@/hooks/useSelection";
import { cn } from "@/lib/utils";
import {
  batchDeleteIntentNodes,
  batchDisableIntentNodes,
  batchEnableIntentNodes,
  getIntentTree
} from "@/services/intentTreeService";
import { getKnowledgeBases } from "@/services/knowledgeService";
import { showError } from "@/utils/error";
import { flattenIntentTree, KIND, KINDS, LEVELS, parseExamples, type FlatIntentNode } from "./intentNode";

const ALL = "__ALL__";
const ROOT = "__ROOT__";
const NO_FILTER = { keyword: "", level: ALL, kind: ALL, status: ALL, parent: ALL };

const toOptions = (all: string, items: typeof LEVELS) => [
  { value: ALL, label: all },
  ...items.map(({ value, label }) => ({ value: String(value), label }))
];
const LEVEL_FILTERS = toOptions("全部层级", LEVELS);
const KIND_FILTERS = toOptions("全部类型", KINDS);
const STATUS_FILTERS = [
  { value: ALL, label: "全部状态" },
  { value: "enabled", label: "仅启用" },
  { value: "disabled", label: "仅禁用" }
];

const LEVEL_BADGES = [
  "border-[#91d5ff] bg-[#e6f7ff] text-[#1890FF]",
  "border-[#b7eb8f] bg-[#f6ffed] text-[#52C41A]",
  "border-[#ffd591] bg-[#fff7e6] text-[#FA8C16]"
];

const matches = (row: FlatIntentNode, filter: typeof NO_FILTER) => {
  const keyword = filter.keyword.trim().toLowerCase();
  if (keyword && !`${row.name} ${row.intentCode} ${row.id} ${row.pathText}`.toLowerCase().includes(keyword)) return false;
  if (filter.level !== ALL && row.level !== Number(filter.level)) return false;
  if (filter.kind !== ALL && row.kind !== Number(filter.kind)) return false;
  if (filter.status !== ALL && (row.enabled !== 0) !== (filter.status === "enabled")) return false;
  return filter.parent === ALL || (row.parentCode || ROOT) === filter.parent;
};

export function IntentListPage() {
  const navigate = useNavigate();
  const [rows, setRows] = useState<FlatIntentNode[]>([]);
  const [loading, setLoading] = useState(true);
  const [kbNames, setKbNames] = useState<Map<string, string>>(new Map());
  const [filter, setFilter] = useState(NO_FILTER);
  const [pageNo, setPageNo] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [submitting, setSubmitting] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setRows(flattenIntentTree(await getIntentTree()));
    } catch (error) {
      showError(error, "加载意图列表失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    getKnowledgeBases()
      .then((list) => setKbNames(new Map(list.map((kb) => [kb.collectionName, kb.name]))))
      .catch(console.error);
  }, [load]);

  const parentOptions = useMemo(
    () => [
      { value: ALL, label: "全部父节点" },
      { value: ROOT, label: "ROOT（根节点）" },
      ...rows.map((row) => ({ value: row.intentCode, label: row.pathText }))
    ],
    [rows]
  );

  const filtered = useMemo(() => rows.filter((row) => matches(row, filter)), [rows, filter]);
  const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const current = Math.min(pageNo, pages);
  const pageRows = filtered.slice((current - 1) * pageSize, current * pageSize);
  const selection = useSelection(pageRows.map((row) => row.id));
  const selectedIds = [...selection.selected];

  const patchFilter = (change: Partial<typeof NO_FILTER>) => {
    setFilter((prev) => ({ ...prev, ...change }));
    setPageNo(1);
  };

  const runBatch = async (name: string, action: (ids: string[]) => Promise<unknown>) => {
    setSubmitting(true);
    try {
      await action(selectedIds);
      toast.success(`已${name} ${selectedIds.length} 项`);
      selection.clear();
      await load();
    } catch (error) {
      showError(error, `批量${name}失败`);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="admin-page">
      <PageHeader title="意图列表" subtitle="支持多维筛选、分页查看和快速定位到意图树节点" />

      <div className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-white p-3 lg:flex-row lg:items-center">
        <div className="relative w-full lg:min-w-[280px] lg:max-w-[420px] lg:flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <Input
            value={filter.keyword}
            onChange={(event) => patchFilter({ keyword: event.target.value })}
            placeholder="搜索意图名称/ID..."
            aria-label="搜索意图名称或ID"
            className={cn("pl-10", FILTER_CONTROL_CLASS)}
          />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <OptionSelect
            aria-label="层级筛选"
            value={filter.level}
            options={LEVEL_FILTERS}
            onChange={(level) => patchFilter({ level })}
            className={cn("w-[136px]", FILTER_CONTROL_CLASS)}
          />
          <OptionSelect
            aria-label="类型筛选"
            value={filter.kind}
            options={KIND_FILTERS}
            onChange={(kind) => patchFilter({ kind })}
            className={cn("w-[136px]", FILTER_CONTROL_CLASS)}
          />
          <OptionSelect
            aria-label="状态筛选"
            value={filter.status}
            options={STATUS_FILTERS}
            onChange={(status) => patchFilter({ status })}
            className={cn("w-[136px]", FILTER_CONTROL_CLASS)}
          />
          <OptionSelect
            aria-label="父节点筛选"
            value={filter.parent}
            options={parentOptions}
            onChange={(parent) => patchFilter({ parent })}
            className={cn("w-[220px]", FILTER_CONTROL_CLASS)}
          />
          <RefreshButton
            className="h-10 gap-1.5 border-slate-200 px-3 text-sm"
            onClick={() => void load()}
            disabled={loading}
            spinning={loading}
          />
          <Button
            variant="outline"
            className="h-10 gap-1.5 border-rose-200 bg-rose-50 px-3 text-sm font-medium text-rose-700 hover:bg-rose-100 hover:text-rose-800"
            onClick={() => patchFilter(NO_FILTER)}
          >
            <X className="h-4 w-4" />
            清空筛选
          </Button>
        </div>
      </div>

      <Card className="overflow-hidden">
        <CardContent className="space-y-3 pt-4">
          {selectedIds.length > 0 ? (
            <div className="-mx-6 flex flex-wrap items-center justify-between gap-2 border-y border-slate-200/80 bg-slate-50 px-6 py-2">
              <span className="text-sm font-medium text-slate-700">已选 {selectedIds.length} 项</span>
              <div className="flex flex-wrap items-center gap-2">
                <Button size="sm" variant="outline" disabled={submitting} onClick={() => void runBatch("启用", batchEnableIntentNodes)}>
                  批量启用
                </Button>
                <Button size="sm" variant="outline" disabled={submitting} onClick={() => void runBatch("禁用", batchDisableIntentNodes)}>
                  批量禁用
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  className="text-destructive hover:text-destructive"
                  disabled={submitting}
                  onClick={() => setConfirmingDelete(true)}
                >
                  批量删除
                </Button>
              </div>
            </div>
          ) : null}

          <ListState
            loading={loading}
            empty={pageRows.length === 0 && (rows.length === 0 ? "暂无意图节点，请先在意图树配置中创建" : "没有匹配结果，请调整筛选条件")}
          >
            <Table className="min-w-[1280px] [&_td]:py-2 [&_th]:h-10 [&_th]:py-2">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[48px]">
                    <Checkbox
                      checked={selection.someSelected ? "indeterminate" : selection.allSelected}
                      onCheckedChange={selection.toggleAll}
                      aria-label="全选当前页"
                      disabled={submitting}
                    />
                  </TableHead>
                  <TableHead className="w-[300px]">意图节点</TableHead>
                  <TableHead className="w-[120px]">层级</TableHead>
                  <TableHead className="w-[120px]">类型</TableHead>
                  <TableHead className="w-[320px]">路径</TableHead>
                  <TableHead className="w-[220px]">关联资源</TableHead>
                  <TableHead className="w-[90px]">示例数</TableHead>
                  <TableHead className="w-[90px]">状态</TableHead>
                  <TableHead className="sticky right-0 z-20 w-[180px] bg-[#F9FAFB] shadow-[-1px_0_0_rgba(226,232,240,1)]">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {pageRows.map((row) => (
                  <TableRow key={row.id} className="group text-[13px] hover:!bg-slate-50">
                    <TableCell>
                      <Checkbox
                        checked={selection.selected.has(row.id)}
                        onCheckedChange={() => selection.toggle(row.id)}
                        aria-label={`选择 ${row.name}`}
                        disabled={submitting}
                      />
                    </TableCell>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        <span className="font-semibold text-slate-900">{row.name}</span>
                        <span className="rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-xs text-slate-600">
                          {row.intentCode}
                        </span>
                      </div>
                    </TableCell>
                    <TableCell>
                      <Badge variant="outline" className={cn("font-medium", LEVEL_BADGES[row.level])}>{LEVELS[row.level]?.label}</Badge>
                    </TableCell>
                    <TableCell>
                      <Badge variant={KINDS[row.kind ?? 0]?.badge}>{KINDS[row.kind ?? 0]?.label}</Badge>
                    </TableCell>
                    <TableCell>
                      <div className="flex flex-wrap items-center gap-1">
                        {row.path.map((node, index) => (
                          <span key={node.intentCode} className="inline-flex items-center gap-1">
                            {index > 0 ? <span className="text-slate-300">/</span> : null}
                            <button
                              type="button"
                              className={cn(
                                "rounded px-1.5 py-0.5 text-xs transition-colors",
                                node.intentCode === row.intentCode
                                  ? "bg-slate-100 font-medium text-slate-600 hover:bg-slate-200"
                                  : "text-slate-400 hover:bg-slate-100 hover:text-slate-600"
                              )}
                              onClick={() => navigate(`/admin/intent-tree?intentCode=${encodeURIComponent(node.intentCode)}`)}
                            >
                              {node.name}
                            </button>
                          </span>
                        ))}
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="space-y-1">
                        <Resources row={row} kbNames={kbNames} />
                        <p className="text-xs text-slate-400">TopK: {row.topK ?? "全局默认"}</p>
                      </div>
                    </TableCell>
                    <TableCell className="font-medium text-slate-700">{parseExamples(row.examples).length}</TableCell>
                    <TableCell>
                      <Badge
                        variant={row.enabled === 0 ? "secondary" : "default"}
                        className={cn(
                          "font-semibold",
                          row.enabled === 0
                            ? "border-[#d9d9d9] bg-[#fafafa] text-[#8c8c8c]"
                            : "border-[#b7eb8f] bg-[#f6ffed] text-[#52C41A]"
                        )}
                      >
                        {row.enabled === 0 ? "禁用" : "启用"}
                      </Badge>
                    </TableCell>
                    <TableCell className="sticky right-0 z-10 bg-white shadow-[-1px_0_0_rgba(226,232,240,1)] group-hover:bg-slate-50">
                      <div className="flex items-center gap-2">
                        <EditButton
                          aria-label={`编辑 ${row.name}`}
                          onClick={() => navigate(`/admin/intent-list/${row.id}/edit`)}
                        />
                        <Button
                          size="sm"
                          variant="ghost"
                          aria-label={`定位 ${row.name} 到意图树`}
                          onClick={() => navigate(`/admin/intent-tree?intentCode=${encodeURIComponent(row.intentCode)}`)}
                        >
                          <GitBranch className="mr-0.5 h-4 w-4" />
                          定位树
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </ListState>
        </CardContent>
      </Card>

      {filtered.length > 0 ? (
        <Pagination
          page={{ current, pages, total: filtered.length, size: pageSize }}
          onPageChange={setPageNo}
          onSizeChange={(size) => {
            setPageSize(size);
            setPageNo(1);
          }}
        />
      ) : null}

      <ConfirmDialog
        open={confirmingDelete}
        title="确认批量删除？"
        description={`将删除已选中的 ${selectedIds.length} 个意图节点，该操作不可恢复。`}
        confirmText="删除"
        danger
        onConfirm={() => void runBatch("删除", batchDeleteIntentNodes)}
        onClose={() => setConfirmingDelete(false)}
      />
    </div>
  );
}

/** 知识库节点列出前两个库，MCP 节点显示工具 ID */
function Resources({ row, kbNames }: { row: FlatIntentNode; kbNames: Map<string, string> }) {
  if (row.kind === KIND.SYSTEM) return <div className="text-sm text-slate-700">系统策略</div>;
  if (row.kind === KIND.MCP) return <div className="truncate text-sm text-slate-700" title={row.mcpToolId ?? ""}>{row.mcpToolId || "-"}</div>;
  const names = row.collectionNames.map((collection) => kbNames.get(collection) ?? collection);
  if (names.length === 0) return <span className="text-sm text-slate-400">-</span>;
  return (
    <div className="flex flex-wrap items-center gap-1" title={names.join("、")}>
      {names.slice(0, 2).map((name) => (
        <Badge key={name} variant="secondary" className="max-w-[9rem] truncate font-normal">{name}</Badge>
      ))}
      {names.length > 2 ? (
        <Badge variant="outline" className="font-normal text-slate-500">+{names.length - 2}</Badge>
      ) : null}
    </div>
  );
}
