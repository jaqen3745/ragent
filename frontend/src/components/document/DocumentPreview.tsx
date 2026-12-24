import { lazy, Suspense, useEffect, useState, type ReactNode } from "react";
import { Download } from "lucide-react";

import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { csvToMarkdown } from "@/lib/csvToMarkdown";
import { downloadDocument } from "@/lib/downloadDocument";
import { fetchDocumentFile, previewDocument, type KnowledgeDocument } from "@/services/knowledgeService";

// 三个查看器都较重，用到时才加载
const SpreadsheetPreview = lazy(() =>
  import("@/components/document/SpreadsheetPreview").then((m) => ({ default: m.SpreadsheetPreview }))
);
const DocxPreview = lazy(() => import("@/components/document/DocxPreview").then((m) => ({ default: m.DocxPreview })));
const PdfPreview = lazy(() => import("@/components/document/PdfPreview").then((m) => ({ default: m.PdfPreview })));

const IMAGE_MIME_TYPES: Record<string, string> = {
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  svg: "image/svg+xml",
  gif: "image/gif",
  webp: "image/webp",
  bmp: "image/bmp"
};

/** 直接显示原文件的类型，弹窗里撑满高度 */
const VIEWERS: Record<string, (docId: string) => ReactNode> = {
  pdf: (docId) => <PdfPreview docId={docId} />,
  docx: (docId) => <DocxPreview docId={docId} />,
  xlsx: (docId) => <SpreadsheetPreview docId={docId} />,
  xls: (docId) => <SpreadsheetPreview docId={docId} />
};
const TEXT_TYPES = ["markdown", "csv", "txt"];

const typeOf = (fileType?: string | null) => fileType?.toLowerCase() ?? "";
export const isFullHeight = (fileType?: string | null) => typeOf(fileType) in VIEWERS || typeOf(fileType) in IMAGE_MIME_TYPES;
export const isPreviewable = (fileType?: string | null) => isFullHeight(fileType) || TEXT_TYPES.includes(typeOf(fileType));

type PreviewDoc = Pick<KnowledgeDocument, "id" | "docName" | "fileType">;

/** 按文件类型预览原文件，不支持或加载失败时给下载入口 */
export function DocumentPreview({ doc }: { doc: PreviewDoc }) {
  const type = typeOf(doc.fileType);
  if (VIEWERS[type]) return <Suspense fallback={<Centered>加载中…</Centered>}>{VIEWERS[type](doc.id)}</Suspense>;
  if (type in IMAGE_MIME_TYPES) return <ImagePreview doc={doc} />;
  if (TEXT_TYPES.includes(type)) return <TextPreview doc={doc} />;
  return <DownloadFallback doc={doc} />;
}

function Centered({ children }: { children: ReactNode }) {
  return <div className="flex flex-1 items-center justify-center py-16 text-sm text-muted-foreground">{children}</div>;
}

function DownloadFallback({ doc }: { doc: PreviewDoc }) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-3 py-16 text-sm text-muted-foreground">
      <span>该格式暂不支持在线预览</span>
      <button
        type="button"
        onClick={() => void downloadDocument(doc)}
        className="inline-flex items-center gap-1.5 rounded-full border border-[#EAEAEA] bg-[#F7F7F8] px-3 py-1.5 text-[#666666] transition-colors hover:border-[#DCDCDC] hover:bg-[#F0F0F1] hover:text-[#1A1A1A]"
      >
        <Download className="h-3.5 w-3.5" />
        下载原文件
      </button>
    </div>
  );
}

/** 登录状态只在请求头里，img 直接指向接口地址拿不到图片，要先下载 */
function ImagePreview({ doc }: { doc: PreviewDoc }) {
  const [url, setUrl] = useState("");
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    let objectUrl = "";
    fetchDocumentFile(doc.id)
      .then((buffer) => {
        if (!active) return;
        objectUrl = URL.createObjectURL(new Blob([buffer], { type: IMAGE_MIME_TYPES[typeOf(doc.fileType)] }));
        setUrl(objectUrl);
      })
      .catch(() => active && setFailed(true));
    return () => {
      active = false;
      URL.revokeObjectURL(objectUrl);
    };
  }, [doc]);

  if (failed) return <DownloadFallback doc={doc} />;
  if (!url) return <Centered>加载中…</Centered>;
  return (
    <div className="flex flex-1 items-center justify-center overflow-auto bg-[#F7F7F8] p-4">
      <img className="max-h-full max-w-full object-contain" src={url} alt={doc.docName} onError={() => setFailed(true)} />
    </div>
  );
}

const loadText = async (doc: PreviewDoc) => {
  if (typeOf(doc.fileType) === "markdown") return previewDocument(doc.id);
  const text = new TextDecoder("utf-8").decode(await fetchDocumentFile(doc.id));
  return typeOf(doc.fileType) === "csv" ? csvToMarkdown(text) : text;
};

function TextPreview({ doc }: { doc: PreviewDoc }) {
  const [text, setText] = useState<string>();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    loadText(doc)
      .then((content) => active && setText(content))
      .catch(() => active && setFailed(true));
    return () => {
      active = false;
    };
  }, [doc]);

  if (failed) return <DownloadFallback doc={doc} />;
  if (text === undefined) return <Centered>正在加载文档内容…</Centered>;
  if (typeOf(doc.fileType) === "txt") {
    return (
      <div className="flex-1 overflow-auto px-6 py-4">
        <pre className="whitespace-pre-wrap break-words font-mono text-sm leading-6 text-foreground">{text}</pre>
      </div>
    );
  }
  // Markdown 开头用 --- 包起来的元信息单独显示
  const [, head, body = text] = /^---\n([\s\S]*?)\n---\n([\s\S]*)$/.exec(text) ?? [];
  return (
    <div className="flex-1 overflow-y-auto">
      {head ? (
        <pre className="mx-6 mt-4 overflow-auto rounded-lg border bg-slate-50 px-4 py-3 font-mono text-xs leading-relaxed text-slate-600">
          {head}
        </pre>
      ) : null}
      <div className="px-6 py-4">
        <MarkdownRenderer content={body} />
      </div>
    </div>
  );
}
