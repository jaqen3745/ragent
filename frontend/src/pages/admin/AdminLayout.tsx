import { useState } from "react";
import { ChevronDown, Github, KeyRound, LogOut, Menu, MessageSquare } from "lucide-react";
import { Link, Outlet, useLocation, useNavigate } from "react-router-dom";

import { Avatar } from "@/components/common/Avatar";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger
} from "@/components/ui/dropdown-menu";
import { useGitHubStars } from "@/hooks/useGitHubStars";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { breadcrumbsOf } from "./adminMenu";
import { AdminSearch } from "./AdminSearch";
import { AdminSidebar } from "./AdminSidebar";
import { ChangePasswordDialog } from "./ChangePasswordDialog";

const compactCount = (count: number) => (count < 1000 ? String(count) : `${parseFloat((count / 1000).toFixed(1))}k`);

export function AdminLayout() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const { user, logout } = useAuthStore();
  const starCount = useGitHubStars();
  const [collapsed, setCollapsed] = useState(false);
  const [changingPassword, setChangingPassword] = useState(false);
  const username = user?.username || "管理员";
  const breadcrumbs = breadcrumbsOf(pathname);

  const handleLogout = async () => {
    await logout();
    navigate("/login");
  };

  return (
    <div className="admin-layout flex h-screen">
      <AdminSidebar collapsed={collapsed} onToggle={() => setCollapsed(!collapsed)} />

      <div
        className={cn(
          "admin-main flex min-h-screen flex-1 flex-col overflow-auto",
          pathname.startsWith("/admin/dashboard") && "dashboard-scroll-shell"
        )}
      >
        <header className="admin-topbar">
          <div className="admin-topbar-inner">
            <div className="flex items-center gap-3">
              <Button
                variant="ghost"
                size="icon"
                className="lg:hidden"
                onClick={() => setCollapsed(!collapsed)}
                aria-label="切换侧边栏"
              >
                <Menu className="h-5 w-5" />
              </Button>
              <AdminSearch />
            </div>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                className="hidden items-center gap-2 sm:inline-flex"
                onClick={() => window.open("/chat", "_blank")}
              >
                <MessageSquare className="h-4 w-4" />
                返回聊天
              </Button>
              <a
                href="https://github.com/nageoffer/ragent"
                target="_blank"
                rel="noreferrer"
                className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-sm text-slate-600 transition hover:bg-slate-100 hover:text-slate-900"
                aria-label="打开 GitHub 仓库"
              >
                <Github className="h-4 w-4" />
                <span className="font-medium">Star</span>
                <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-600">
                  {starCount === null ? "--" : compactCount(starCount)}
                </span>
              </a>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <button
                    type="button"
                    className="flex items-center gap-2 rounded-full border border-slate-200 bg-white px-2.5 py-1.5 text-sm text-slate-600 shadow-sm"
                    aria-label="用户菜单"
                  >
                    <Avatar
                      name={username}
                      src={user?.avatar?.trim() || undefined}
                      className="h-8 w-8 border-slate-200 bg-indigo-50 text-xs font-semibold text-indigo-600"
                    />
                    <span className="hidden sm:inline">{username}</span>
                    <ChevronDown className="h-4 w-4 text-slate-400" />
                  </button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" sideOffset={8} className="w-44">
                  <div className="px-3 py-2 text-xs text-slate-500">{username} · 管理员</div>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem onClick={() => setChangingPassword(true)}>
                    <KeyRound className="mr-2 h-4 w-4" />
                    修改密码
                  </DropdownMenuItem>
                  <DropdownMenuItem onClick={() => void handleLogout()} className="text-rose-600 focus:text-rose-600">
                    <LogOut className="mr-2 h-4 w-4" />
                    退出登录
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          </div>
        </header>

        <div className="admin-content">
          <nav className="admin-breadcrumbs" aria-label="面包屑">
            {breadcrumbs.map(({ label, path }, index) => {
              const isLast = index === breadcrumbs.length - 1;
              return (
                <span key={label} className="flex items-center gap-2">
                  {isLast || !path ? <span className={isLast ? "text-slate-700" : undefined}>{label}</span> : <Link to={path}>{label}</Link>}
                  {isLast ? null : <span>/</span>}
                </span>
              );
            })}
          </nav>
          <Outlet />
        </div>
      </div>

      {changingPassword ? <ChangePasswordDialog onClose={() => setChangingPassword(false)} /> : null}
    </div>
  );
}
