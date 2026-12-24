import { useState } from "react";
import { Bot, ChevronDown, ChevronRight, ChevronsLeft, ChevronsRight } from "lucide-react";
import { Link, useLocation } from "react-router-dom";

import { cn } from "@/lib/utils";
import { isActive, MENU, type MenuItem } from "./adminMenu";

export function AdminSidebar({ collapsed, onToggle }: { collapsed: boolean; onToggle: () => void }) {
  return (
    <aside className={cn("admin-sidebar", collapsed && "admin-sidebar--collapsed")}>
      <div className="admin-sidebar__brand">
        <div className={cn("flex items-center gap-3", collapsed && "justify-center")}>
          <div className="admin-sidebar__logo">
            <Bot className="h-[22px] w-[22px]" />
          </div>
          {collapsed ? null : (
            <div className="min-w-0">
              <h1 className="admin-sidebar__title">Ragent AI 管理后台</h1>
              <p className="admin-sidebar__subtitle">Knowledge Console</p>
            </div>
          )}
        </div>
      </div>

      <nav className="flex-1 space-y-4 px-2 pb-4">
        {MENU.map((group) => (
          <div key={group.title} className="space-y-2">
            {collapsed ? null : <p className="admin-sidebar__group-title">{group.title}</p>}
            <div className="space-y-1">
              {/* 收起时没地方放分组，子菜单直接平铺 */}
              {(collapsed ? group.items.flatMap((item) => item.children ?? item) : group.items).map((item) =>
                item.children ? (
                  <MenuGroup key={item.label} item={item} />
                ) : (
                  <MenuLink key={item.label} item={item} collapsed={collapsed} />
                )
              )}
            </div>
          </div>
        ))}
      </nav>

      <div className="admin-sidebar__footer space-y-2">
        <button type="button" className="admin-sidebar__collapse" onClick={onToggle}>
          {collapsed ? <ChevronsRight className="h-4 w-4" /> : <ChevronsLeft className="h-4 w-4" />}
          {collapsed ? null : <span>收起侧边栏</span>}
        </button>
      </div>
    </aside>
  );
}

function MenuLink({ item, collapsed, className }: { item: MenuItem; collapsed?: boolean; className?: string }) {
  const active = isActive(item, useLocation().pathname);
  return (
    <Link
      to={item.path}
      title={collapsed ? item.label : undefined}
      className={cn("admin-sidebar__item", active && "admin-sidebar__item--active", collapsed && "justify-center", className)}
    >
      <span className={cn("admin-sidebar__item-indicator", active && "is-active")} />
      <item.icon className={cn("admin-sidebar__item-icon", item.iconClass)} />
      <span className={collapsed ? "sr-only" : undefined}>{item.label}</span>
    </Link>
  );
}

function MenuGroup({ item }: { item: MenuItem }) {
  const [open, setOpen] = useState(true);
  const active = isActive(item, useLocation().pathname);
  const Chevron = open ? ChevronDown : ChevronRight;
  return (
    <div className="space-y-1">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        className={cn(
          "admin-sidebar__item admin-sidebar__item--group w-full text-white/60",
          active && "admin-sidebar__item--group-active text-white"
        )}
      >
        <span className={cn("admin-sidebar__item-indicator", active && "is-group-active")} />
        <item.icon className={cn("admin-sidebar__item-icon", item.iconClass)} />
        <span className="flex-1 text-left">{item.label}</span>
        <Chevron className="h-4 w-4 text-white/60" />
      </button>
      {open ? (
        <div className="ml-6 space-y-1">
          {item.children?.map((child) => <MenuLink key={child.path} item={child} className="text-[13px]" />)}
        </div>
      ) : null}
    </div>
  );
}
