import { X } from "lucide-react";

import { DocumentPreview, isFullHeight } from "@/components/document/DocumentPreview";
import { Dialog, DialogClose, DialogContent, DialogTitle, QUIET_FOCUS } from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import type { KnowledgeDocument } from "@/services/knowledgeService";

export function DocumentPreviewDialog({ doc, onClose }: { doc: KnowledgeDocument; onClose: () => void }) {
  return (
    <Dialog open onOpenChange={onClose}>
      <DialogContent
        hideClose
        // 正文区用纯白：PDF 和 Word 页面本身是白的，底色带灰会在四周描出一圈框
        className={cn(
          "flex flex-col overflow-hidden bg-white p-0",
          isFullHeight(doc.fileType) ? "h-[92vh] sm:max-w-[1100px]" : "max-h-[90vh] sm:max-w-[900px]"
        )}
        aria-describedby={undefined}
        {...QUIET_FOCUS}
      >
        <div className="sticky top-0 z-10 flex items-center justify-between border-b bg-card px-6 py-3">
          <DialogTitle className="truncate text-sm font-medium text-muted-foreground">{doc.docName}</DialogTitle>
          <DialogClose className="rounded-md p-1.5 opacity-50 transition-all hover:bg-muted hover:opacity-100 focus-visible:outline-none">
            <X className="h-3.5 w-3.5" />
          </DialogClose>
        </div>
        <DocumentPreview doc={doc} />
      </DialogContent>
    </Dialog>
  );
}
