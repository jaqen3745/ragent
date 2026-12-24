import type { IntentNodeTree } from "@/services/intentTreeService";

export const LEVELS = [
  { value: 0, label: "DOMAIN", description: "顶层领域" },
  { value: 1, label: "CATEGORY", description: "业务分类" },
  { value: 2, label: "TOPIC", description: "具体主题" }
];

export const KIND = { KB: 0, SYSTEM: 1, MCP: 2 };

export const KINDS = [
  { value: KIND.KB, label: "KB", description: "知识库检索", badge: "outline" as const },
  { value: KIND.SYSTEM, label: "SYSTEM", description: "系统交互", badge: "secondary" as const },
  { value: KIND.MCP, label: "MCP", description: "工具调用", badge: "default" as const }
];

/** 示例问题在库里存成 JSON 数组 */
export const parseExamples = (examples?: string | null): string[] => (examples ? JSON.parse(examples) : []);

/** 铺平的节点，path 是从根到自己 */
export interface FlatIntentNode extends IntentNodeTree {
  path: IntentNodeTree[];
  pathText: string;
}

export const flattenIntentTree = (nodes: IntentNodeTree[], parents: IntentNodeTree[] = []): FlatIntentNode[] =>
  nodes.flatMap((node) => {
    const path = [...parents, node];
    return [{ ...node, path, pathText: path.map((item) => item.name).join(" > ") }, ...flattenIntentTree(node.children ?? [], path)];
  });
