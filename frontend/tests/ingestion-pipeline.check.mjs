/**
 * 数据通道表单和接口数据互转：node tests/ingestion-pipeline.check.mjs
 */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { rmSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const outDir = resolve(root, ".output/ingestion-pipeline");
rmSync(outDir, { recursive: true, force: true });
execFileSync("npx", ["tsc", "-p", "tests/tsconfig.pipeline.json"], { cwd: root, stdio: "inherit" });
const { describePipeline, toPipelineForm, toPipelineNodes } = await import(resolve(outDir, "lib/ingestionPipeline.js"));

const nodes = [
  { nodeType: "parser", settings: { allowedTypes: ["PDF", "WORD"], parseProfile: "fidelity" } },
  { nodeType: "enhancer", settings: { modelId: null, tasks: [{ type: "context_enhance", systemPrompt: "改一改", userPromptTemplate: null }] }, condition: null },
  { nodeType: "chunker", settings: { maxChars: 600, overlapChars: 0 } },
  {
    nodeType: "enricher",
    settings: { modelId: "qwen-flash", tasks: [{ type: "summary", systemPrompt: null, userPromptTemplate: "{{text}}" }] },
    condition: { all: [{ field: "fileSize", operator: "gt", value: 2048 }, { field: "fileName", operator: "contains", value: "规则" }] }
  }
];
const pipeline = { id: "1", name: "售后", description: null, nodes };

// 打开再保存，什么都不能变
const form = toPipelineForm(pipeline);
assert.deepEqual(toPipelineNodes(form), nodes);
// 文件大小在表单里按 KB 填
assert.equal(form.enricher.rules[0].value, "2");
assert.deepEqual(describePipeline(pipeline), ["解析：只收 PDF、Word", "全文加工：整理全文", "分块", "分块加工：摘要（有条件）"]);

// 整篇不分块在接口里是 -1，不能出现在输入框里
const whole = toPipelineForm({ ...pipeline, nodes: [{ nodeType: "chunker", settings: { maxChars: -1 } }] });
assert.equal(whole.wholeDocument, true);
assert.equal(whole.budget.maxChars, undefined);
assert.equal(toPipelineNodes(whole).find((node) => node.nodeType === "chunker").settings.maxChars, -1);

// 新建时什么都不选：没有加工步骤，分块参数用默认值
const empty = toPipelineForm(null);
assert.deepEqual(toPipelineNodes(empty), [
  { nodeType: "parser", settings: { allowedTypes: [], parseProfile: "fast" } },
  { nodeType: "chunker", settings: {} }
]);

// 旧版留下的配置不认识的部分丢掉，页面照样能打开
const legacy = toPipelineForm({
  ...pipeline,
  nodes: [{ nodeType: "enhancer", settings: { tasks: [{ type: "questions" }] }, condition: "#ctx.size > 1" }]
});
assert.deepEqual(toPipelineNodes(legacy).map((node) => node.nodeType), ["parser", "chunker"]);
console.log("ok 数据通道表单转换");
