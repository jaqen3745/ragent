import type { ReactNode } from "react";
import { toast } from "sonner";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle
} from "@/components/ui/alert-dialog";
import { showError } from "@/utils/error";

export function ConfirmDialog({ open, title, description, confirmText, danger, onConfirm, onClose }: {
  open: boolean;
  title: ReactNode;
  description: ReactNode;
  confirmText: string;
  danger?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  return (
    <AlertDialog open={open} onOpenChange={(next) => !next && onClose()}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription asChild>
            <div>{description}</div>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>取消</AlertDialogCancel>
          <AlertDialogAction
            onClick={onConfirm}
            className={danger ? "bg-destructive text-destructive-foreground hover:bg-destructive/90" : undefined}
          >
            {confirmText}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** 删除确认：target 有值就打开，确认后删除并提示结果 */
export function DeleteDialog<T>({ target, title = "确认删除", description, remove, onDeleted, onClose }: {
  target: T | null;
  title?: string;
  description: (target: T) => ReactNode;
  remove: (target: T) => Promise<unknown>;
  onDeleted: () => void;
  onClose: () => void;
}) {
  const handleConfirm = async () => {
    if (!target) return;
    try {
      await remove(target);
      toast.success("删除成功");
      onDeleted();
    } catch (error) {
      showError(error, "删除失败");
    }
  };
  return (
    <ConfirmDialog
      open={target !== null}
      title={title}
      description={target ? description(target) : null}
      confirmText="删除"
      danger
      onConfirm={() => void handleConfirm()}
      onClose={onClose}
    />
  );
}
