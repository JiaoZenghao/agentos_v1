import { useState, useRef } from "react";
import { Upload, Paperclip, Download, Check, ArrowLeft } from "lucide-react";
import { Api, message, useResource, when } from "../lib/api";
import type { Fields, Me, Voucher } from "../lib/types";
import { Button } from "./ui/button";
import { Empty, Notice, Status } from "./common";

const labels: Record<keyof Fields, string> = {
  number: "单据编号",
  supplier: "供应商",
  date: "单据日期",
  amount: "金额",
  currency: "币种",
};
export function Vouchers({ api, me }: { api: Api; me: Me }) {
  const rows = useResource<Voucher[]>(api, "/api/vouchers", 4000);
  const [id, select] = useState("");
  const [file, pick] = useState<File | null>(null);
  const [feedback, report] = useState("");
  const [busy, wait] = useState(false);
  const requestKey = useRef("");
  const input = useRef<HTMLInputElement>(null);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!file || busy) return;
    wait(true);
    report("");
    try {
      const form = new FormData();
      form.append("file", file);
      const r: Voucher = await (
        await api.request("/api/vouchers", {
          method: "POST",
          body: form,
          headers: { "Idempotency-Key": requestKey.current },
        })
      ).json();
      rows.refresh();
      pick(null);
      if (input.current) input.current.value = "";
      select(r.id);
    } catch (e) {
      report(message(e));
    } finally {
      wait(false);
    }
  }
  if (id)
    return (
      <>
        <Button
          variant="ghost"
          onClick={() => {
            select("");
            rows.refresh();
          }}
        >
          <ArrowLeft size={16} />
          返回单证列表
        </Button>
        <VoucherReview api={api} me={me} id={id} />
      </>
    );
  return (
    <>
      <form className="panel upload-form" onSubmit={submit}>
        <h2>上传单证</h2>
        <div className="inline">
          <label className="file-field grow">
            <Paperclip size={18} />
            <span>{file?.name || "选择待识别单证"}</span>
            <input
              type="file"
              required
              ref={input}
              onChange={(e) => {
                pick(e.target.files?.[0] || null);
                requestKey.current = crypto.randomUUID();
              }}
            />
          </label>
          <Button disabled={!file || busy}>
            <Upload size={16} />
            {busy ? "提交中…" : "提交识别"}
          </Button>
        </div>
      </form>
      <Notice text={feedback || rows.error} />
      <section className="block">
        <h2>单证列表</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>文件名</th>
                <th>状态</th>
                <th>上传时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {rows.data?.map((item) => (
                <tr key={item.id}>
                  <td>{item.filename}</td>
                  <td>
                    <Status value={item.status} />
                  </td>
                  <td>{when(item.created_at)}</td>
                  <td>
                    <Button variant="ghost" onClick={() => select(item.id)}>
                      打开
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!rows.data?.length && (
            <Empty>{rows.data ? "暂无单证" : "正在读取单证…"}</Empty>
          )}
        </div>
      </section>
    </>
  );
}
function VoucherReview({ api, me, id }: { api: Api; me: Me; id: string }) {
  const path = "/api/vouchers/" + id;
  const item = useResource<Voucher>(api, path, 2500);
  const [edit, change] = useState<Partial<Fields>>({});
  const [error, report] = useState("");
  const [busy, wait] = useState(false);
  if (!item.data)
    return item.error ? <Notice text={item.error} /> : <p>正在读取单证…</p>;
  const r = item.data;
  const values: Fields = {
    number: "",
    supplier: "",
    date: "",
    amount: "",
    currency: "",
    ...Object.fromEntries(
      Object.entries(r.fields ?? {}).filter(([, v]) => v != null),
    ),
    ...edit,
  };
  const canReview =
    r.status === "review" && ["reviewer", "admin"].includes(me.role);
  const approve = async (e: React.FormEvent) => {
    e.preventDefault();
    wait(true);
    report("");
    try {
      await api.send(path + "/approve", { fields: values });
      change({});
      item.refresh();
    } catch (e) {
      report(message(e));
    } finally {
      wait(false);
    }
  };
  return (
    <section className="panel review">
      <div className="toolbar">
        <h2>{r.filename}</h2>
        <Status value={r.status} />
      </div>
      <Button
        variant="secondary"
        onClick={() =>
          api
            .download(path + "/file", r.filename)
            .catch((e) => report(message(e)))
        }
      >
        <Download size={16} />
        下载原件
      </Button>
      <Notice text={error || item.error || r.error || r.issues?.join(" · ")} />
      {["queued", "processing"].includes(r.status) && (
        <p role="status">等待后台完成识别，本页将自动更新。</p>
      )}
      {["review", "approved"].includes(r.status) && (
        <form className="field-form" onSubmit={approve}>
          <h3>复核字段</h3>
          {(Object.entries(labels) as [keyof Fields, string][]).map(
            ([key, title]) => (
              <label key={key}>
                {title}
                <input
                  value={values[key]}
                  required
                  readOnly={!canReview}
                  type={key === "date" ? "date" : "text"}
                  onChange={(e) => change({ ...edit, [key]: e.target.value })}
                />
                {r.extracted_fields?.[key] !== undefined &&
                  r.extracted_fields[key] !== values[key] && (
                    <small>识别原值　{r.extracted_fields[key] || "空"}</small>
                  )}
              </label>
            ),
          )}
          {canReview && (
            <Button disabled={busy}>
              <Check size={16} />
              {busy ? "保存中…" : "确认复核"}
            </Button>
          )}
          {r.status === "review" && !canReview && (
            <p>等待复核员或管理员确认。</p>
          )}
          {r.status === "approved" && (
            <>
              <p>复核人　{r.reviewed_by}</p>
              <Button
                type="button"
                onClick={() =>
                  api
                    .download(path + "/export", r.filename + ".json")
                    .catch((e) => report(message(e)))
                }
              >
                <Download size={16} />
                导出 JSON
              </Button>
            </>
          )}
        </form>
      )}
      {r.status === "approved" && <ErpReceipt api={api} path={path} me={me} />}
    </section>
  );
}

const erpLabels = {
  idle: "尚未回写",
  queued: "等待回写",
  checking: "等待对账",
  processing: "正在连接 ERP",
  unknown: "等待确认 ERP 处理结果",
  mismatch: "ERP 记录与审批字段不一致",
  absent: "对账未找到此单据，可重新回写",
  delivered: "回写成功",
};
type ErpState = { status: keyof typeof erpLabels; reference: string | null; configured: boolean };

function ErpReceipt({ api, path, me }: { api: Api; path: string; me: Me }) {
  const receipt = useResource<ErpState>(api, path + "/erp", 3500);
  const [busy, wait] = useState(false);
  const [error, report] = useState("");
  const data = receipt.data;
  const action = data && ["idle", "absent"].includes(data.status) ? "send" : "reconcile";
  async function submit() {
    wait(true);
    report("");
    try {
      await api.send(path + "/erp/" + action, {});
      receipt.refresh();
    } catch (err) {
      report(message(err));
    } finally {
      wait(false);
    }
  }
  return (
    <section>
      <h3>ERP 回写</h3>
      <Notice text={error || receipt.error} />
      {data && (
        <>
          <p>{erpLabels[data.status]}　{data.reference}</p>
          {!data.configured && <p>此工作区尚未连接对应的 ERP。</p>}
          {data.configured && ["reviewer", "admin"].includes(me.role)
            && ["idle", "absent", "unknown", "mismatch"].includes(data.status) && (
            <Button variant="secondary" disabled={busy} onClick={submit}>
              {action === "send" ? "回写已审批单据" : "查询 ERP 并对账"}
            </Button>
          )}
        </>
      )}
    </section>
  );
}
