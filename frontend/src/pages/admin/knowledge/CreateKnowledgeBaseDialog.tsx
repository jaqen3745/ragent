import { useEffect, useState, type FormEvent } from "react";
import { toast } from "sonner";

import { Field } from "@/components/common/Field";
import { OptionSelect } from "@/components/common/OptionSelect";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, QUIET_FOCUS } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { createKnowledgeBase } from "@/services/knowledgeService";
import { getSystemSettings, type ModelCandidate } from "@/services/settingsService";
import { showError } from "@/utils/error";

export function CreateKnowledgeBaseDialog({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const [form, setForm] = useState({ name: "", embeddingModel: "", collectionName: "" });
  const [errors, setErrors] = useState<Partial<typeof form>>({});
  const [models, setModels] = useState<ModelCandidate[]>([]);
  const [saving, setSaving] = useState(false);
  const patch = (change: Partial<typeof form>) => setForm((prev) => ({ ...prev, ...change }));

  useEffect(() => {
    getSystemSettings()
      .then((settings) => setModels(settings.ai.embedding.candidates.filter((item) => item.enabled !== false)))
      .catch((error) => showError(error, "加载模型列表失败"));
  }, []);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const found: typeof errors = {};
    if (!form.name.trim()) found.name = "请输入知识库名称";
    if (form.name.length > 50) found.name = "名称不能超过50个字符";
    if (!form.embeddingModel) found.embeddingModel = "请选择Embedding模型";
    if (!/^[a-z0-9]{1,50}$/.test(form.collectionName)) found.collectionName = "请输入 50 个字符以内的小写英文字母和数字";
    setErrors(found);
    if (Object.keys(found).length > 0) return;
    setSaving(true);
    try {
      await createKnowledgeBase(form);
      toast.success("创建成功");
      onCreated();
    } catch (error) {
      showError(error, "创建失败");
      setSaving(false);
    }
  };

  return (
    <Dialog open onOpenChange={onClose}>
      <DialogContent className="sm:max-w-[500px]" {...QUIET_FOCUS}>
        <DialogHeader>
          <DialogTitle>创建知识库</DialogTitle>
          <DialogDescription>创建一个新的知识库，用于存储和检索文档</DialogDescription>
        </DialogHeader>
        <form onSubmit={(event) => void handleSubmit(event)} className="space-y-4">
          <Field label="知识库名称" hint="为知识库起一个易于识别的名称" error={errors.name}>
            <Input value={form.name} onChange={(event) => patch({ name: event.target.value })} placeholder="例如：产品文档库" />
          </Field>
          <Field label="Embedding模型" hint="选择用于向量化文档的模型" error={errors.embeddingModel}>
            <OptionSelect
              value={form.embeddingModel}
              options={models.map(({ id, provider, model }) => ({ value: id, label: `${provider} · ${model}` }))}
              onChange={(embeddingModel) => patch({ embeddingModel })}
              placeholder="选择Embedding模型"
            />
          </Field>
          <Field label="Collection名称" hint="只能包含小写英文字母和数字" error={errors.collectionName}>
            <Input
              value={form.collectionName}
              onChange={(event) => patch({ collectionName: event.target.value })}
              placeholder="例如：productdocs"
            />
          </Field>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={saving}>取消</Button>
            <Button type="submit" disabled={saving}>{saving ? "创建中..." : "创建"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
