import "./globals.css";
export const metadata = {
  title: "AgentOS · 企业工作台",
  description: "知识问答、文档和单证复核工作空间",
};
export default function Root({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}
