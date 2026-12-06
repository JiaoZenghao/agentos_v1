import { File, TriangleAlert } from "lucide-react";
const statuses: Record<string, string> = {
  cancelled: "已取消",
  waiting: "等待审批",
  rejected: "已驳回",
  queued: "已排队",
  processing: "处理中",
  pending: "等待处理",
  running: "运行中",
  ready: "已入库",
  completed: "已完成",
  succeeded: "已完成",
  success: "已完成",
  failed: "失败",
  review: "待复核",
  approved: "已确认",
  indexing: "索引中",
};
export function Status({ value }: { value: string }) {
  return (
    <span className={"status status-" + value}>{statuses[value] || value}</span>
  );
}
export function Empty({ children }: { children: React.ReactNode }) {
  return (
    <div className="empty">
      <File aria-hidden size={26} />
      <span>{children}</span>
    </div>
  );
}
export function Notice({ text }: { text?: string }) {
  return text ? (
    <p className="notice" role="alert">
      <TriangleAlert size={16} />
      {text}
    </p>
  ) : null;
}
