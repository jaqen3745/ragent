import { useState } from "react";
import { toast } from "sonner";

import { Field } from "@/components/common/Field";
import { FormDialog } from "@/components/common/FormDialog";
import { Input } from "@/components/ui/input";
import { changePassword } from "@/services/userService";

const FIELDS = [
  { key: "currentPassword", label: "当前密码", placeholder: "请输入当前密码", autoComplete: "current-password" },
  { key: "newPassword", label: "新密码", placeholder: "请输入新密码", autoComplete: "new-password" },
  { key: "confirmPassword", label: "确认新密码", placeholder: "再次输入新密码", autoComplete: "new-password" }
] as const;

export function ChangePasswordDialog({ onClose }: { onClose: () => void }) {
  const [form, setForm] = useState({ currentPassword: "", newPassword: "", confirmPassword: "" });

  const handleSave = async () => {
    const { currentPassword, newPassword, confirmPassword } = form;
    if (!currentPassword || !newPassword) {
      toast.error("请输入当前密码和新密码");
      return;
    }
    if (newPassword !== confirmPassword) {
      toast.error("两次输入的新密码不一致");
      return;
    }
    await changePassword({ currentPassword, newPassword });
    toast.success("密码已更新");
    onClose();
  };

  return (
    <FormDialog
      title="修改密码"
      description="请输入当前密码与新密码"
      className="sm:max-w-[420px]"
      onSave={handleSave}
      onClose={onClose}
    >
      {FIELDS.map(({ key, label, placeholder, autoComplete }) => (
        <Field key={key} label={label}>
          <Input
            type="password"
            value={form[key]}
            onChange={(event) => setForm((prev) => ({ ...prev, [key]: event.target.value }))}
            placeholder={placeholder}
            autoComplete={autoComplete}
          />
        </Field>
      ))}
    </FormDialog>
  );
}
