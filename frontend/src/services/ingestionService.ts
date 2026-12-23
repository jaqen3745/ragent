import { api } from "@/services/api";

export interface PageResult<T> {
  records: T[];
  total: number;
  size: number;
  current: number;
  pages: number;
}

/** 步骤的顺序固定：解析 → 全文加工 → 分块 → 分块加工，每种最多一个 */
export type PipelineNodeType = "parser" | "enhancer" | "chunker" | "enricher";

export interface IngestionPipelineNode {
  nodeType: PipelineNodeType;
  settings?: Record<string, unknown> | null;
  condition?: unknown;
}

export interface IngestionPipeline {
  id: string;
  name: string;
  description?: string | null;
  createdBy?: string | null;
  nodes?: IngestionPipelineNode[];
  createTime?: string;
  updateTime?: string;
}

export interface IngestionPipelinePayload {
  name: string;
  description?: string | null;
  nodes?: IngestionPipelineNode[];
}

export async function getIngestionPipelines(pageNo = 1, pageSize = 10, keyword?: string) {
  return api.get<PageResult<IngestionPipeline>, PageResult<IngestionPipeline>>(
    "/ingestion/pipelines",
    {
      params: { pageNo, pageSize, keyword: keyword || undefined }
    }
  );
}

export async function createIngestionPipeline(payload: IngestionPipelinePayload) {
  return api.post<IngestionPipeline, IngestionPipeline>("/ingestion/pipelines", payload);
}

export async function updateIngestionPipeline(id: string, payload: IngestionPipelinePayload) {
  return api.put<IngestionPipeline, IngestionPipeline>(`/ingestion/pipelines/${id}`, payload);
}

export async function deleteIngestionPipeline(id: string) {
  await api.delete(`/ingestion/pipelines/${id}`);
}
