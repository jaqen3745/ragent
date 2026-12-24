import { useMemo, useState } from "react";
import { format } from "date-fns";
import {
  Boxes,
  Database,
  Eye,
  FileText,
  MessagesSquare,
  Network,
  Orbit,
  ScrollText,
  Search,
  ShieldCheck,
  Sparkles,
  Tags,
  User,
  Workflow,
  XCircle,
  type LucideIcon
} from "lucide-react";
import { Prism as SyntaxHighlighter } from "react-syntax-highlighter";
import { oneLight } from "react-syntax-highlighter/dist/esm/styles/prism";

import { FILTER_CONTROL_CLASS, ListState, PageHeader, Pagination } from "@/components/admin/ListPage";
import { CopyButton } from "@/components/common/CopyButton";
import { OptionSelect } from "@/components/common/OptionSelect";
import { RelativeTime } from "@/components/RelativeTime";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { usePagedList } from "@/hooks/usePagedList";
import { cn } from "@/lib/utils";
import {
  getBizChangeLog,
  getBizChangeLogsPage,
  type BizChangeLog
} from "@/services/bizChangeLogService";
import { showError } from "@/utils/error";
import { formatBytes } from "@/utils/format";

const ALL = "__all__";

/** 默认查最近一个月 */
const defaultFilters = () => {
  const begin = new Date();
  begin.setMonth(begin.getMonth() - 1);
  return {
    bizType: ALL,
    operationType: ALL,
    success: ALL,
    bizId: "",
    operatorName: "",
    beginDate: format(begin, "yyyy-MM-dd"),
    endDate: format(new Date(), "yyyy-MM-dd")
  };
};

type Filters = ReturnType<typeof defaultFilters>;

const fetchPage = (current: number, size: number, filters: Filters) => {
  const picked = (value: string) => (value === ALL ? undefined : value);
  return getBizChangeLogsPage({
    current,
    size,
    bizType: picked(filters.bizType),
    operationType: picked(filters.operationType),
    success: picked(filters.success),
    bizId: filters.bizId.trim() || undefined,
    operatorName: filters.operatorName.trim() || undefined,
    beginTime: filters.beginDate ? `${filters.beginDate} 00:00:00` : undefined,
    endTime: filters.endDate ? `${filters.endDate} 23:59:59` : undefined
  });
};

const SUCCESS_FILTERS = [
  { value: ALL, label: "全部结果" },
  { value: "true", label: "成功" },
  { value: "false", label: "失败" }
];

const BIZ_TYPE_OPTIONS = [
  { value: "AGENT_PROFILE", label: "智能体" },
  { value: "AGENT_SKILL", label: "技能" },
  { value: "KNOWLEDGE_BASE", label: "知识库" },
  { value: "KNOWLEDGE_DOCUMENT", label: "文档" },
  { value: "KNOWLEDGE_CHUNK", label: "文档分块" },
  { value: "INGESTION_PIPELINE", label: "数据通道" },
  { value: "INTENT_TREE", label: "意图树" },
  { value: "QUERY_TERM_MAPPING", label: "关键词映射" },
  { value: "SAMPLE_QUESTION", label: "示例问题" },
  { value: "USER", label: "用户" }
];

const OPERATION_OPTIONS = [
  { value: "CREATE", label: "新增" },
  { value: "UPDATE", label: "修改" },
  { value: "DELETE", label: "删除" },
  { value: "ENABLE", label: "启用" },
  { value: "DISABLE", label: "禁用" },
  { value: "RUN", label: "执行" }
];

const BIZ_TYPE_FILTERS = [{ value: ALL, label: "全部业务" }, ...BIZ_TYPE_OPTIONS];
const OPERATION_FILTERS = [{ value: ALL, label: "全部操作" }, ...OPERATION_OPTIONS];

const DETAIL_TABS = [
  { key: "diff", label: "差异" },
  { key: "before", label: "变更前" },
  { key: "after", label: "变更后" },
  { key: "context", label: "上下文" }
] as const;

type DetailTab = (typeof DETAIL_TABS)[number]["key"];

type DiffItem = {
  field?: string;
  before?: unknown;
  after?: unknown;
};

const labelOf = (options: { value: string; label: string }[], value?: string | null) => {
  return options.find((item) => item.value === value)?.label || value || "-";
};

const operatorOf = (log: BizChangeLog) => log.operatorName || log.operatorId || "-";

const parseJson = (value?: string | null): unknown => {
  if (!value) return null;
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
};

// 业务类型的图标与配色，让业务列更有辨识度也更大气
const BIZ_TYPE_META: Record<string, { icon: LucideIcon; className: string }> = {
  // 跟 AgentAvatar 的 orbit-indigo 预设对齐，别单独挑图标和配色
  AGENT_PROFILE: { icon: Orbit, className: "bg-[#eef2ff] text-[#6366F1]" },
  // 技能挂在智能体名下，取 AgentAvatar 的 sparkles-violet 预设，与智能体的靛蓝同族又能分开
  AGENT_SKILL: { icon: Sparkles, className: "bg-[#f5f3ff] text-[#8B5CF6]" },
  KNOWLEDGE_BASE: { icon: Database, className: "bg-[#e6f7ff] text-[#1890FF]" },
  KNOWLEDGE_DOCUMENT: { icon: FileText, className: "bg-[#f0f5ff] text-[#2F54EB]" },
  KNOWLEDGE_CHUNK: { icon: Boxes, className: "bg-[#e6fffb] text-[#13C2C2]" },
  INGESTION_PIPELINE: { icon: Workflow, className: "bg-[#fff7e6] text-[#FA8C16]" },
  INTENT_TREE: { icon: Network, className: "bg-[#f9f0ff] text-[#722ED1]" },
  QUERY_TERM_MAPPING: { icon: Tags, className: "bg-[#fff0f6] text-[#EB2F96]" },
  SAMPLE_QUESTION: { icon: MessagesSquare, className: "bg-[#f6ffed] text-[#52C41A]" },
  USER: { icon: User, className: "bg-[#fff2e8] text-[#FA541C]" }
};

// 操作类型使用语义化配色，与结果列的圆点样式区分开
const operationBadgeClass = (operationType?: string | null) => {
  switch (operationType) {
    case "CREATE":
    case "ENABLE":
      return "border-[#b7eb8f] bg-[#f6ffed] text-[#52C41A]";
    case "UPDATE":
      return "border-[#91d5ff] bg-[#e6f7ff] text-[#1890FF]";
    case "DELETE":
      return "border-[#ffa39e] bg-[#fff1f0] text-[#F5222D]";
    case "DISABLE":
      return "border-[#d9d9d9] bg-[#fafafa] text-[#8c8c8c]";
    case "RUN":
      return "border-[#ffd591] bg-[#fff7e6] text-[#FA8C16]";
    default:
      return "border-slate-200 bg-slate-50 text-slate-600";
  }
};

function BizTypeCell({ bizType }: { bizType?: string | null }) {
  const meta = (bizType && BIZ_TYPE_META[bizType]) || { icon: Boxes, className: "bg-slate-100 text-slate-500" };
  const Icon = meta.icon;
  return (
    <div className="flex items-center gap-2.5">
      <span className={cn("flex h-8 w-8 shrink-0 items-center justify-center rounded-lg", meta.className)}>
        <Icon className="h-[18px] w-[18px]" />
      </span>
      <span className="font-medium text-slate-700">{labelOf(BIZ_TYPE_OPTIONS, bizType)}</span>
    </div>
  );
}

// 尝试把「看起来像 JSON 的字符串」解析成对象/数组，只认 {} 与 []，避免把 "123"、"true" 这类误判
const parseEmbeddedJson = (value: string): unknown | undefined => {
  const trimmed = value.trim();
  if (trimmed.length < 2) return undefined;
  const first = trimmed[0];
  const last = trimmed[trimmed.length - 1];
  if (!((first === "{" && last === "}") || (first === "[" && last === "]"))) {
    return undefined;
  }
  try {
    const parsed = JSON.parse(trimmed);
    return parsed !== null && typeof parsed === "object" ? parsed : undefined;
  } catch {
    return undefined;
  }
};

// 字段值本身是 JSON 字符串时先解出来，统一按结构渲染
const normalizeJsonValue = (value: unknown): unknown => {
  if (typeof value === "string") {
    const embedded = parseEmbeddedJson(value);
    return embedded === undefined ? value : embedded;
  }
  return value;
};

// 是否需要独占一块缩进展开（非空对象/数组）
const isExpandable = (value: unknown): boolean =>
  value !== null &&
  typeof value === "object" &&
  (Array.isArray(value) ? value.length > 0 : Object.keys(value).length > 0);

// 按 JSON 值类型着色的标量渲染
function JsonScalar({ value }: { value: unknown }) {
  if (value === null || value === undefined) {
    return <span className="italic text-slate-400">null</span>;
  }
  if (typeof value === "string") {
    return <span className="whitespace-pre-wrap break-all text-emerald-700">{value === "" ? '""' : value}</span>;
  }
  if (typeof value === "number") {
    return <span className="text-blue-600">{value}</span>;
  }
  if (typeof value === "boolean") {
    return <span className="text-purple-600">{String(value)}</span>;
  }
  return <span className="text-slate-700">{String(value)}</span>;
}

// 常规 JSON 树渲染，键值分明、嵌套缩进，字段里内嵌的 JSON 字符串也会递归展开
function JsonView({ data }: { data: unknown }) {
  const value = normalizeJsonValue(data);
  if (value === null || typeof value !== "object") {
    return <JsonScalar value={value} />;
  }
  if (Array.isArray(value)) {
    if (value.length === 0) {
      return <span className="text-slate-400">[]</span>;
    }
    return (
      <div className="space-y-1.5 border-l border-slate-200 pl-3">
        {value.map((item, index) => (
          <div key={index} className="flex gap-2">
            <span className="shrink-0 text-slate-400">{index}</span>
            <div className="min-w-0 flex-1">
              <JsonView data={item} />
            </div>
          </div>
        ))}
      </div>
    );
  }
  const entries = Object.entries(value as Record<string, unknown>);
  if (entries.length === 0) {
    return <span className="text-slate-400">{"{}"}</span>;
  }
  return (
    <div className="space-y-1.5">
      {entries.map(([key, val]) => {
        const nested = isExpandable(normalizeJsonValue(val));
        return (
          <div key={key} className={nested ? "space-y-1" : "flex gap-2"}>
            <span className="shrink-0 font-medium text-slate-500">{key}</span>
            <div className={nested ? "pl-3" : "min-w-0 flex-1"}>
              <JsonView data={val} />
            </div>
          </div>
        );
      })}
    </div>
  );
}

function ChangeDiffTable({ detail }: { detail: BizChangeLog }) {
  const diffItems = useMemo(() => {
    const parsed = parseJson(detail.changeDiff) as DiffItem[] | null;
    return Array.isArray(parsed) ? parsed : [];
  }, [detail.changeDiff]);

  if (diffItems.length === 0) {
    return <div className="py-8 text-center text-sm text-slate-500">没有字段差异</div>;
  }

  return (
    <div className="max-h-[440px] overflow-auto rounded-lg border border-slate-200">
      <Table className="min-w-[760px]">
        <TableHeader>
          <TableRow>
            <TableHead className="w-[220px]">字段</TableHead>
            <TableHead>变更前</TableHead>
            <TableHead>变更后</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {diffItems.map((item, index) => (
            <TableRow key={`${item.field || "field"}-${index}`}>
              <TableCell className="font-mono text-xs text-slate-600">{item.field || "/"}</TableCell>
              <TableCell className="max-w-[260px] break-words font-mono text-xs">
                <JsonView data={item.before} />
              </TableCell>
              <TableCell className="max-w-[260px] break-words font-mono text-xs">
                <JsonView data={item.after} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

// 变更前/后快照渲染成可整段复制的原始 JSON：语法高亮 + 行号，方便复制出去协助排查
function JsonCodeBlock({ value }: { value?: string | null }) {
  const text = useMemo(() => {
    const parsed = parseJson(value);
    if (parsed === null || parsed === undefined || parsed === "") return "";
    return typeof parsed === "string" ? parsed : JSON.stringify(parsed, null, 2);
  }, [value]);

  if (!text) {
    return (
      <div className="rounded-lg border border-dashed border-slate-200 py-12 text-center text-sm text-slate-400">
        暂无快照数据
      </div>
    );
  }

  const lineCount = text.split("\n").length;
  const byteSize = new Blob([text]).size;

  return (
    <div className="overflow-hidden rounded-lg border border-slate-200 bg-white">
      <div className="flex items-center justify-between border-b border-slate-200 px-3 py-1.5">
        <span className="font-mono text-[11px] font-medium text-slate-400">
          {"{}"} JSON · {lineCount} 行 · {formatBytes(byteSize)}
        </span>
        <CopyButton value={text} label="复制" className="h-7 px-2 text-xs text-slate-500 hover:text-slate-800" />
      </div>
      <div className="max-h-[440px] overflow-auto">
        <SyntaxHighlighter
          language="json"
          style={oneLight}
          PreTag="div"
          showLineNumbers
          customStyle={{
            margin: 0,
            padding: "0.75rem 1rem",
            background: "transparent",
            fontSize: "13px",
            lineHeight: "1.5"
          }}
          codeTagProps={{ style: { background: "transparent" } }}
          lineNumberStyle={{ minWidth: "2.5em", color: "#cbd5e1" }}
        >
          {text}
        </SyntaxHighlighter>
      </div>
    </div>
  );
}

function ContextPanel({ detail }: { detail: BizChangeLog }) {
  const rows = [
    ["业务类型", labelOf(BIZ_TYPE_OPTIONS, detail.bizType)],
    ["业务 ID", detail.bizId],
    ["操作类型", labelOf(OPERATION_OPTIONS, detail.operationType)],
    ["操作人", operatorOf(detail)],
    ["角色", detail.operatorRole || "-"],
    ["IP", detail.ip || "-"],
    ["类名", detail.className || "-"],
    ["方法", detail.methodName || "-"],
    ["User-Agent", detail.userAgent || "-"]
  ];
  return (
    <div className="grid gap-2 rounded-lg border border-slate-200 p-4 text-sm">
      {rows.map(([label, value]) => (
        <div key={label} className="grid grid-cols-[96px_1fr] gap-3">
          <span className="text-slate-500">{label}</span>
          <span className="min-w-0 break-words font-medium text-slate-800">{value}</span>
        </div>
      ))}
    </div>
  );
}

export function BizChangeLogPage() {
  const [filters, setFilters] = useState(defaultFilters);
  const [initialFilters] = useState(filters);
  const list = usePagedList(fetchPage, initialFilters, "加载变更审计日志失败");
  const [opened, setOpened] = useState<{ detail: BizChangeLog; tab: DetailTab } | null>(null);
  const patch = (change: Partial<Filters>) => setFilters((prev) => ({ ...prev, ...change }));
  const search = () => list.search(filters);

  const openDetail = async (id: string, tab: DetailTab) => {
    try {
      setOpened({ detail: await getBizChangeLog(id), tab });
    } catch (error) {
      showError(error, "加载审计详情失败");
    }
  };

  const handleReset = () => {
    const next = defaultFilters();
    setFilters(next);
    list.search(next);
  };

  return (
    <div className="admin-page">
      <PageHeader title="变更审计" subtitle="查看业务数据的新增、修改、删除、启用与禁用记录" />

      <form
        className="flex flex-col gap-2 rounded-xl border border-slate-200 bg-white p-3 lg:flex-row lg:flex-wrap lg:items-center"
        onSubmit={(event) => {
          event.preventDefault();
          search();
        }}
      >
        <OptionSelect
          aria-label="业务类型筛选"
          value={filters.bizType}
          options={BIZ_TYPE_FILTERS}
          onChange={(bizType) => patch({ bizType })}
          className={cn("w-[136px]", FILTER_CONTROL_CLASS)}
        />
        <OptionSelect
          aria-label="操作类型筛选"
          value={filters.operationType}
          options={OPERATION_FILTERS}
          onChange={(operationType) => patch({ operationType })}
          className={cn("w-[120px]", FILTER_CONTROL_CLASS)}
        />
        <OptionSelect
          aria-label="结果筛选"
          value={filters.success}
          options={SUCCESS_FILTERS}
          onChange={(success) => patch({ success })}
          className={cn("w-[112px]", FILTER_CONTROL_CLASS)}
        />
        <Input
          className={cn("w-[188px]", FILTER_CONTROL_CLASS)}
          value={filters.bizId}
          onChange={(event) => patch({ bizId: event.target.value })}
          placeholder="业务 ID"
        />
        <Input
          className={cn("w-[144px]", FILTER_CONTROL_CLASS)}
          value={filters.operatorName}
          onChange={(event) => patch({ operatorName: event.target.value })}
          placeholder="操作人"
        />
        <div className="flex h-10 items-center rounded-md border border-slate-200 bg-white px-2 transition-colors focus-within:border-slate-300">
          <input
            type="date"
            aria-label="开始日期"
            value={filters.beginDate}
            max={filters.endDate || undefined}
            onChange={(event) => patch({ beginDate: event.target.value })}
            className="w-[116px] bg-transparent px-1 text-sm text-slate-600 focus:outline-none"
          />
          <span className="px-0.5 text-slate-300">~</span>
          <input
            type="date"
            aria-label="结束日期"
            value={filters.endDate}
            min={filters.beginDate || undefined}
            onChange={(event) => patch({ endDate: event.target.value })}
            className="w-[116px] bg-transparent px-1 text-sm text-slate-600 focus:outline-none"
          />
        </div>
        <div className="flex items-center gap-2">
          <Button type="submit" className="admin-primary-gradient h-10 px-4">
            <Search className="mr-1.5 h-4 w-4" />
            查询
          </Button>
          <Button type="button" variant="outline" className="h-10 border-slate-200 px-4" onClick={handleReset}>
            重置
          </Button>
        </div>
      </form>

      <Card className="overflow-hidden">
        <CardContent className="pt-4">
          <ListState loading={list.loading} empty={list.records.length === 0 && "暂无变更审计日志"}>
            <Table className="min-w-[1300px] [&_td]:py-2 [&_th]:h-10 [&_th]:py-2">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[140px]">业务</TableHead>
                  <TableHead className="w-[180px]">业务 ID</TableHead>
                  <TableHead className="w-[100px]">操作</TableHead>
                  <TableHead className="w-[320px]">描述</TableHead>
                  <TableHead className="w-[140px]">操作人</TableHead>
                  <TableHead className="w-[90px]">结果</TableHead>
                  <TableHead className="w-[150px]">时间</TableHead>
                  <TableHead className="sticky right-0 z-20 w-[168px] bg-[#F9FAFB] shadow-[-1px_0_0_rgba(226,232,240,1)]">详情</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.records.map((item) => (
                  <TableRow key={item.id} className="group text-[13px] hover:!bg-slate-50">
                    <TableCell><BizTypeCell bizType={item.bizType} /></TableCell>
                    <TableCell className="font-mono text-xs text-slate-600">{item.bizId}</TableCell>
                    <TableCell>
                      <Badge variant="outline" className={cn("font-medium", operationBadgeClass(item.operationType))}>
                        {labelOf(OPERATION_OPTIONS, item.operationType)}
                      </Badge>
                    </TableCell>
                    <TableCell className="max-w-[320px] truncate text-slate-700" title={item.actionDesc || ""}>
                      {item.actionDesc || "-"}
                    </TableCell>
                    <TableCell>
                      <span className="block truncate text-slate-700" title={operatorOf(item)}>{operatorOf(item)}</span>
                    </TableCell>
                    <TableCell>
                      <span className="inline-flex items-center gap-1.5">
                        <span className={cn("h-1.5 w-1.5 rounded-full", item.success ? "bg-[#52C41A]" : "bg-[#F5222D]")} />
                        <span className="text-slate-700">{item.success ? "成功" : "失败"}</span>
                      </span>
                    </TableCell>
                    <TableCell><RelativeTime value={item.createTime} /></TableCell>
                    <TableCell className="sticky right-0 z-10 bg-white shadow-[-1px_0_0_rgba(226,232,240,1)] group-hover:bg-slate-50">
                      <div className="flex items-center gap-2">
                        <Button
                          size="sm"
                          variant="outline"
                          title="查看变更差异"
                          onClick={() => void openDetail(item.id, "diff")}
                        >
                          <Eye className="h-4 w-4" />
                          详情
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          title="查看操作上下文"
                          onClick={() => void openDetail(item.id, "context")}
                        >
                          <ScrollText className="h-4 w-4" />
                          上下文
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

      {list.page?.total ? <Pagination page={list.page} onPageChange={list.setPageNo} onSizeChange={list.setPageSize} /> : null}

      {opened ? <DetailDialog {...opened} onClose={() => setOpened(null)} /> : null}
    </div>
  );
}

function DetailDialog({ detail, tab: initialTab, onClose }: { detail: BizChangeLog; tab: DetailTab; onClose: () => void }) {
  const [tab, setTab] = useState(initialTab);

  return (
    <Dialog open onOpenChange={onClose}>
      <DialogContent className="max-h-[85vh] max-w-[980px] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <ShieldCheck className="h-5 w-5 text-indigo-500" />
            审计详情
          </DialogTitle>
          <DialogDescription>
            {labelOf(BIZ_TYPE_OPTIONS, detail.bizType)} · {detail.bizId}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          {detail.success ? null : (
            <div className="flex items-start gap-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
              <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <span className="min-w-0 break-words">{detail.errorMessage || "操作失败"}</span>
            </div>
          )}
          <div className="inline-flex items-center gap-1 rounded-lg bg-slate-100 p-1">
            {DETAIL_TABS.map(({ key, label }) => (
              <button
                key={key}
                type="button"
                onClick={() => setTab(key)}
                className={cn(
                  "rounded-md px-3 py-1.5 text-sm font-medium",
                  tab === key ? "bg-white text-slate-900 shadow-sm" : "text-slate-500 transition-colors hover:text-slate-800"
                )}
              >
                {label}
              </button>
            ))}
          </div>
          {tab === "diff" ? <ChangeDiffTable detail={detail} /> : null}
          {tab === "before" ? <JsonCodeBlock value={detail.beforeSnapshot} /> : null}
          {tab === "after" ? <JsonCodeBlock value={detail.afterSnapshot} /> : null}
          {tab === "context" ? <ContextPanel detail={detail} /> : null}
        </div>
      </DialogContent>
    </Dialog>
  );
}
