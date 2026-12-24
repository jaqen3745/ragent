/**
 * 概览页的路由入口：只做取数和报错，正文在 AgentDashboard
 */
import { useEffect } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";

import { AgentDashboard } from "./AgentDashboard";
import { DashboardHeader, LoadingBlock, useDashboardData } from "./DashboardCommon";

export function DashboardPage() {
  const {
    timeWindow,
    setTimeWindow,
    loading,
    error,
    lastUpdated,
    overview,
    performance,
    trends,
    refresh
  } = useDashboardData();

  useEffect(() => {
    if (error) toast.error(error);
  }, [error]);

  return (
      <div className="admin-page dashboard-page dashboard-page--agent">
        <DashboardHeader
            timeWindow={timeWindow}
            lastUpdated={lastUpdated}
            loading={loading}
            onRefresh={() => void refresh()}
            onTimeWindowChange={setTimeWindow}
        />

        {error && <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
          <span>{error}。{overview ? "已显示可用的概览，趋势可稍后重试。" : "统计暂不可用，请刷新重试。"}</span>
          <Button variant="ghost" size="sm" onClick={() => void refresh()} disabled={loading}>重新加载</Button>
        </div>}

        {loading && !overview ? <div role="status" aria-label="正在加载统计" className="space-y-4">
          <LoadingBlock className="h-[128px]" /><LoadingBlock className="h-[300px]" />
        </div> : overview && performance ? <>
        <AgentDashboard
            overview={overview}
            performance={performance}
            trends={trends}
            timeWindow={timeWindow}
            loading={loading}
        />
        </> : null}
      </div>
  );
}
