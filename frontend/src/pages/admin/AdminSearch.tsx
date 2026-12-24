import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Search } from "lucide-react";
import { useNavigate } from "react-router-dom";

import { Input } from "@/components/ui/input";
import {
  getKnowledgeBases,
  searchKnowledgeDocuments,
  type KnowledgeBase,
  type KnowledgeDocumentSearchItem
} from "@/services/knowledgeService";

interface Suggestion {
  id: string;
  title: string;
  subtitle: string;
  path: string;
}

const kbSuggestion = (kb: KnowledgeBase): Suggestion => ({
  id: kb.id,
  title: kb.name,
  subtitle: kb.collectionName,
  path: `/admin/knowledge/${kb.id}`
});

const docSuggestion = (doc: KnowledgeDocumentSearchItem): Suggestion => ({
  id: doc.id,
  title: doc.docName,
  subtitle: doc.kbName || `知识库 ${doc.kbId}`,
  path: `/admin/knowledge/${doc.kbId}/docs/${doc.id}`
});

/** 顶栏搜索：边输边提示知识库和文档，回车进第一条，没有匹配的就去知识库列表搜 */
export function AdminSearch() {
  const navigate = useNavigate();
  const inputRef = useRef<HTMLInputElement>(null);
  const [text, setText] = useState("");
  const [focused, setFocused] = useState(false);
  // 为空表示还没有结果
  const [groups, setGroups] = useState<Array<{ title: string; items: Suggestion[] }> | null>(null);
  const keyword = text.trim();

  useEffect(() => {
    if (!keyword) {
      setGroups(null);
      return;
    }
    let active = true;
    const timer = window.setTimeout(async () => {
      const [bases, docs] = await Promise.all([
        getKnowledgeBases(6, keyword),
        searchKnowledgeDocuments(keyword, 6)
      ]).catch(() => [[], []]);
      if (!active) return;
      setGroups([
        { title: "知识库", items: bases.map(kbSuggestion) },
        { title: "文档", items: docs.map(docSuggestion) }
      ].filter(({ items }) => items.length > 0));
    }, 200);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [keyword]);

  const go = (path: string) => {
    inputRef.current?.blur();
    setText("");
    navigate(path);
  };

  const handleKeyDown = (event: KeyboardEvent) => {
    if (event.key === "Escape") inputRef.current?.blur();
    if (event.key === "Enter" && keyword) {
      go(groups?.[0]?.items[0].path ?? `/admin/knowledge?name=${encodeURIComponent(keyword)}`);
    }
  };

  return (
    <div className="admin-topbar-search">
      <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
      <Input
        ref={inputRef}
        value={text}
        onChange={(event) => setText(event.target.value)}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        onKeyDown={handleKeyDown}
        name="kb-search"
        autoComplete="off"
        spellCheck={false}
        placeholder="筛选知识库..."
        className="pl-10 pr-16"
      />
      <span className="admin-topbar-kbd">Ctrl K</span>
      {focused && keyword ? (
        // 按下时不让输入框失焦，否则提示框先关掉，点不到
        <div className="admin-topbar-suggest" onMouseDown={(event) => event.preventDefault()}>
          {groups?.length ? null : (
            <div className="admin-topbar-suggest-item text-slate-400">{groups ? "暂无匹配结果" : "搜索中..."}</div>
          )}
          {groups?.map((group) => (
            <div key={group.title} className="admin-topbar-suggest-section">
              <div className="admin-topbar-suggest-group">{group.title}</div>
              {group.items.map((item) => (
                <button key={item.id} type="button" className="admin-topbar-suggest-item" onClick={() => go(item.path)}>
                  <span className="font-medium text-slate-900">{item.title}</span>
                  <span className="text-xs text-slate-400">{item.subtitle}</span>
                </button>
              ))}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}
