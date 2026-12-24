import {
  Bot,
  ClipboardList,
  Database,
  GitBranch,
  KeyRound,
  Layers,
  LayoutDashboard,
  Lightbulb,
  Settings,
  ShieldCheck,
  Sparkles,
  Upload,
  Users,
  type LucideIcon
} from "lucide-react";

export interface MenuItem {
  path: string;
  label: string;
  icon: LucideIcon;
  /** 字形本身偏小的图标，放大一点跟同栏其他图标找齐 */
  iconClass?: string;
  children?: MenuItem[];
}

export const MENU: Array<{ title: string; items: MenuItem[] }> = [
  {
    title: "导航",
    items: [
      { path: "/admin/dashboard", label: "Dashboard", icon: LayoutDashboard },
      { path: "/admin/agents", label: "智能体管理", icon: Bot, iconClass: "admin-sidebar__item-icon--optical-lg" },
      { path: "/admin/agent-skills", label: "技能管理", icon: Sparkles },
      { path: "/admin/knowledge", label: "知识库管理", icon: Database },
      {
        path: "/admin/intent-tree",
        label: "意图管理",
        icon: Layers,
        children: [
          { path: "/admin/intent-tree", label: "意图树配置", icon: GitBranch },
          { path: "/admin/intent-list", label: "意图列表", icon: ClipboardList }
        ]
      },
      { path: "/admin/ingestion", label: "数据通道", icon: Upload },
      { path: "/admin/mappings", label: "关键词映射", icon: KeyRound },
      { path: "/admin/change-logs", label: "审计日志", icon: ShieldCheck }
    ]
  },
  {
    title: "设置",
    items: [
      { path: "/admin/users", label: "用户管理", icon: Users },
      { path: "/admin/sample-questions", label: "示例问题", icon: Lightbulb },
      { path: "/admin/settings", label: "系统设置", icon: Settings }
    ]
  }
];

/** 列表页往里走一层的名字 */
const DETAIL_LABELS: Record<string, string> = {
  "/admin/knowledge": "文档管理",
  "/admin/agents": "提示词配置",
  "/admin/intent-list": "编辑节点"
};

export const isActive = (item: MenuItem, pathname: string): boolean =>
  item.children
    ? item.children.some((child) => isActive(child, pathname))
    : pathname === item.path || pathname.startsWith(`${item.path}/`);

/** 面包屑：首页 / 菜单组 / 菜单项 / 里面的页面 */
export const breadcrumbsOf = (pathname: string) => {
  const items = MENU.flatMap((group) => group.items);
  const parent = items.find((item) => isActive(item, pathname));
  const leaf = parent?.children?.find((child) => isActive(child, pathname));
  const current = leaf ?? parent;
  const crumbs = [{ label: "首页", path: "/admin/dashboard" }, ...[parent, leaf].filter((item) => item !== undefined)]
    .map(({ label, path }) => ({ label, path }));
  if (current && pathname !== current.path && DETAIL_LABELS[current.path]) {
    crumbs.push({ label: DETAIL_LABELS[current.path], path: "" });
  }
  if (pathname.includes("/docs/")) crumbs.push({ label: "分块管理", path: "" });
  return crumbs;
};
