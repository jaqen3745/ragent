import { useEffect, useState, type ReactNode } from "react";
import { Plus, X } from "lucide-react";
import { toast } from "sonner";

import { BudgetLabelRow } from "@/components/ingestion/BudgetLabelRow";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import {
  CONDITION_FIELDS,
  FILE_TYPES,
  operatorsOf,
  TASK_OPTIONS,
  toPipelineForm,
  toPipelineNodes,
  type PipelineForm,
  type ProcessForm,
  type ProcessStep,
  type RuleForm
} from "@/lib/ingestionPipeline";
import type { IngestionPipeline, IngestionPipelinePayload } from "@/services/ingestionService";
import { getIngestionSpecSchema, type IngestionSpecSchema } from "@/services/knowledgeService";
import { getSystemSettings } from "@/services/settingsService";
import { getErrorMessage } from "@/utils/error";

// Select 不接受空字符串当选项值
const DEFAULT_MODEL = "__default__";

const StepCard = ({ number, title, hint, children }: { number: number; title: string; hint: string; children: ReactNode }) => (
  <section className="rounded-lg border">
    <header className="flex items-baseline gap-2 border-b bg-slate-50/60 px-4 py-2.5">
      <span className="text-sm tabular-nums text-muted-foreground">{number}</span>
      <h3 className="text-sm font-medium">{title}</h3>
      <span className="text-xs text-muted-foreground">{hint}</span>
    </header>
    <div className="space-y-4 p-4">{children}</div>
  </section>
);

const Field = ({ label, children }: { label: string; children: ReactNode }) => (
  <div className="space-y-2">
    <div className="text-sm font-medium">{label}</div>
    {children}
  </div>
);

const RuleRow = ({ step, rule, onChange, onRemove }: {
  step: ProcessStep;
  rule: RuleForm;
  onChange: (rule: RuleForm) => void;
  onRemove: () => void;
}) => {
  const field = CONDITION_FIELDS[step].find((item) => item.value === rule.field);
  return (
    <div className="flex items-center gap-2">
      <Select
        value={rule.field}
        onValueChange={(value) => onChange({ field: value, operator: operatorsOf(value)[0].value, value: value === "fileType" ? FILE_TYPES[0].value : "" })}
      >
        <SelectTrigger className="w-40" aria-label="条件字段"><SelectValue /></SelectTrigger>
        <SelectContent>
          {CONDITION_FIELDS[step].map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}
        </SelectContent>
      </Select>
      <Select value={rule.operator} onValueChange={(operator) => onChange({ ...rule, operator })}>
        <SelectTrigger className="w-28" aria-label="比较方式"><SelectValue /></SelectTrigger>
        <SelectContent>
          {operatorsOf(rule.field).map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}
        </SelectContent>
      </Select>
      {rule.field === "fileType" ? (
        <Select value={rule.value} onValueChange={(value) => onChange({ ...rule, value })}>
          <SelectTrigger className="flex-1" aria-label="条件的值"><SelectValue /></SelectTrigger>
          <SelectContent>
            {FILE_TYPES.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}
          </SelectContent>
        </Select>
      ) : (
        <Input
          className="flex-1"
          aria-label="条件的值"
          type={field?.numeric ? "number" : "text"}
          value={rule.value}
          onChange={(event) => onChange({ ...rule, value: event.target.value })}
        />
      )}
      <Button type="button" size="icon" variant="ghost" aria-label="删除条件" onClick={onRemove}><X className="h-4 w-4" /></Button>
    </div>
  );
};

/** 全文加工和分块加工长得一样，只是可选的项不同 */
const ProcessFields = ({ step, form, models, onChange }: {
  step: ProcessStep;
  form: ProcessForm;
  models: string[];
  onChange: (form: ProcessForm) => void;
}) => {
  const [editing, setEditing] = useState<string | null>(null);
  const enabled = TASK_OPTIONS[step].some(({ type }) => form.tasks[type].enabled);
  const setTask = (type: string, patch: Partial<ProcessForm["tasks"][string]>) =>
    onChange({ ...form, tasks: { ...form.tasks, [type]: { ...form.tasks[type], ...patch } } });
  const setRule = (index: number, rule: RuleForm) =>
    onChange({ ...form, rules: form.rules.map((item, i) => (i === index ? rule : item)) });
  // 停用的模型仍要显示出来，不然看着像没选
  const options = form.modelId && !models.includes(form.modelId) ? [form.modelId, ...models] : models;

  return (
    <>
      <div className="space-y-3">
        {TASK_OPTIONS[step].map(({ type, label, hint }) => {
          const task = form.tasks[type];
          const id = `${step}-${type}`;
          return (
            <div key={type} className="space-y-2">
              <div className="flex items-start gap-3">
                <Checkbox id={id} className="mt-0.5" checked={task.enabled} onCheckedChange={(checked) => setTask(type, { enabled: checked === true })} />
                <label htmlFor={id} className="min-w-0 flex-1 cursor-pointer">
                  <span className="text-sm">{label}</span>
                  <span className="ml-2 text-xs text-muted-foreground">{hint}</span>
                </label>
                {task.enabled ? (
                  <button type="button" className="shrink-0 text-xs text-blue-600 hover:underline" onClick={() => setEditing(editing === type ? null : type)}>
                    {editing === type ? "收起提示词" : task.systemPrompt || task.userPromptTemplate ? "提示词（已改）" : "提示词"}
                  </button>
                ) : null}
              </div>
              {task.enabled && editing === type ? (
                <div className="ml-7 grid gap-2">
                  <Textarea
                    rows={4}
                    aria-label={`${label}的系统提示词`}
                    placeholder="系统提示词，留空用默认的"
                    value={task.systemPrompt}
                    onChange={(event) => setTask(type, { systemPrompt: event.target.value })}
                  />
                  <Textarea
                    rows={2}
                    aria-label={`${label}的用户提示词`}
                    placeholder={`用户提示词，留空就直接给原文。可以写 {{text}}、{{fileName}}${step === "enricher" ? "、{{chunkIndex}}" : ""}`}
                    value={task.userPromptTemplate}
                    onChange={(event) => setTask(type, { userPromptTemplate: event.target.value })}
                  />
                </div>
              ) : null}
            </div>
          );
        })}
      </div>
      {enabled ? (
        <>
          <Field label="模型">
            <Select value={form.modelId || DEFAULT_MODEL} onValueChange={(value) => onChange({ ...form, modelId: value === DEFAULT_MODEL ? "" : value })}>
              <SelectTrigger aria-label="模型"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={DEFAULT_MODEL}>默认（standard 档）</SelectItem>
                {options.map((id) => <SelectItem key={id} value={id}>{id}</SelectItem>)}
              </SelectContent>
            </Select>
          </Field>
          <Field label="执行条件">
            <p className="text-xs text-muted-foreground">
              {form.rules.length > 0 ? "全部满足才执行，否则跳过这一步" : "没有条件，每份文件都执行"}
            </p>
            {form.rules.map((rule, index) => (
              <RuleRow
                key={index}
                step={step}
                rule={rule}
                onChange={(next) => setRule(index, next)}
                onRemove={() => onChange({ ...form, rules: form.rules.filter((_, i) => i !== index) })}
              />
            ))}
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => onChange({ ...form, rules: [...form.rules, { field: "fileType", operator: "eq", value: FILE_TYPES[0].value }] })}
            >
              <Plus className="mr-1 h-3.5 w-3.5" />
              添加条件
            </Button>
          </Field>
        </>
      ) : null}
    </>
  );
};

interface PipelineDialogProps {
  open: boolean;
  /** 为空是新建 */
  pipeline: IngestionPipeline | null;
  onClose: () => void;
  onSubmit: (payload: IngestionPipelinePayload) => Promise<void>;
}

export function PipelineDialog({ open, pipeline, onClose, onSubmit }: PipelineDialogProps) {
  const [form, setForm] = useState<PipelineForm>(() => toPipelineForm(null));
  const [schema, setSchema] = useState<IngestionSpecSchema | null>(null);
  const [models, setModels] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const patch = (value: Partial<PipelineForm>) => setForm((prev) => ({ ...prev, ...value }));

  useEffect(() => {
    if (open) setForm(toPipelineForm(pipeline));
  }, [open, pipeline]);

  useEffect(() => {
    if (!open || schema) return;
    Promise.all([getIngestionSpecSchema(), getSystemSettings()])
      .then(([spec, settings]) => {
        setSchema(spec);
        setModels(settings.ai.chat.candidates.filter((item) => item.enabled !== false).map((item) => item.id));
      })
      .catch((error) => toast.error(getErrorMessage(error, "加载可选项失败")));
  }, [open, schema]);

  const toggleType = (type: string) =>
    patch({ allowedTypes: form.allowedTypes.includes(type) ? form.allowedTypes.filter((item) => item !== type) : [...form.allowedTypes, type] });

  const save = async () => {
    if (!form.name.trim()) {
      toast.error("请填写名称");
      return;
    }
    setSaving(true);
    try {
      await onSubmit({ name: form.name.trim(), description: form.description.trim(), nodes: toPipelineNodes(form) });
    } catch (error) {
      toast.error(getErrorMessage(error, "保存失败"));
    } finally {
      setSaving(false);
    }
  };

  const excelAllowed = form.allowedTypes.length === 0 || form.allowedTypes.includes("EXCEL");

  return (
    <Dialog open={open} onOpenChange={(next) => (!next ? onClose() : null)}>
      <DialogContent className="flex max-h-[90vh] flex-col sm:max-w-[760px]">
        <DialogHeader>
          <DialogTitle>{pipeline ? "编辑数据通道" : "新建数据通道"}</DialogTitle>
          <DialogDescription>文档按下面的顺序处理。改完后，已入库的文档要重新分块才会生效</DialogDescription>
        </DialogHeader>
        <div className="sidebar-scroll -mx-1 flex-1 space-y-4 overflow-y-auto px-1">
          <div className="grid gap-4 md:grid-cols-2">
            <Field label="名称">
              <Input aria-label="名称" maxLength={60} value={form.name} onChange={(event) => patch({ name: event.target.value })} />
            </Field>
            <Field label="描述">
              <Input aria-label="描述" value={form.description} onChange={(event) => patch({ description: event.target.value })} />
            </Field>
          </div>

          <StepCard number={1} title="解析" hint="读出文字、表格和图片">
            <Field label="允许的文件类型">
              <div className="flex flex-wrap gap-x-5 gap-y-2">
                {FILE_TYPES.map(({ value, label }) => (
                  <label key={value} className="flex cursor-pointer items-center gap-2 text-sm">
                    <Checkbox checked={form.allowedTypes.includes(value)} onCheckedChange={() => toggleType(value)} />
                    {label}
                  </label>
                ))}
              </div>
              <p className="text-xs text-muted-foreground">{form.allowedTypes.length > 0 ? "其他类型会处理失败" : "都不选就是不限制"}</p>
            </Field>
            {excelAllowed && schema ? (
              <Field label={`Excel 的${schema.parseProfileLabel}`}>
                <Select value={form.parseProfile} onValueChange={(parseProfile) => patch({ parseProfile })}>
                  <SelectTrigger aria-label="表格结构"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {schema.parseProfiles.map((option) => <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>)}
                  </SelectContent>
                </Select>
                <p className="text-xs text-muted-foreground">{schema.parseProfiles.find((item) => item.value === form.parseProfile)?.hint}</p>
              </Field>
            ) : null}
          </StepCard>

          <StepCard number={2} title="全文加工" hint="可选，分块之前用模型处理整篇">
            <ProcessFields step="enhancer" form={form.enhancer} models={models} onChange={(enhancer) => patch({ enhancer })} />
          </StepCard>

          <StepCard number={3} title="分块" hint="和直接分块的参数一样">
            <label className="flex cursor-pointer items-center gap-2 text-sm">
              <Checkbox checked={form.wholeDocument} onCheckedChange={(checked) => patch({ wholeDocument: checked === true })} />
              整篇不分块
            </label>
            {!form.wholeDocument && schema ? (
              <div className="grid gap-4 md:grid-cols-2">
                {schema.budgetFields.map((field) => (
                  <div key={field.key} className="space-y-2">
                    <BudgetLabelRow field={field}><span className="text-sm font-medium">{field.label}</span></BudgetLabelRow>
                    <Input
                      type="number"
                      aria-label={field.label}
                      min={field.min}
                      max={field.max}
                      placeholder={`默认 ${field.defaultValue}`}
                      value={form.budget[field.key] ?? ""}
                      onChange={(event) => patch({ budget: { ...form.budget, [field.key]: event.target.value } })}
                    />
                  </div>
                ))}
              </div>
            ) : null}
          </StepCard>

          <StepCard number={4} title="分块加工" hint="可选，向量化之前用模型处理每一块">
            <ProcessFields step="enricher" form={form.enricher} models={models} onChange={(enricher) => patch({ enricher })} />
          </StepCard>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={saving}>取消</Button>
          <Button onClick={save} disabled={saving}>{saving ? "保存中..." : "保存"}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
