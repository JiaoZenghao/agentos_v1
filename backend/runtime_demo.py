"""Deterministic evidence excerpts and label extraction for the explicit cloud demo."""

import json
import re
from dataclasses import dataclass

from agno.models.base import Model
from agno.models.response import ModelResponse


def extract_labels(text: str) -> dict[str, str]:
    labels = {
        "number": "单据编号|单证编号|发票号码|发票编号|发票号|订单号|单号|编号|invoice(?: number| no\\.?)?|number",
        "supplier": "供应商(?:名称)?|销售方(?:名称)?|销方(?:名称)?|收款方|商户|supplier|vendor",
        "date": "开票日期|发票日期|日期|date",
        "amount": "价税合计(?:（小写）)?|总金额|合计金额|总额|金额|total|amount",
        "currency": "币种|货币|currency",
    }
    fields = {}
    for key, label in labels.items():
        match = re.search(rf"(?im)^[ \t]*(?:{label})[ \t]*[:：][ \t]*([^\r\n]*)", text)
        fields[key] = match[1].strip() if match else ""
    if fields["amount"]:
        amount = re.search(r"-?\d[\d,]*(?:\.\d+)?", fields["amount"])
        fields["amount"] = amount[0].replace(",", "") if amount else ""
    if not fields["currency"]:
        for pattern, code in [
            (r"¥|￥|人民币|\bCNY\b", "CNY"),
            (r"\$|\bUSD\b", "USD"),
            (r"€|\bEUR\b", "EUR"),
        ]:
            if re.search(pattern, text, re.I):
                fields["currency"] = code
                break
    return fields


@dataclass
class EvidenceDemoModel(Model):
    id: str = "offline-demo"
    name: str = "Offline evidence demo"
    provider: str = "Local"

    def invoke(self, *, messages, **kwargs):
        message = next(m for m in reversed(messages) if m.role == "user")
        payload = json.loads(message.content)
        if "text" in payload:
            content = json.dumps(extract_labels(payload["text"]), ensure_ascii=False)
        else:
            excerpts = [
                f"「{item['text'][:360]}」[{i}]" for i, item in enumerate(payload["evidence"][:3], 1)
            ]
            content = (
                "离线演示 · 资料摘录\n" + "\n".join(excerpts)
                if excerpts
                else "可见资料中没有足够证据回答这个问题。"
            )
        return ModelResponse(role="assistant", content=content)

    async def ainvoke(self, **kwargs):
        return self.invoke(**kwargs)

    def invoke_stream(self, **kwargs):
        content = self.invoke(**kwargs).content
        for offset in range(0, len(content), 32):
            yield ModelResponse(role="assistant", content=content[offset : offset + 32])

    async def ainvoke_stream(self, **kwargs):
        for response in self.invoke_stream(**kwargs):
            yield response

    def _parse_provider_response(self, response, **kwargs):
        return response

    def _parse_provider_response_delta(self, response):
        return response
