import { api, type PageResult } from "@/services/api";

export interface KnowledgeBase {
  id: string;
  name: string;
  embeddingModel: string;
  collectionName: string;
  createdBy?: string | null;
  documentCount?: number;
  createTime?: string;
  updateTime?: string;
}

export interface KnowledgeDocument {
  id: string;
  kbId: string;
  docName: string;
  sourceType?: string | null;
  sourceLocation?: string | null;
  scheduleEnabled?: number | null;
  scheduleCron?: string | null;
  enabled?: boolean | null;
  chunkCount?: number | null;
  fileType?: string | null;
  fileSize?: number | null;
  processMode?: string | null;
  ingestionSpec?: string | null;
  pipelineId?: string | null;
  status?: string | null;
  updatedBy?: string | null;
  createTime?: string | null;
  updateTime?: string | null;
  chunksEdited?: boolean | null;
}

export interface KnowledgeChunk {
  id: string;
  kbId?: string;
  docId: string;
  chunkIndex?: number | null;
  content?: string | null;
  charCount?: number | null;
  tokenCount?: number | null;
  enabled?: number | null;
  createTime?: string | null;
  updateTime?: string | null;
}

export interface KnowledgeDocumentSearchItem {
  id: string;
  kbId: string;
  docName: string;
  kbName?: string | null;
}

/** 入库的一步。sample 是加工结果的样例，只有分块加工有 */
export interface IngestionStep {
  name: string;
  status: "success" | "failed" | "skipped";
  durationMs: number;
  message: string;
  sample?: Record<string, unknown> | null;
}

export interface KnowledgeDocumentChunkLog {
  id: string;
  docId: string;
  status: string;
  processMode?: string | null;
  parseProfile?: string | null;
  pipelineId?: string | null;
  pipelineName?: string | null;
  otherDuration?: number | null;
  totalDuration?: number | null;
  chunkCount?: number | null;
  steps: IngestionStep[];
  errorMessage?: string | null;
  startTime?: string | null;
  endTime?: string | null;
  createTime?: string | null;
}

export interface DocumentPayload {
  processMode: string;
  ingestionSpec?: string;
  pipelineId?: string;
  sourceLocation?: string;
  scheduleCron?: string;
}

export interface ParseProfileOption {
  value: string;
  label: string;
  hint?: string | null;
}

export interface BudgetFieldSchema {
  key: string;
  label: string;
  defaultValue: number;
  min: number;
  max: number;
  recommendedMin: number;
  recommendedMax: number;
  hint?: string | null;
  detail?: string | null;
}

/**
 * 摄取配置表单 schema：后端下发字段定义与取值范围，前端据此动态渲染，
 * 后端加一个参数不需要改前端
 */
export interface IngestionSpecSchema {
  /**
   * 档位选项的字段名：与下面的选项名一起由后端下发。这几段文案要互相说得通
   * （"表格结构"配"规整表格 / 复杂表格"），拆到两端各存一半必然改一处漏一处
   */
  parseProfileLabel: string;
  parseProfiles: ParseProfileOption[];
  /**
   * 档位真正有区别的文件扩展名：不在清单里的格式，
   * 两档命中同一个解析器，选项必须藏起来。前端不得自己维护一份格式清单
   */
  parseProfileExtensions: string[];
  budgetFields: BudgetFieldSchema[];
  /**
   * 整篇不分块在线路上的取值：只在提交与回读时出现，不进表单状态
   */
  wholeDocumentSentinel: number;
}

// 知识库
export async function getKnowledgeBasesPage(current = 1, size = 10, name?: string) {
  return api.get<PageResult<KnowledgeBase>>("/knowledge-base", { params: { current, size, name: name || undefined } });
}

/** 下拉框和搜索提示用，只要列表 */
export async function getKnowledgeBases(size = 200, name?: string) {
  return (await getKnowledgeBasesPage(1, size, name)).records;
}

export async function getKnowledgeBase(id: string) {
  return api.get<KnowledgeBase>(`/knowledge-base/${id}`);
}

export async function createKnowledgeBase(payload: Pick<KnowledgeBase, "name" | "embeddingModel" | "collectionName">) {
  return api.post<string>("/knowledge-base", payload);
}

export async function renameKnowledgeBase(id: string, name: string) {
  await api.put(`/knowledge-base/${id}`, { name });
}

export async function deleteKnowledgeBase(id: string) {
  await api.delete(`/knowledge-base/${id}`);
}

// 文档
export async function getIngestionSpecSchema() {
  return api.get<IngestionSpecSchema>("/knowledge-base/docs/ingestion-spec-schema");
}

export async function getDocumentsPage(
  kbId: string,
  params: { current: number; size: number; status: string; keyword: string }
) {
  return api.get<PageResult<KnowledgeDocument>>(`/knowledge-base/${kbId}/docs`, {
    params: { ...params, status: params.status || undefined, keyword: params.keyword || undefined }
  });
}

export async function searchKnowledgeDocuments(keyword: string, limit: number) {
  return api.get<KnowledgeDocumentSearchItem[]>("/knowledge-base/docs/search", { params: { keyword, limit } });
}

export async function uploadDocument(
  kbId: string,
  payload: DocumentPayload & { sourceType: string; file?: File; scheduleEnabled: boolean }
) {
  const form = new FormData();
  for (const [key, value] of Object.entries(payload)) {
    if (value !== undefined) form.append(key, value instanceof File ? value : String(value));
  }
  return api.post<KnowledgeDocument>(`/knowledge-base/${kbId}/docs/upload`, form);
}

export async function getDocument(docId: string) {
  return api.get<KnowledgeDocument>(`/knowledge-base/docs/${docId}`);
}

export async function updateDocument(docId: string, payload: DocumentPayload & { docName: string; scheduleEnabled?: number }) {
  await api.put(`/knowledge-base/docs/${docId}`, payload);
}

export async function startDocumentChunk(docId: string) {
  await api.post(`/knowledge-base/docs/${docId}/chunk`);
}

export async function enableDocument(docId: string, enabled: boolean) {
  await api.patch(`/knowledge-base/docs/${docId}/enable`, null, { params: { value: enabled } });
}

export async function deleteDocument(docId: string) {
  await api.delete(`/knowledge-base/docs/${docId}`);
}

export async function previewDocument(docId: string) {
  return api.get<string>(`/knowledge-base/docs/${docId}/preview`);
}

/** 源文件的二进制内容，在线预览和下载都用它 */
export async function fetchDocumentFile(docId: string) {
  return api.get<ArrayBuffer>(`/knowledge-base/docs/${docId}/file`, { responseType: "arraybuffer" });
}

export async function getChunkLogsPage(docId: string, current: number, size: number) {
  return api.get<PageResult<KnowledgeDocumentChunkLog>>(`/knowledge-base/docs/${docId}/chunk-logs`, { params: { current, size } });
}

// 分块
export async function getChunksPage(docId: string, params: { current: number; size: number; enabled?: number }) {
  return api.get<PageResult<KnowledgeChunk>>(`/knowledge-base/docs/${docId}/chunks`, { params });
}

export async function createChunk(docId: string, payload: { content: string; index: number | null }) {
  return api.post<KnowledgeChunk>(`/knowledge-base/docs/${docId}/chunks`, payload);
}

export async function updateChunk(docId: string, chunkId: string, payload: { content: string }) {
  await api.put(`/knowledge-base/docs/${docId}/chunks/${chunkId}`, payload);
}

export async function deleteChunk(docId: string, chunkId: string) {
  await api.delete(`/knowledge-base/docs/${docId}/chunks/${chunkId}`);
}

export async function toggleChunk(docId: string, chunkId: string, enabled: boolean) {
  await api.patch(`/knowledge-base/docs/${docId}/chunks/${chunkId}/enable`, null, { params: { value: enabled } });
}

export async function batchToggleChunks(docId: string, enabled: boolean, chunkIds: string[]) {
  await api.patch(`/knowledge-base/docs/${docId}/chunks/batch-enable`, { chunkIds }, { params: { value: enabled } });
}
