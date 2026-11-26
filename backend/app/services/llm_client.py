"""OpenAI 兼容模型客户端：统一对接阿里百炼（DashScope）与本地 Ollama。"""
import base64
import json
import re
from typing import Literal, TypeVar

from pydantic import BaseModel, Field, ValidationError

from ..config import Settings, get_settings

T = TypeVar("T", bound=BaseModel)

_ID_CARD_RE = re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)")
_MOBILE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def scrub_pii(text: str) -> str:
    """在发往云端前屏蔽明显个人敏感标识（身份证号/手机号/邮箱），不破坏医学数值和合成标记。"""
    cleaned = _ID_CARD_RE.sub("[ID_REDACTED]", text)
    cleaned = _MOBILE_RE.sub("[PHONE_REDACTED]", cleaned)
    cleaned = _EMAIL_RE.sub("[EMAIL_REDACTED]", cleaned)
    return cleaned


def _extract_json_block(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


class VisionTriageResult(BaseModel):
    image_kind: Literal["written_report", "lab_table", "raw_medical_image", "unclear_photo", "other"]
    modality_hint: str = Field(default="未知", max_length=60)
    patient_notice: str = Field(min_length=4, max_length=400)
    diagnostic_claim: Literal[False] = False


class LLMClientError(RuntimeError):
    """外部或本地模型调用失败时抛出，由上层安全降级处理。"""


class LLMClient:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()

    @property
    def is_enabled(self) -> bool:
        return self.settings.model_api_enabled

    @property
    def vlm_enabled(self) -> bool:
        return self.settings.vlm_enabled

    def _build_openai_client(self, base_url: str, api_key: str):
        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover
            raise LLMClientError("未安装 openai SDK，请先安装 backend/requirements.txt") from exc
        return OpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=self.settings.llm_timeout_seconds,
        )

    def _maybe_scrub(self, text: str) -> str:
        if self.settings.llm_provider == "cloud_api" and self.settings.enable_pii_scrub:
            return scrub_pii(text)
        return text

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema_model: type[T],
        temperature: float = 0.0,
    ) -> T:
        if not self.is_enabled:
            raise LLMClientError("模型服务未启用（YXH_LLM_PROVIDER=disabled 或缺少 API 配置）")

        client = self._build_openai_client(self.settings.llm_base_url, self.settings.llm_api_key)
        schema_hint = json.dumps(schema_model.model_json_schema(), ensure_ascii=False)
        messages = [
            {
                "role": "system",
                "content": f"{system_prompt}\n\n请严格仅输出符合以下 JSON Schema 的合法 JSON 对象，不要包含额外解释：\n{schema_hint}",
            },
            {"role": "user", "content": self._maybe_scrub(user_prompt)},
        ]

        last_error: Exception | None = None
        for attempt in range(2):
            try:
                response = client.chat.completions.create(
                    model=self.settings.llm_model,
                    messages=messages,
                    temperature=temperature,
                    response_format={"type": "json_object"},
                )
                content = response.choices[0].message.content or ""
                return schema_model.model_validate_json(_extract_json_block(content))
            except (ValidationError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt == 0:
                    messages.append(
                        {
                            "role": "user",
                            "content": f"上一次输出的 JSON 校验失败：{exc}。请修正字段类型与格式，仅输出合法 JSON。",
                        }
                    )
                    continue
            except Exception as exc:
                raise LLMClientError(f"模型调用失败：{exc}") from exc

        raise LLMClientError(f"模型 JSON 输出未能通过结构校验：{last_error}")

    def chat_text(self, messages: list[dict[str, str]], temperature: float = 0.2) -> str:
        if not self.is_enabled:
            raise LLMClientError("模型服务未启用（YXH_LLM_PROVIDER=disabled 或缺少 API 配置）")
        client = self._build_openai_client(self.settings.llm_base_url, self.settings.llm_api_key)
        safe_messages = [
            {"role": item["role"], "content": self._maybe_scrub(item["content"])}
            for item in messages
        ]
        try:
            response = client.chat.completions.create(
                model=self.settings.llm_model,
                messages=safe_messages,
                temperature=temperature,
            )
            return (response.choices[0].message.content or "").strip()
        except Exception as exc:
            raise LLMClientError(f"模型对话调用失败：{exc}") from exc

    def vision_triage(self, image_bytes: bytes, mime_type: str = "image/png") -> VisionTriageResult:
        """可选视觉分诊：仅识别图像属于哪类图片/检查，严禁输出任何临床读片或诊断结论。"""
        if not self.vlm_enabled:
            raise LLMClientError("视觉分诊模型未配置（YXH_VLM_MODEL 为空）")
        client = self._build_openai_client(self.settings.llm_base_url, self.settings.llm_api_key)
        encoded = base64.b64encode(image_bytes).decode("ascii")
        data_url = f"data:{mime_type};base64,{encoded}"
        schema_hint = json.dumps(VisionTriageResult.model_json_schema(), ensure_ascii=False)
        prompt = (
            "你是医疗文档分诊助手。请仅判断这张图片的类别，严禁对影像内容做出任何病灶判断、诊断或复查建议。\n"
            "类别定义：\n"
            "- written_report: 医院书面文字检查报告单\n"
            "- lab_table: 检验化验单表格\n"
            "- raw_medical_image: 纯医学影像图片（如 X 光片、CT 胶片、MRI 或超声原图）\n"
            "- unclear_photo: 模糊/反光/倒置无法清晰辨认文字的照片\n"
            "- other: 与医疗检查无关的图片\n"
            "若是 raw_medical_image，请在 modality_hint 写明检查类型（如胸部X线片/超声截图），"
            "并在 patient_notice 温和提示用户补充医院出具的书面文字报告单，且 diagnostic_claim 必须为 false。\n"
            f"请严格仅输出符合以下 JSON Schema 的合法 JSON：\n{schema_hint}"
        )
        try:
            response = client.chat.completions.create(
                model=self.settings.vlm_model,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    }
                ],
                temperature=0.0,
            )
            content = response.choices[0].message.content or ""
            return VisionTriageResult.model_validate_json(_extract_json_block(content))
        except Exception as exc:
            raise LLMClientError(f"视觉分诊调用失败：{exc}") from exc

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not self.settings.embedding_enabled:
            raise LLMClientError("Embedding 服务未启用")
        client = self._build_openai_client(
            self.settings.embedding_base_url, self.settings.embedding_api_key
        )
        safe_texts = [self._maybe_scrub(t) for t in texts]
        try:
            response = client.embeddings.create(
                model=self.settings.embedding_model,
                input=safe_texts,
            )
            return [item.embedding for item in response.data]
        except Exception as exc:
            raise LLMClientError(f"Embedding 调用失败：{exc}") from exc
