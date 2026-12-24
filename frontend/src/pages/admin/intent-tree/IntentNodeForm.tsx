import { useMemo, useState, type FormEvent, type ReactNode } from "react";
import { toast } from "sonner";

import { Field } from "@/components/common/Field";
import { OptionSelect } from "@/components/common/OptionSelect";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { createIntentNode, updateIntentNode, type IntentNodePayload, type IntentNodeTree } from "@/services/intentTreeService";
import type { KnowledgeBase } from "@/services/knowledgeService";
import { showError } from "@/utils/error";
import { flattenIntentTree, KIND, KINDS, LEVELS, parseExamples } from "./intentNode";
import { KnowledgeBaseMultiSelect } from "./KnowledgeBaseMultiSelect";

const TOPIC_LEVEL = 2;
const ROOT = "__ROOT__";

const describe = (options: typeof LEVELS) =>
  options.map(({ value, label, description }) => ({ value, label: `${label} - ${description}` }));
const LEVEL_OPTIONS = describe(LEVELS);
const KIND_OPTIONS = describe(KINDS);

/** 编辑用节点自己的值；新建时层级和类型跟着父节点走 */
const toForm = (node: IntentNodeTree | null, parent: IntentNodeTree | null) => ({
  name: node?.name ?? "",
  intentCode: node?.intentCode ?? "",
  level: node?.level ?? (parent ? Math.min(parent.level + 1, TOPIC_LEVEL) : 0),
  kind: node?.kind ?? parent?.kind ?? KIND.KB,
  parentCode: (node ? node.parentCode : parent?.intentCode) || ROOT,
  collectionNames: node?.collectionNames ?? [],
  mcpToolId: node?.mcpToolId ?? "",
  requireConfirm: node?.requireConfirm === 1,
  description: node?.description ?? "",
  examples: parseExamples(node?.examples).join("\n"),
  topK: String(node?.topK ?? ""),
  sortOrder: String(node?.sortOrder ?? 0),
  enabled: node?.enabled !== 0,
  promptSnippet: node?.promptSnippet ?? ""
});

type FormValues = ReturnType<typeof toForm>;
type Errors = Partial<Record<keyof FormValues, string>>;

const isInteger = (text: string) => /^-?\d+$/.test(text.trim());

const validate = (form: FormValues): Errors => {
  const errors: Errors = {};
  if (!form.name.trim()) errors.name = "请输入节点名称";
  else if (form.name.length > 50) errors.name = "名称不能超过50个字符";
  if (!/^[a-zA-Z0-9_-]{1,80}$/.test(form.intentCode)) errors.intentCode = "请输入意图标识，80 个字符以内，仅支持字母、数字、-和_";
  if (form.kind === KIND.KB && form.level === TOPIC_LEVEL && form.collectionNames.length === 0) {
    errors.collectionNames = "TOPIC 节点请至少选择一个知识库";
  }
  if (form.kind === KIND.MCP && !form.mcpToolId.trim()) errors.mcpToolId = "MCP节点必须填写工具ID";
  if (form.topK.trim() && !(isInteger(form.topK) && Number(form.topK) > 0)) errors.topK = "TopK 必须是大于 0 的整数";
  if (form.sortOrder.trim() && !isInteger(form.sortOrder)) errors.sortOrder = "排序必须是整数";
  return errors;
};

const toPayload = (form: FormValues): IntentNodePayload => ({
  name: form.name.trim(),
  level: form.level,
  kind: form.kind,
  parentCode: form.parentCode === ROOT ? "" : form.parentCode,
  description: form.description.trim(),
  examples: form.examples.split("\n").map((line) => line.trim()).filter(Boolean),
  collectionNames: form.kind === KIND.KB ? form.collectionNames : [],
  mcpToolId: form.kind === KIND.MCP ? form.mcpToolId.trim() : "",
  requireConfirm: form.kind === KIND.MCP && form.requireConfirm ? 1 : 0,
  topK: Number(form.topK),
  sortOrder: Number(form.sortOrder),
  enabled: form.enabled ? 1 : 0,
  promptSnippet: form.kind === KIND.MCP ? undefined : form.promptSnippet.trim()
});

function Section({ title, open, children }: { title: string; open?: boolean; children: ReactNode }) {
  return (
    <details className="rounded-lg border px-4 py-3" open={open}>
      <summary className="cursor-pointer text-sm font-medium text-foreground">{title}</summary>
      <div className="mt-3 space-y-4">{children}</div>
    </details>
  );
}

function CheckField({ label, hint, checked, onChange }: {
  label: string;
  hint?: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <div className="space-y-2">
      <label className="flex items-center gap-2 text-sm font-medium">
        <Checkbox checked={checked} onCheckedChange={(value) => onChange(value === true)} />
        {label}
      </label>
      {hint ? <p className="text-sm text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

/** 意图节点的新建和编辑，意图树的弹窗和单独的编辑页共用。node 为空是新建 */
export function IntentNodeForm({ node, parent = null, tree, knowledgeBases, onCancel, onSaved }: {
  node: IntentNodeTree | null;
  parent?: IntentNodeTree | null;
  tree: IntentNodeTree[];
  knowledgeBases: KnowledgeBase[];
  onCancel: () => void;
  onSaved: () => void;
}) {
  const [form, setForm] = useState(() => toForm(node, parent));
  const [errors, setErrors] = useState<Errors>({});
  const [saving, setSaving] = useState(false);

  const patch = (change: Partial<FormValues>) => {
    setForm((prev) => ({ ...prev, ...change }));
    setErrors((prev) => ({ ...prev, ...Object.fromEntries(Object.keys(change).map((key) => [key, undefined])) }));
  };

  const parentOptions = useMemo(() => {
    // 自己和自己的下级不能当父节点
    const excluded = new Set(node ? flattenIntentTree([node]).map((item) => item.intentCode) : []);
    return [
      { value: ROOT, label: "ROOT" },
      ...flattenIntentTree(tree)
        .filter((item) => !excluded.has(item.intentCode))
        .map((item) => ({ value: item.intentCode, label: item.pathText }))
    ];
  }, [node, tree]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const found = validate(form);
    setErrors(found);
    if (Object.keys(found).length > 0) return;
    setSaving(true);
    try {
      if (node) await updateIntentNode(node.id, toPayload(form));
      else await createIntentNode({ ...toPayload(form), intentCode: form.intentCode });
      toast.success(node ? "更新成功" : "创建成功");
      onSaved();
    } catch (error) {
      showError(error, node ? "更新失败" : "创建失败");
      setSaving(false);
    }
  };

  return (
    <form className="space-y-4" onSubmit={(event) => void handleSubmit(event)}>
      <div className="grid gap-4 md:grid-cols-2">
        <Field label="节点名称" error={errors.name}>
          <Input value={form.name} onChange={(event) => patch({ name: event.target.value })} placeholder="例如：OA系统" />
        </Field>
        <Field label="意图标识" error={errors.intentCode}>
          <Input
            value={form.intentCode}
            onChange={(event) => patch({ intentCode: event.target.value.trim() })}
            placeholder="例如：biz-oa"
            disabled={node !== null}
          />
        </Field>
        <Field label="层级">
          <OptionSelect value={form.level} options={LEVEL_OPTIONS} onChange={(level) => patch({ level })} />
        </Field>
        <Field label="类型">
          <OptionSelect value={form.kind} options={KIND_OPTIONS} onChange={(kind) => patch({ kind })} />
        </Field>
      </div>

      <Field label="父节点">
        <OptionSelect value={form.parentCode} options={parentOptions} onChange={(parentCode) => patch({ parentCode })} />
      </Field>

      {form.kind === KIND.KB ? (
        <Field
          label={`知识库${form.level === TOPIC_LEVEL ? "（至少选择一个）" : "（可选）"}`}
          hint="可选择多个知识库，检索时统一排序，节点 TopK 为总返回上限"
          error={errors.collectionNames}
        >
          <KnowledgeBaseMultiSelect
            knowledgeBases={knowledgeBases}
            value={form.collectionNames}
            onChange={(collectionNames) => patch({ collectionNames })}
          />
        </Field>
      ) : null}

      {form.kind === KIND.MCP ? (
        <>
          <Field label="MCP 工具ID（必填）" error={errors.mcpToolId}>
            <Input
              value={form.mcpToolId}
              onChange={(event) => patch({ mcpToolId: event.target.value })}
              placeholder="例如：sales_query"
            />
          </Field>
          <CheckField
            label="执行前需要用户确认"
            hint="勾上之后，助手调用这个工具前会先停下来，把工具名和参数交给用户点头。请假、退款一类会真正改数据的工具建议勾上"
            checked={form.requireConfirm}
            onChange={(requireConfirm) => patch({ requireConfirm })}
          />
        </>
      ) : null}

      <Section title="描述与示例" open>
        <Field label="描述">
          <Textarea
            value={form.description}
            onChange={(event) => patch({ description: event.target.value })}
            placeholder="节点语义说明与适用场景"
          />
        </Field>
        <Field label="示例问题">
          <Textarea
            value={form.examples}
            onChange={(event) => patch({ examples: event.target.value })}
            placeholder="每行一个示例问题"
          />
        </Field>
      </Section>

      {form.kind === KIND.MCP ? null : (
        <Section title="Prompt 配置">
          <Field label="短规则片段（可选）">
            <Textarea
              rows={3}
              value={form.promptSnippet}
              onChange={(event) => patch({ promptSnippet: event.target.value })}
              placeholder="多意图场景下的特定规则，会添加到整体提示词中"
            />
          </Field>
        </Section>
      )}

      <Section title="高级设置" open={Boolean(errors.topK || errors.sortOrder)}>
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="节点 TopK（可选）" error={errors.topK}>
            <Input
              type="number"
              value={form.topK}
              onChange={(event) => patch({ topK: event.target.value })}
              placeholder="留空则使用全局 TopK"
            />
          </Field>
          <Field label="排序" error={errors.sortOrder}>
            <Input type="number" value={form.sortOrder} onChange={(event) => patch({ sortOrder: event.target.value })} />
          </Field>
          <CheckField label="启用节点" checked={form.enabled} onChange={(enabled) => patch({ enabled })} />
        </div>
      </Section>

      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onCancel} disabled={saving}>取消</Button>
        <Button type="submit" className="admin-primary-gradient" disabled={saving}>{saving ? "保存中..." : "保存"}</Button>
      </div>
    </form>
  );
}
