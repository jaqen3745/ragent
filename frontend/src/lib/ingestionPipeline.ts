/**
 * 数据通道的表单和接口数据互转。步骤怎么配才算对由后端判断，这里只管取值和还原
 */
import type { IngestionPipeline, IngestionPipelineNode, PipelineNodeType } from "@/services/ingestionService";

export const FILE_TYPES = [
  { value: "PDF", label: "PDF" },
  { value: "WORD", label: "Word" },
  { value: "PPT", label: "PPT" },
  { value: "EXCEL", label: "Excel" },
  { value: "CSV", label: "CSV" },
  { value: "MARKDOWN", label: "Markdown" },
  { value: "HTML", label: "网页" },
  { value: "TEXT", label: "纯文本等" },
  { value: "IMAGE", label: "图片" }
];

export type ProcessStep = "enhancer" | "enricher";

export interface TaskOption {
  type: string;
  label: string;
  hint: string;
}

export const TASK_OPTIONS: Record<ProcessStep, TaskOption[]> = {
  enhancer: [
    { type: "context_enhance", label: "整理全文", hint: "修正段落、列表的格式。会替换正文，表格、图片、代码保持原样" },
    { type: "keywords", label: "关键词", hint: "整篇的关键词，加给每个分块，帮助检索" },
    { type: "metadata", label: "元数据", hint: "抽取结构化信息存进向量表，不影响检索" }
  ],
  enricher: [
    { type: "keywords", label: "关键词", hint: "每块自己的关键词，帮助检索" },
    { type: "summary", label: "摘要", hint: "每块的一两句概括，帮助检索" },
    { type: "questions", label: "问题", hint: "这一块能回答的问题，用户提问的说法更容易命中" },
    { type: "metadata", label: "元数据", hint: "抽取结构化信息存进向量表，不影响检索" }
  ]
};

export interface ConditionField {
  value: string;
  label: string;
  numeric: boolean;
  /** 表单里的 1 等于接口里的多少，文件大小按 KB 填 */
  scale?: number;
}

const FIELDS: ConditionField[] = [
  { value: "fileType", label: "文件类型", numeric: false },
  { value: "fileName", label: "文件名", numeric: false },
  { value: "fileSize", label: "文件大小（KB）", numeric: true, scale: 1024 },
  { value: "textLength", label: "文本长度（字）", numeric: true }
];

/** 分块之前还不知道有几块 */
export const CONDITION_FIELDS: Record<ProcessStep, ConditionField[]> = {
  enhancer: FIELDS,
  enricher: [...FIELDS, { value: "chunkCount", label: "分块数", numeric: true }]
};

export const operatorsOf = (field: string) => {
  if (field === "fileType") {
    return [{ value: "eq", label: "是" }, { value: "ne", label: "不是" }];
  }
  if (field === "fileName") {
    return [{ value: "contains", label: "包含" }, { value: "not_contains", label: "不包含" }, { value: "eq", label: "等于" }, { value: "ne", label: "不等于" }];
  }
  return [{ value: "gt", label: "大于" }, { value: "gte", label: "不小于" }, { value: "lt", label: "小于" }, { value: "lte", label: "不大于" }];
};

export interface TaskForm {
  enabled: boolean;
  systemPrompt: string;
  userPromptTemplate: string;
}

export interface RuleForm {
  field: string;
  operator: string;
  value: string;
}

export interface ProcessForm {
  modelId: string;
  tasks: Record<string, TaskForm>;
  rules: RuleForm[];
}

export interface PipelineForm {
  name: string;
  description: string;
  allowedTypes: string[];
  parseProfile: string;
  wholeDocument: boolean;
  /** 空着就用默认值 */
  budget: Record<string, string>;
  enhancer: ProcessForm;
  enricher: ProcessForm;
}

const WHOLE_DOCUMENT = -1;

const scaleOf = (field: string) => CONDITION_FIELDS.enricher.find((item) => item.value === field)?.scale ?? 1;

const text = (value: unknown) => (value === null || value === undefined ? "" : String(value));

const settingsOf = (pipeline: IngestionPipeline | null, type: PipelineNodeType): Record<string, unknown> =>
  pipeline?.nodes?.find((node) => node.nodeType === type)?.settings ?? {};

const toProcessForm = (pipeline: IngestionPipeline | null, step: ProcessStep): ProcessForm => {
  const settings = settingsOf(pipeline, step);
  const saved = (Array.isArray(settings.tasks) ? settings.tasks : []) as Array<Record<string, unknown>>;
  const condition = pipeline?.nodes?.find((node) => node.nodeType === step)?.condition as { all?: unknown } | null | undefined;
  const rules = (Array.isArray(condition?.all) ? condition.all : []) as Array<Record<string, unknown>>;
  return {
    modelId: text(settings.modelId),
    tasks: Object.fromEntries(
      TASK_OPTIONS[step].map(({ type }) => {
        const task = saved.find((item) => item.type === type);
        return [type, {
          enabled: Boolean(task),
          systemPrompt: text(task?.systemPrompt),
          userPromptTemplate: text(task?.userPromptTemplate)
        }];
      })
    ),
    rules: rules.map((rule) => ({
      field: text(rule.field),
      operator: text(rule.operator),
      value: scaleOf(text(rule.field)) === 1 ? text(rule.value) : text(Number(rule.value) / scaleOf(text(rule.field)))
    }))
  };
};

export const toPipelineForm = (pipeline: IngestionPipeline | null): PipelineForm => {
  const parser = settingsOf(pipeline, "parser");
  const { maxChars, ...rest } = settingsOf(pipeline, "chunker");
  const wholeDocument = Number(maxChars) === WHOLE_DOCUMENT;
  const budget = wholeDocument ? rest : { maxChars, ...rest };
  return {
    name: pipeline?.name ?? "",
    description: pipeline?.description ?? "",
    allowedTypes: Array.isArray(parser.allowedTypes) ? parser.allowedTypes.map(String) : [],
    parseProfile: text(parser.parseProfile) || "fast",
    wholeDocument,
    budget: Object.fromEntries(Object.entries(budget).filter(([, value]) => value !== undefined && value !== null).map(([key, value]) => [key, String(value)])),
    enhancer: toProcessForm(pipeline, "enhancer"),
    enricher: toProcessForm(pipeline, "enricher")
  };
};

const toProcessNode = (step: ProcessStep, form: ProcessForm): IngestionPipelineNode[] => {
  const tasks = TASK_OPTIONS[step].filter(({ type }) => form.tasks[type]?.enabled).map(({ type }) => ({
    type,
    systemPrompt: form.tasks[type].systemPrompt.trim() || null,
    userPromptTemplate: form.tasks[type].userPromptTemplate.trim() || null
  }));
  // 一项都没选，就是不要这一步
  if (tasks.length === 0) return [];
  const rules = form.rules.map((rule) => {
    const field = CONDITION_FIELDS[step].find((item) => item.value === rule.field);
    return { ...rule, value: field?.numeric && rule.value.trim() ? Number(rule.value) * (field.scale ?? 1) : rule.value.trim() };
  });
  return [{
    nodeType: step,
    settings: { modelId: form.modelId || null, tasks },
    condition: rules.length > 0 ? { all: rules } : null
  }];
};

export const toPipelineNodes = (form: PipelineForm): IngestionPipelineNode[] => {
  const budget = Object.fromEntries(
    Object.entries(form.budget).filter(([, value]) => value.trim() !== "").map(([key, value]) => [key, Number(value)])
  );
  return [
    { nodeType: "parser", settings: { allowedTypes: form.allowedTypes, parseProfile: form.parseProfile } },
    ...toProcessNode("enhancer", form.enhancer),
    { nodeType: "chunker", settings: form.wholeDocument ? { ...budget, maxChars: WHOLE_DOCUMENT } : budget },
    ...toProcessNode("enricher", form.enricher)
  ];
};

/** 列表里一眼看出这个通道做了什么 */
export const describePipeline = (pipeline: IngestionPipeline): string[] => {
  const form = toPipelineForm(pipeline);
  const processing = (step: ProcessStep, name: string) => {
    const tasks = TASK_OPTIONS[step].filter(({ type }) => form[step].tasks[type].enabled).map(({ label }) => label);
    if (tasks.length === 0) return [];
    return [`${name}：${tasks.join("、")}${form[step].rules.length > 0 ? "（有条件）" : ""}`];
  };
  const types = FILE_TYPES.filter(({ value }) => form.allowedTypes.includes(value)).map(({ label }) => label);
  return [
    types.length > 0 ? `解析：只收 ${types.join("、")}` : "解析",
    ...processing("enhancer", "全文加工"),
    form.wholeDocument ? "整篇不分块" : "分块",
    ...processing("enricher", "分块加工")
  ];
};
