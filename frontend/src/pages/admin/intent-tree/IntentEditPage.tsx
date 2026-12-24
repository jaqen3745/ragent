import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";

import { ListState, PageHeader } from "@/components/admin/ListPage";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { getIntentTree, type IntentNodeTree } from "@/services/intentTreeService";
import { getKnowledgeBases, type KnowledgeBase } from "@/services/knowledgeService";
import { showError } from "@/utils/error";
import { flattenIntentTree } from "./intentNode";
import { IntentNodeForm } from "./IntentNodeForm";

export function IntentEditPage() {
  const navigate = useNavigate();
  const { id } = useParams();
  const [data, setData] = useState<{ tree: IntentNodeTree[]; knowledgeBases: KnowledgeBase[] }>();
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    Promise.all([getIntentTree(), getKnowledgeBases()])
      .then(([tree, knowledgeBases]) => setData({ tree, knowledgeBases }))
      .catch((error) => showError(error, "加载意图节点失败"))
      .finally(() => setLoading(false));
  }, []);

  const goBack = () => navigate("/admin/intent-list");
  const node = flattenIntentTree(data?.tree ?? []).find((item) => item.id === id);

  return (
    <div className="admin-page">
      <PageHeader title="编辑意图节点" subtitle={node ? `${node.name}（${node.intentCode}）` : ""}>
        <Button variant="outline" onClick={goBack}>返回意图列表</Button>
      </PageHeader>
      <Card>
        <CardHeader>
          <CardTitle>节点配置</CardTitle>
          <CardDescription>修改节点基础信息、Prompt与高级参数</CardDescription>
        </CardHeader>
        <CardContent>
          <ListState loading={loading} empty={!node && "未找到对应意图节点"}>
            {data && node ? (
              <IntentNodeForm node={node} {...data} onCancel={goBack} onSaved={goBack} />
            ) : null}
          </ListState>
        </CardContent>
      </Card>
    </div>
  );
}
