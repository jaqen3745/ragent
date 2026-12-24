import { api } from "@/services/api";

export interface IntentNodeTree {
  id: string;
  intentCode: string;
  name: string;
  level: number;
  parentCode?: string | null;
  description?: string | null;
  examples?: string | null;
  collectionNames: string[];
  mcpToolId?: string | null;
  requireConfirm?: number | null;
  topK?: number | null;
  kind?: number | null;
  sortOrder?: number | null;
  enabled?: number | null;
  promptSnippet?: string | null;
  children?: IntentNodeTree[];
}

export interface IntentNodePayload {
  name: string;
  level: number;
  kind: number;
  /** 空字符串是顶层 */
  parentCode: string;
  description: string;
  examples: string[];
  collectionNames: string[];
  mcpToolId: string;
  requireConfirm: number;
  /** 0 是沿用全局默认 */
  topK: number;
  sortOrder: number;
  enabled: number;
  promptSnippet?: string;
}

export async function getIntentTree() {
  return api.get<IntentNodeTree[]>("/intent-tree/trees");
}

export async function createIntentNode(payload: IntentNodePayload & { intentCode: string }) {
  return api.post<string>("/intent-tree", payload);
}

export async function updateIntentNode(id: string, payload: IntentNodePayload) {
  await api.put(`/intent-tree/${id}`, payload);
}

export async function deleteIntentNode(id: string) {
  await api.delete(`/intent-tree/${id}`);
}

export async function batchEnableIntentNodes(ids: string[]) {
  await api.post("/intent-tree/batch/enable", { ids });
}

export async function batchDisableIntentNodes(ids: string[]) {
  await api.post("/intent-tree/batch/disable", { ids });
}

export async function batchDeleteIntentNodes(ids: string[]) {
  await api.post("/intent-tree/batch/delete", { ids });
}
