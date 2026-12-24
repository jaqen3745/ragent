import { useEffect, useRef, useState, type FormEvent } from "react";
import { ChevronDown, ChevronRight, FileUp, X } from "lucide-react";
import { toast } from "sonner";

import { Field } from "@/components/common/Field";
import { OptionSelect } from "@/components/common/OptionSelect";
import { BudgetInputs } from "@/components/ingestion/BudgetInputs";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, QUIET_FOCUS } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import {
  budgetFieldsFor,
  docExtension,
  hasParseProfile,
  parseProfileOf,
  sourceExtension,
  toSpecForm,
  toSpecJson,
  validateBudget
} from "@/lib/ingestionSpec";
import { cn } from "@/lib/utils";
import {
  updateDocument,
  uploadDocument,
  type IngestionSpecSchema,
  type KnowledgeDocument
} from "@/services/knowledgeService";
import type { IngestionPipeline } from "@/services/ingestionService";
import { getSystemSettings } from "@/services/settingsService";
import { showError } from "@/utils/error";
import { formatBytes } from "@/utils/format";

const SOURCE_OPTIONS = [
  { value: "file", label: "Local File" },
  { value: "url", label: "Remote URL" }
];

const PROCESS_MODE_OPTIONS = [
  { value: "chunk", label: "直接分块" },
  { value: "pipeline", label: "数据通道" }
];

const toForm = (doc: KnowledgeDocument | null, schema: IngestionSpecSchema | null) => ({
  sourceType: doc?.sourceType ?? "file",
  docName: doc?.docName ?? "",
  sourceLocation: doc?.sourceLocation ?? "",
  scheduleEnabled: Boolean(doc?.scheduleEnabled),
  scheduleCron: doc?.scheduleCron ?? "",
  processMode: doc?.processMode ?? "chunk",
  pipelineId: doc?.pipelineId ?? "",
  ...toSpecForm(doc?.ingestionSpec, schema)
});

interface DocumentDialogProps {
  kbId: string;
  /** 为空是上传 */
  doc: KnowledgeDocument | null;
  schema: IngestionSpecSchema | null;
  pipelines: IngestionPipeline[];
  onClose: () => void;
  onSaved: () => void;
}

/** 上传文档和编辑文档 */
export function DocumentDialog({ kbId, doc, schema, pipelines, onClose, onSaved }: DocumentDialogProps) {
  const [form, setForm] = useState(() => toForm(doc, schema));
  const [file, setFile] = useState<File | null>(null);
  const [maxFileSize, setMaxFileSize] = useState(Infinity);
  const [errors, setErrors] = useState<Record<string, string>>({});
  // 改过分块参数的文档，打开就展开
  const [showAdvanced, setShowAdvanced] = useState(Object.keys(form.budget).length > 0);
  const [saving, setSaving] = useState(false);
  const patch = (change: Partial<typeof form>) => setForm((prev) => ({ ...prev, ...change }));

  useEffect(() => {
    if (doc) return;
    getSystemSettings().then((settings) => setMaxFileSize(settings.upload.maxFileSize)).catch(console.error);
  }, [doc]);

  const isUrl = form.sourceType === "url";
  const isChunk = form.processMode === "chunk";
  const extension = doc ? docExtension(doc) : sourceExtension(isUrl ? null : file, form.sourceLocation);

  const validate = () => {
    const found: Record<string, string> = isChunk && schema ? validateBudget(form, schema) : {};
    if (doc && !form.docName.trim()) found.docName = "文档名称不能为空";
    if (isUrl && !form.sourceLocation.trim()) found.sourceLocation = "请输入来源地址";
    if (isUrl && form.scheduleEnabled && !form.scheduleCron.trim()) found.scheduleCron = "请输入定时频率";
    if (!isChunk && !form.pipelineId) found.pipelineId = "请选择数据通道";
    if (!doc && !isUrl && !file) found.file = "请选择文件";
    if (!doc && !isUrl && file && file.size > maxFileSize) found.file = `文件太大，最大允许 ${formatBytes(maxFileSize)}`;
    return found;
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const found = validate();
    setErrors(found);
    if (schema?.budgetFields.some(({ key }) => found[key])) setShowAdvanced(true);
    if (Object.keys(found).length > 0) return;

    const payload = {
      processMode: form.processMode,
      ...(isChunk ? { ingestionSpec: schema ? toSpecJson(form, schema, extension) : undefined } : { pipelineId: form.pipelineId }),
      ...(isUrl ? { sourceLocation: form.sourceLocation.trim(), scheduleCron: form.scheduleCron.trim() || undefined } : {})
    };
    setSaving(true);
    try {
      if (doc) {
        await updateDocument(doc.id, {
          ...payload,
          docName: form.docName.trim(),
          scheduleEnabled: isUrl ? Number(form.scheduleEnabled) : undefined
        });
        toast.success(isUrl && payload.sourceLocation !== doc.sourceLocation ? "已抓取新文件，重新分块后生效" : "更新成功");
      } else {
        await uploadDocument(kbId, {
          ...payload,
          sourceType: form.sourceType,
          file: isUrl ? undefined : file ?? undefined,
          scheduleEnabled: isUrl && form.scheduleEnabled
        });
        toast.success("上传成功");
      }
      onSaved();
    } catch (error) {
      showError(error, doc ? "更新失败" : "上传失败");
      setSaving(false);
    }
  };

  return (
    <Dialog open onOpenChange={onClose}>
      <DialogContent className="sidebar-scroll max-h-[90vh] overflow-y-auto sm:max-w-[620px]" {...QUIET_FOCUS}>
        <DialogHeader>
          <DialogTitle>{doc ? "编辑文档" : "上传文档"}</DialogTitle>
          <DialogDescription>
            {doc ? "修改文档配置，保存后需重新分块才会生效" : "支持本地文件或远程URL，并配置分块策略"}
          </DialogDescription>
        </DialogHeader>
        {/* 分块参数折叠时浏览器自带的校验会拦住提交又看不到原因，所以关掉，由上面的 validate 检查 */}
        <form className="space-y-4" noValidate onSubmit={(event) => void handleSubmit(event)}>
          <Field label="来源类型">
            <OptionSelect
              value={form.sourceType}
              options={SOURCE_OPTIONS}
              onChange={(sourceType) => patch({ sourceType })}
              disabled={doc !== null}
            />
          </Field>

          {doc ? (
            <Field label="文档名称" error={errors.docName}>
              <Input value={form.docName} onChange={(event) => patch({ docName: event.target.value })} />
            </Field>
          ) : null}

          {isUrl ? (
            <>
              <Field
                label="来源地址"
                hint={doc ? "改了地址，保存时会重新抓取，重新分块后生效" : "填写远程文档 URL"}
                error={errors.sourceLocation}
              >
                <Input
                  value={form.sourceLocation}
                  onChange={(event) => patch({ sourceLocation: event.target.value })}
                  placeholder="https://example.com/document.pdf"
                />
              </Field>
              <div className="space-y-3 rounded-lg border p-3">
                <label className="flex items-center justify-between">
                  <span>
                    <span className="block text-sm font-medium">开启定时拉取</span>
                    <span className="text-sm text-muted-foreground">开启后按频率自动更新文档</span>
                  </span>
                  <Checkbox
                    checked={form.scheduleEnabled}
                    onCheckedChange={(checked) => patch({ scheduleEnabled: checked === true })}
                  />
                </label>
                {form.scheduleEnabled ? (
                  <Field
                    label="拉取频率（Cron表达式）"
                    hint="例如：0 0 * * * * (每小时)，0 0 0 * * * (每天)"
                    error={errors.scheduleCron}
                  >
                    <Input
                      value={form.scheduleCron}
                      onChange={(event) => patch({ scheduleCron: event.target.value })}
                      placeholder="0 0 * * * *"
                    />
                  </Field>
                ) : null}
              </div>
            </>
          ) : doc ? null : (
            <Field label="本地文件" error={errors.file}>
              <FilePicker file={file} onChange={setFile} />
            </Field>
          )}

          <Field label="处理模式" hint="直接分块：按文档结构切分；数据通道：切分前后再让模型加工">
            <OptionSelect value={form.processMode} options={PROCESS_MODE_OPTIONS} onChange={(processMode) => patch({ processMode })} />
          </Field>

          {isChunk ? null : (
            <Field label="数据通道" error={errors.pipelineId}>
              <OptionSelect
                value={form.pipelineId}
                options={pipelines.map(({ id, name }) => ({ value: id, label: name }))}
                onChange={(pipelineId) => patch({ pipelineId })}
                placeholder={pipelines.length > 0 ? "选择数据通道" : "暂无数据通道"}
                disabled={pipelines.length === 0}
              />
            </Field>
          )}

          {isChunk && schema ? (
            <div className="space-y-3 rounded-lg border p-3">
              <p className="text-sm leading-relaxed text-muted-foreground">
                切法由文档结构决定：标题、表格、代码、列表各按自身边界切分，每块自动带上所属章节
              </p>
              {hasParseProfile(schema, extension) ? (
                <Field label={schema.parseProfileLabel} hint={parseProfileOf(schema, form.parseProfile)?.hint}>
                  <OptionSelect
                    value={form.parseProfile}
                    options={schema.parseProfiles}
                    onChange={(parseProfile) => patch({ parseProfile })}
                  />
                </Field>
              ) : null}
              <div className="flex items-center gap-3">
                <Switch checked={form.wholeDocument} onChange={(wholeDocument) => patch({ wholeDocument })} aria-label="整篇不分块" />
                <div>
                  <div className="text-sm font-medium">整篇不分块</div>
                  <div className="text-sm text-muted-foreground">开启后整个文档作为一个块入库</div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setShowAdvanced(!showAdvanced)}
                className="flex items-center gap-1 text-sm text-muted-foreground transition-colors hover:text-foreground"
              >
                {showAdvanced ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
                高级设置
                <span className="ml-1 text-xs">默认值适用于绝大多数文档</span>
              </button>
              {showAdvanced ? (
                <BudgetInputs
                  fields={budgetFieldsFor(schema, extension)}
                  values={form.budget}
                  errors={errors}
                  disabled={form.wholeDocument}
                  onChange={(budget) => patch({ budget })}
                />
              ) : null}
            </div>
          ) : null}

          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={saving}>取消</Button>
            <Button type="submit" disabled={saving}>{saving ? "保存中..." : doc ? "保存" : "上传"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** 点击或拖拽选择文件 */
function FilePicker({ file, onChange }: { file: File | null; onChange: (file: File | null) => void }) {
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  return (
    <div
      className={cn(
        "flex cursor-pointer select-none flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed p-6 transition-colors",
        dragging
          ? "border-primary bg-primary/5"
          : file
            ? "border-primary/40 bg-muted/30"
            : "border-muted-foreground/25 hover:border-primary/50 hover:bg-muted/50"
      )}
      onClick={() => inputRef.current?.click()}
      onDragOver={(event) => {
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node)) setDragging(false);
      }}
      onDrop={(event) => {
        event.preventDefault();
        setDragging(false);
        const dropped = event.dataTransfer.files[0];
        if (dropped) onChange(dropped);
      }}
    >
      <input
        ref={inputRef}
        type="file"
        className="hidden"
        accept=".pdf,.md,.markdown,.doc,.docx,.txt,.xlsx,.xls,.csv,.png,.jpg,.jpeg,.svg"
        onChange={(event) => {
          onChange(event.target.files?.[0] ?? null);
          // 清掉记录，再选同一个文件也能触发
          event.target.value = "";
        }}
      />
      <FileUp className={cn("h-7 w-7", file ? "text-primary" : "text-muted-foreground")} />
      {file ? (
        <>
          <div className="break-all px-2 text-center text-sm font-medium">{file.name}</div>
          <div className="text-xs text-muted-foreground">{formatBytes(file.size)}</div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground"
            onClick={(event) => {
              event.stopPropagation();
              onChange(null);
            }}
          >
            <X className="mr-1 h-3 w-3" />
            重新选择
          </Button>
        </>
      ) : (
        <>
          <div className="text-sm font-medium">拖拽文件到此处，或点击选择</div>
          <div className="text-xs text-muted-foreground">支持 PDF、Markdown、Word、Excel、TXT、图片(PNG/JPG)等格式</div>
        </>
      )}
    </div>
  );
}
