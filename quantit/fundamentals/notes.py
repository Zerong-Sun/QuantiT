"""User-facing notes for the read-only fundamentals sidecar."""

READ_ONLY_NOTE = (
    "仅供基本面与估值研究，不触发模拟或实盘交易，不改晋级参数，不写入模拟账户。"
)
EMPTY_NOTE = "尚未载入官方财报。空库不会补造报表或一致预期。"
CONSENSUS_MISSING = "未取得免费一致预期，共识栏留空。未调用 FactSet、LSEG、S&P 或 Daloopa。"
SEC_UA_MISSING = "缺少 SEC_EDGAR_USER_AGENT，未请求 EDGAR，未补造财报。"
ATTRIBUTION = (
    "建模步骤改编自 Anthropic financial-services 的 earnings-analysis、dcf-model、"
    "3-statement-model 与 audit-xls（Apache-2.0）。未接入付费终端插件。"
    "SEC 原文经可选 EdgarTools 或 data.sec.gov 只读获取。"
    "A 股/港股观察仅在已安装 AKShare 时提供。"
    "衍生品希腊值继续使用本机 quantit.research.derivatives，不引入 gs-quant。"
)
