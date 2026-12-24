import ReactMarkdown from "react-markdown";

import { MARKDOWN_PLUGINS, MarkdownImage } from "@/components/common/markdown";

/**
 * 模型文本按 .agent-md 的实验台排版渲染
 * react-markdown v9 不再收 className 必须自己包 div 否则排版全失效
 * 代码块不做语法高亮 走纸底 mono 素块；流式半截 markdown 未闭合语法会退化成原文 不会炸
 */
export function AgentMarkdownRenderer({ content }: { content: string }) {
  return (
    <div className="agent-md">
      <ReactMarkdown
        {...MARKDOWN_PLUGINS}
        components={{
          img: ({ src, alt, title, width, height }) => (
            <MarkdownImage
              {...{ src, alt, title, width, height }}
              errorClassName="my-2 text-[length:var(--agent-t-sm)] text-[color:var(--agent-faint)] [&>svg]:stroke-[1.5]"
            />
          ),
          a: ({ children, href, title }) => (
            <a target="_blank" rel="noreferrer" href={href} title={title}>
              {children}
            </a>
          )
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
