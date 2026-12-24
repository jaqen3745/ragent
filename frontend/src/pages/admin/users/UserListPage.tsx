import { useState } from "react";
import { UserPlus } from "lucide-react";
import { toast } from "sonner";

import { DeleteButton, EditButton, ListState, PageHeader, Pagination, RefreshButton, SearchBox } from "@/components/admin/ListPage";
import { Avatar } from "@/components/common/Avatar";
import { DeleteDialog } from "@/components/common/ConfirmDialog";
import { Field } from "@/components/common/Field";
import { FormDialog } from "@/components/common/FormDialog";
import { OptionSelect } from "@/components/common/OptionSelect";
import { RelativeTime } from "@/components/RelativeTime";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { usePagedList } from "@/hooks/usePagedList";
import { createUser, deleteUser, getUsersPage, updateUser, type UserItem } from "@/services/userService";

const ROLE_OPTIONS = [
  { value: "admin", label: "管理员" },
  { value: "user", label: "成员" }
];

/** 默认管理员不能改也不能删 */
const isProtected = (user: UserItem) => user.username === "admin";

export function UserListPage() {
  const list = usePagedList(getUsersPage, "", "加载用户列表失败");
  // undefined 是没打开，null 是新建
  const [editing, setEditing] = useState<UserItem | null | undefined>();
  const [deleting, setDeleting] = useState<UserItem | null>(null);

  return (
    <div className="admin-page">
      <PageHeader title="用户管理" subtitle="管理后台账号与角色权限">
        <SearchBox placeholder="搜索用户名或角色" onSearch={list.search} className="w-[220px]" />
        <RefreshButton onClick={list.reloadFirst} />
        <Button className="admin-primary-gradient" onClick={() => setEditing(null)}>
          <UserPlus className="mr-2 h-4 w-4" />
          新增用户
        </Button>
      </PageHeader>

      <Card>
        <CardContent className="pt-6">
          <ListState loading={list.loading} empty={list.records.length === 0 && "暂无用户"}>
            <Table className="min-w-[860px]">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[240px]">用户</TableHead>
                  <TableHead className="w-[140px]">角色</TableHead>
                  <TableHead className="w-[180px]">创建时间</TableHead>
                  <TableHead className="w-[180px]">更新时间</TableHead>
                  <TableHead className="w-[160px]">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.records.map((user) => (
                  <TableRow key={user.id}>
                    <TableCell>
                      <div className="flex items-center gap-3">
                        <Avatar
                          name={user.username}
                          src={user.avatar?.trim() || undefined}
                          className="h-9 w-9 border-slate-200 bg-indigo-50 text-xs font-semibold text-indigo-600"
                        />
                        <div>
                          <div className="font-medium text-slate-900">{user.username}</div>
                          {isProtected(user) ? <div className="text-xs text-slate-400">默认管理员</div> : null}
                        </div>
                      </div>
                    </TableCell>
                    <TableCell>
                      <Badge variant={user.role === "admin" ? "default" : "secondary"}>
                        {user.role === "admin" ? "管理员" : "成员"}
                      </Badge>
                    </TableCell>
                    <TableCell><RelativeTime value={user.createTime} /></TableCell>
                    <TableCell><RelativeTime value={user.updateTime} /></TableCell>
                    <TableCell>
                      <div className="flex gap-2">
                        <EditButton disabled={isProtected(user)} onClick={() => setEditing(user)} />
                        <DeleteButton disabled={isProtected(user)} onClick={() => setDeleting(user)} />
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </ListState>
        </CardContent>
      </Card>

      <Pagination page={list.page} onPageChange={list.setPageNo} />

      <DeleteDialog
        target={deleting}
        description={() => "此操作将永久删除该用户，无法恢复。确定要继续吗？"}
        remove={(user) => deleteUser(user.id)}
        onDeleted={list.reloadFirst}
        onClose={() => setDeleting(null)}
      />

      {editing !== undefined ? (
        <UserDialog
          user={editing}
          onClose={() => setEditing(undefined)}
          onSaved={() => {
            setEditing(undefined);
            if (editing) list.reload();
            else list.reloadFirst();
          }}
        />
      ) : null}
    </div>
  );
}

function UserDialog({ user, onClose, onSaved }: { user: UserItem | null; onClose: () => void; onSaved: () => void }) {
  const [form, setForm] = useState({
    username: user?.username ?? "",
    password: "",
    role: user?.role ?? "user",
    avatar: user?.avatar ?? ""
  });
  const patch = (change: Partial<typeof form>) => setForm((prev) => ({ ...prev, ...change }));

  const handleSave = async () => {
    const username = form.username.trim();
    const password = form.password.trim();
    const avatar = form.avatar.trim();
    if (!username) {
      toast.error("请输入用户名");
      return;
    }
    if (!user && !password) {
      toast.error("请输入初始密码");
      return;
    }
    if (user) {
      // 头像清空时传空字符串，不传会被当成不修改
      await updateUser(user.id, { username, role: form.role, avatar, password: password || undefined });
    } else {
      await createUser({ username, password, role: form.role, avatar: avatar || undefined });
    }
    toast.success(user ? "更新成功" : "创建成功");
    onSaved();
  };

  return (
    <FormDialog
      title={user ? "编辑用户" : "新增用户"}
      description={user ? "更新账号信息，密码留空则不修改" : "配置账号基本信息"}
      className="sm:max-w-[420px]"
      onSave={handleSave}
      onClose={onClose}
    >
      <Field label="用户名">
        <Input value={form.username} onChange={(event) => patch({ username: event.target.value })} placeholder="请输入用户名" />
      </Field>
      <Field label="密码">
        <Input
          type="password"
          value={form.password}
          onChange={(event) => patch({ password: event.target.value })}
          placeholder={user ? "留空则不修改" : "设置初始密码"}
        />
      </Field>
      <Field label="角色">
        <OptionSelect value={form.role} options={ROLE_OPTIONS} onChange={(role) => patch({ role })} />
      </Field>
      <Field label="头像">
        <Input value={form.avatar} onChange={(event) => patch({ avatar: event.target.value })} placeholder="可选，填写头像 URL" />
      </Field>
    </FormDialog>
  );
}
