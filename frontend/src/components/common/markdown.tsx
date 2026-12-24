import { useState, type ImgHTMLAttributes } from "react";
import { ImageIcon } from "lucide-react";
import type { Options } from "react-markdown";
import rehypeRaw from "rehype-raw";
import rehypeSanitize from "rehype-sanitize";
import remarkCjkFriendly from "remark-cjk-friendly";
import remarkGfm from "remark-gfm";

import { cn } from "@/lib/utils";

/** 两处 Markdown 渲染共用：表格等扩展语法、中文加粗、允许内嵌 HTML 但过滤危险标签 */
export const MARKDOWN_PLUGINS: Pick<Options, "remarkPlugins" | "rehypePlugins"> = {
  remarkPlugins: [[remarkGfm, { singleTilde: false }], remarkCjkFriendly],
  rehypePlugins: [rehypeRaw, rehypeSanitize]
};

interface MarkdownImageProps extends ImgHTMLAttributes<HTMLImageElement> {
  /** 加载失败时那行提示的样式 */
  errorClassName: string;
}

export function MarkdownImage({ alt = "", errorClassName, ...props }: MarkdownImageProps) {
  const [failed, setFailed] = useState(false);
  if (failed) {
    return (
      <span className={cn("flex items-center gap-2", errorClassName)}>
        <ImageIcon className="h-4 w-4" />
        <span>图片加载失败</span>
      </span>
    );
  }
  return <img {...props} alt={alt} onError={() => setFailed(true)} loading="lazy" />;
}
