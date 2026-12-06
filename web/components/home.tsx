import { ArrowRight, ChevronRight, FileText, ListChecks } from "lucide-react";
import { Api, useResource, when } from "../lib/api";
import type { DocumentItem, Voucher, Run } from "../lib/types";
import { Empty, Status, Notice } from "./common";
import { Button } from "./ui/button";

export function Home({ api }: { api: Api }) {
  const docs = useResource<DocumentItem[]>(api, "/api/documents");
  const vouchers = useResource<Voucher[]>(api, "/api/vouchers");
  return (
    <>
      <section className="hero">
        <div>
          <h2>知识问答</h2>
          <p>从工作区文档中查找答案，核对每一处引用。</p>
          <Button asChild>
            <a href="#chat">
              开始提问 <ArrowRight size={18} />
            </a>
          </Button>
        </div>
        <img alt="" src="/layers.webp" width="212" height="212" />
      </section>
      <section className="block">
        <h2>工作区资源</h2>
        <Notice text={docs.error || vouchers.error} />
        <div className="resource-grid">
          {[
            {
              title: "文档库",
              icon: FileText,
              href: "#documents",
              desc: "上传文档，管理版本与可见范围。",
              count: docs.data?.length,
              unit: "文档",
            },
            {
              title: "单证复核",
              icon: ListChecks,
              href: "#vouchers",
              desc: "核对提取字段，确认并导出单证。",
              count: vouchers.data?.length,
              unit: "单证",
            },
          ].map(({ title, icon: Icon, href, desc, count, unit }) => (
            <a key={href} className="resource" href={href}>
              <i>
                <Icon />
              </i>
              <div className="grow">
                <h3>{title}</h3>
                <p>{desc}</p>
              </div>
              <div className="count">
                <b>{count ?? "—"}</b>
                <small>{unit}</small>
              </div>
              <ChevronRight size={16} />
            </a>
          ))}
        </div>
      </section>
      <section className="block">
        <h2>最近运行</h2>
        <Runs api={api} compact />
      </section>
    </>
  );
}
export function Runs({
  api,
  compact = false,
}: {
  api: Api;
  compact?: boolean;
}) {
  const { data, error } = useResource<Run[]>(api, "/api/runs", 10000);
  const rows = compact ? data?.slice(0, 5) : data;
  return (
    <>
      <Notice text={error} />
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>类型</th>
              <th>状态</th>
              {!compact && (
                <>
                  <th>模型 / 发布版本</th>
                  <th>输入 / 输出 Token</th>
                  <th>费用（元） / 价格版本</th>
                </>
              )}
              <th>创建时间</th>
            </tr>
          </thead>
          <tbody>
            {rows?.map((run) => (
              <tr key={run.id}>
                <td>
                  <b>
                    {(
                      {
                        knowledge: "知识问答",
                        question: "知识问答",
                        voucher: "单证处理",
                        "workflow.test": "工作流",
                        mcp: "MCP 检索",
                        "notebook.draft": "笔记本写作",
                      } as Record<string, string>
                    )[run.kind] || run.kind}
                  </b>
                  {!compact && <small className="id">{run.id}</small>}
                </td>
                <td>
                  <Status value={run.status} />
                </td>
                {!compact && (
                  <>
                    <td>
                      {run.model_alias}
                      <small className="id">{run.release_id}</small>
                    </td>
                    <td>
                      {run.input_tokens} / {run.output_tokens}
                    </td>
                    <td>
                      {run.cost_cny == null ? "未定价" : Number(run.cost_cny).toLocaleString("zh-CN", { maximumFractionDigits: 12 })}
                      <small>{run.price_version}</small>
                    </td>
                  </>
                )}
                <td>{when(run.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!rows?.length && (
          <Empty>
            {data ? "暂无运行记录" : error ? "无法读取运行记录" : "正在读取…"}
          </Empty>
        )}
      </div>
    </>
  );
}
