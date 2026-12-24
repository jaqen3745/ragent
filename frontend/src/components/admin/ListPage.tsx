import { useState, type ReactNode } from "react";
import { Pencil, RefreshCw, Trash2 } from "lucide-react";

import { OptionSelect } from "@/components/common/OptionSelect";
import { Button, type ButtonProps } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

/** 筛选栏里的下拉和输入框：高度统一，聚焦时不加粗边框 */
export const FILTER_CONTROL_CLASS =
  "h-10 border-slate-200 text-sm focus:ring-0 focus:ring-offset-0 focus-visible:border-slate-200 focus-visible:ring-0 focus-visible:ring-offset-0 data-[state=open]:border-slate-200 data-[state=open]:ring-0";

/** 管理页的标题栏，操作按钮放 children。singleLine 时标题放不下就省略，不换行 */
export function PageHeader({ title, subtitle, children, className, singleLine }: {
  title: ReactNode;
  subtitle: ReactNode;
  children?: ReactNode;
  className?: string;
  singleLine?: boolean;
}) {
  return (
    <div className={cn("admin-page-header", className)}>
      <div className="min-w-0">
        <h1 className={cn("admin-page-title", singleLine && "truncate")}>{title}</h1>
        <p className={cn("admin-page-subtitle", singleLine && "truncate")}>{subtitle}</p>
      </div>
      {children ? <div className="admin-page-actions">{children}</div> : null}
    </div>
  );
}

/** 搜索框加按钮，回车也能搜 */
export function SearchBox({ placeholder, onSearch, initialValue = "", className }: {
  placeholder: string;
  onSearch: (keyword: string) => void;
  initialValue?: string;
  className?: string;
}) {
  const [value, setValue] = useState(initialValue);
  const search = () => onSearch(value.trim());
  return (
    <>
      <Input
        value={value}
        onChange={(event) => setValue(event.target.value)}
        onKeyDown={(event) => event.key === "Enter" && search()}
        placeholder={placeholder}
        className={className}
      />
      <Button variant="outline" onClick={search}>
        搜索
      </Button>
    </>
  );
}

export function RefreshButton({ onClick, spinning, ...props }: ButtonProps & { spinning?: boolean }) {
  return (
    <Button variant="outline" onClick={onClick} {...props}>
      <RefreshCw className={cn("mr-2 h-4 w-4", spinning && "animate-spin")} />
      刷新
    </Button>
  );
}

/** 取数中和没有数据时顶替表格 */
export function ListState({ loading, empty, children }: { loading: boolean; empty: string | false; children: ReactNode }) {
  if (!loading && !empty) return <>{children}</>;
  return <div className="py-8 text-center text-muted-foreground">{loading ? "加载中..." : empty}</div>;
}

export function EditButton(props: ButtonProps) {
  return (
    <Button variant="outline" size="sm" {...props}>
      <Pencil className="mr-0.5 h-4 w-4" />
      编辑
    </Button>
  );
}

export function DeleteButton(props: ButtonProps) {
  return (
    <Button variant="ghost" size="sm" className="text-destructive hover:text-destructive" {...props}>
      <Trash2 className="mr-0.5 h-4 w-4" />
      删除
    </Button>
  );
}

const PAGE_SIZE_OPTIONS = [10, 20, 50].map((size) => ({ value: size, label: `${size} 条` }));

/** 分页条。传了 onSizeChange 就多出每页条数、首页和末页 */
export function Pagination({ page, onPageChange, onSizeChange }: {
  page: { current: number; pages: number; total: number; size: number } | null;
  onPageChange: (pageNo: number) => void;
  onSizeChange?: (size: number) => void;
}) {
  if (!page) return null;
  const { current, total, size } = page;
  const pages = Math.max(1, page.pages);
  const button = (label: string, target: number, disabled: boolean) => (
    <Button variant="outline" size="sm" onClick={() => onPageChange(target)} disabled={disabled}>
      {label}
    </Button>
  );
  return (
    <div className="mt-4 flex flex-wrap items-center justify-between gap-2 text-sm text-slate-500">
      <span>
        共 {total} 条{onSizeChange ? `，显示 ${Math.min((current - 1) * size + 1, total)}-${Math.min(current * size, total)}` : ""}
      </span>
      <div className="flex flex-wrap items-center gap-2">
        {onSizeChange ? (
          <>
            <span>每页</span>
            <OptionSelect value={size} options={PAGE_SIZE_OPTIONS} onChange={onSizeChange} className="h-8 w-[92px]" />
            {button("首页", 1, current <= 1)}
          </>
        ) : null}
        {button("上一页", current - 1, current <= 1)}
        <span>
          {current} / {pages}
        </span>
        {button("下一页", current + 1, current >= pages)}
        {onSizeChange ? button("末页", pages, current >= pages) : null}
      </div>
    </div>
  );
}
