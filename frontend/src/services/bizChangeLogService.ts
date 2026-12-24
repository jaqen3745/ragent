import { api, type PageResult } from "@/services/api";

export interface BizChangeLog {
  id: string;
  bizType: string;
  bizId: string;
  operationType: string;
  actionDesc?: string | null;
  beforeSnapshot?: string | null;
  afterSnapshot?: string | null;
  changeDiff?: string | null;
  operatorId?: string | null;
  operatorName?: string | null;
  operatorRole?: string | null;
  success: boolean;
  errorMessage?: string | null;
  className?: string | null;
  methodName?: string | null;
  ip?: string | null;
  userAgent?: string | null;
  createTime?: string | null;
}

export interface BizChangeLogQuery {
  current: number;
  size: number;
  bizType?: string;
  operationType?: string;
  success?: string;
  bizId?: string;
  operatorName?: string;
  beginTime?: string;
  endTime?: string;
}

export async function getBizChangeLogsPage(params: BizChangeLogQuery) {
  return api.get<PageResult<BizChangeLog>>("/biz-change-logs", { params });
}

export async function getBizChangeLog(id: string) {
  return api.get<BizChangeLog>(`/biz-change-logs/${id}`);
}
