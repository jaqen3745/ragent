import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Plus, Power } from "lucide-react";
import { toast } from "sonner";

import { DeleteButton, EditButton, ListState, PageHeader, Pagination, RefreshButton, SearchBox } from "@/components/admin/ListPage";
import { ConfirmDialog, DeleteDialog } from "@/components/common/ConfirmDialog";
import { RelativeTime } from "@/components/RelativeTime";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { usePagedList } from "@/hooks/usePagedList";
import {
  deleteAgentSkill,
  getAgentSkillsPage,
  toggleAgentSkillEnabled,
  type AgentSkill
} from "@/services/agentSkillService";
import { showError } from "@/utils/error";

export function AgentSkillPage() {
  const navigate = useNavigate();
  const list = usePagedList(getAgentSkillsPage, "", "加载技能失败");
  const [deleting, setDeleting] = useState<AgentSkill | null>(null);
  const [disabling, setDisabling] = useState<AgentSkill | null>(null);

  const toggleEnabled = async (item: AgentSkill) => {
    try {
      await toggleAgentSkillEnabled(item.id, !item.enabled);
      toast.success(`「${item.name}」已${item.enabled ? "停用" : "启用"}`);
      list.reload();
    } catch (error) {
      showError(error, "操作失败");
    }
  };

  // 停用会让它解锁的工具重新直接暴露，带解锁工具的技能停用前先确认
  const handleToggle = (item: AgentSkill) => {
    if (item.enabled && item.toolIds.length > 0) setDisabling(item);
    else void toggleEnabled(item);
  };

  return (
    <div className="admin-page">
      <PageHeader
        title="技能管理"
        subtitle="技能是写给模型看的办事手册，智能体先看清单再决定要不要展开正文；勾选为解锁项的工具要先加载手册才对模型可见"
      >
        <SearchBox placeholder="搜索技能名称/标识/场景" onSearch={list.search} className="w-[240px]" />
        <RefreshButton onClick={list.reloadFirst} />
        <Button className="admin-primary-gradient" onClick={() => navigate("/admin/agent-skills/new")}>
          <Plus className="mr-2 h-4 w-4" />
          新建技能
        </Button>
      </PageHeader>

      <Card>
        <CardContent className="pt-6">
          <ListState loading={list.loading} empty={list.records.length === 0 && "暂无技能，点击上方按钮新建"}>
            <Table className="min-w-[1020px]">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[200px]">技能名称</TableHead>
                  <TableHead className="w-[170px]">技能标识</TableHead>
                  <TableHead className="w-[300px]">适用场景</TableHead>
                  <TableHead className="w-[110px] whitespace-nowrap">解锁工具</TableHead>
                  <TableHead className="w-[80px]">状态</TableHead>
                  <TableHead className="w-[160px]">更新时间</TableHead>
                  <TableHead className="w-[230px]">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.records.map((item) => (
                  <TableRow key={item.id}>
                    <TableCell className="max-w-[190px] truncate font-medium" title={item.name}>
                      {item.name}
                    </TableCell>
                    <TableCell className="font-mono text-xs text-slate-500">{item.skillCode}</TableCell>
                    <TableCell className="max-w-[290px] truncate text-muted-foreground" title={item.description}>
                      {item.description}
                    </TableCell>
                    <TableCell>
                      {item.toolIds.length > 0 ? (
                        <Badge variant="secondary">{item.toolIds.length} 个</Badge>
                      ) : (
                        <span className="text-muted-foreground">纯说明</span>
                      )}
                    </TableCell>
                    <TableCell>
                      <Badge variant={item.enabled ? "default" : "outline"} className="whitespace-nowrap">
                        {item.enabled ? "启用" : "停用"}
                      </Badge>
                    </TableCell>
                    <TableCell><RelativeTime value={item.updateTime} /></TableCell>
                    <TableCell>
                      <div className="flex gap-2">
                        <EditButton onClick={() => navigate(`/admin/agent-skills/${item.id}`)} />
                        <Button variant="ghost" size="sm" onClick={() => handleToggle(item)}>
                          <Power className="mr-0.5 h-4 w-4" />
                          {item.enabled ? "停用" : "启用"}
                        </Button>
                        <DeleteButton onClick={() => setDeleting(item)} />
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
        description={(item) => `删除后「${item.name}」不再交给模型，它解锁的工具会恢复成直接暴露，是否继续？`}
        remove={(item) => deleteAgentSkill(item.id)}
        onDeleted={list.reloadFirst}
        onClose={() => setDeleting(null)}
      />

      <ConfirmDialog
        open={disabling !== null}
        title="确认停用"
        description={`停用后「${disabling?.name}」不再交给模型，它解锁的 ${disabling?.toolIds.length} 个工具会恢复成直接暴露、不再要求先看手册。要关掉这项办理能力本身，请到意图管理停用对应的 MCP 节点。是否继续？`}
        confirmText="停用"
        onConfirm={() => disabling && void toggleEnabled(disabling)}
        onClose={() => setDisabling(null)}
      />
    </div>
  );
}
