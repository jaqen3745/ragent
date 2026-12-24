/** 文档的分块配置：表单和接口互转。字段、默认值、取值范围和文案都由后端的 schema 下发 */
import type { IngestionSpecSchema, KnowledgeDocument } from "@/services/knowledgeService";

const TABLE_EXTENSIONS = ["xlsx", "xls", "csv"];

const extensionOf = (name: string) => (name.includes(".") ? name.split(".").pop()!.toLowerCase() : "");

/** 从链接取后缀，去掉问号和井号后面的部分。取不到就是空串 */
const extensionOfUrl = (url: string) => extensionOf(url.trim().split(/[?#]/)[0].split("/").pop() ?? "");

/** 网址文档第一次抓取之前还没有文件类型，先按链接后缀算 */
export const docExtension = (doc: KnowledgeDocument) => doc.fileType?.toLowerCase() || extensionOfUrl(doc.sourceLocation ?? "");

export const sourceExtension = (file: File | null, url: string) => (file ? extensionOf(file.name) : extensionOfUrl(url));

/** 只有部分格式分解析档位，其余格式选哪个都一样，不显示这个选项 */
export const hasParseProfile = (schema: IngestionSpecSchema | null, extension: string) =>
  Boolean(schema?.parseProfileExtensions.includes(extension));

export const parseProfileOf = (schema: IngestionSpecSchema | null, profile?: string | null) =>
  schema?.parseProfiles.find((option) => option.value === profile?.toLowerCase());

/** 每块行数只对表格有意义 */
export const budgetFieldsFor = (schema: IngestionSpecSchema, extension: string) =>
  schema.budgetFields.filter((field) => field.key !== "rowsPerChunk" || TABLE_EXTENSIONS.includes(extension));

export interface SpecForm {
  parseProfile: string;
  wholeDocument: boolean;
  /** 空着就用默认值 */
  budget: Record<string, string>;
}

/** 库里存的配置，没单独配过时为空 */
export const parseSpec = (json?: string | null): { parseProfile?: string; budget?: Record<string, number> } =>
  json ? JSON.parse(json) : {};

export const toSpecForm = (json: string | null | undefined, schema: IngestionSpecSchema | null): SpecForm => {
  const { parseProfile, budget = {} } = parseSpec(json);
  const wholeDocument = schema !== null && budget.maxChars === schema.wholeDocumentSentinel;
  const changed = (schema?.budgetFields ?? []).filter(
    ({ key, defaultValue }) => !wholeDocument && budget[key] !== undefined && budget[key] !== defaultValue
  );
  return {
    parseProfile: parseProfile?.toLowerCase() ?? "fast",
    wholeDocument,
    budget: Object.fromEntries(changed.map(({ key }) => [key, String(budget[key])]))
  };
};

export const toSpecJson = (form: SpecForm, schema: IngestionSpecSchema, extension: string) =>
  JSON.stringify({
    parseProfile: hasParseProfile(schema, extension) ? form.parseProfile : "fast",
    ...(form.wholeDocument
      ? { maxChars: schema.wholeDocumentSentinel }
      : Object.fromEntries(Object.entries(form.budget).filter(([, text]) => text.trim()).map(([key, text]) => [key, Number(text)])))
  });

/** 每个字段的错误提示，键是字段名 */
export const validateBudget = ({ wholeDocument, budget }: SpecForm, schema: IngestionSpecSchema): Record<string, string> => {
  if (wholeDocument) return {};
  const errors: Record<string, string> = {};
  for (const { key, label, min, max } of schema.budgetFields) {
    const text = budget[key]?.trim();
    if (text && !(/^\d+$/.test(text) && Number(text) >= min && Number(text) <= max)) {
      errors[key] = `${label}要填 ${min} ~ ${max} 的整数`;
    }
  }
  if (!errors.overlapChars && budget.maxChars?.trim() && budget.overlapChars?.trim() && Number(budget.overlapChars) >= Number(budget.maxChars)) {
    errors.overlapChars = "块重叠必须小于块大小";
  }
  return errors;
};
