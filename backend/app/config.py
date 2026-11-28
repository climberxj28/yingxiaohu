"""统一运行时配置：支持阿里百炼云端 API、本地 Ollama 与离线禁用模式平滑切换。"""
from dataclasses import dataclass
import os
from pathlib import Path
from typing import Literal

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - 未安装 python-dotenv 时回退仅读系统环境变量
    load_dotenv = None

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent

if load_dotenv is not None:
    # 仅加载未在进程环境变量中显式设置的项，确保测试与部署注入优先。
    load_dotenv(BACKEND_DIR / ".env", override=False)
    load_dotenv(REPO_ROOT / ".env", override=False)

LLMProvider = Literal["disabled", "cloud_api", "local_ollama"]


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_float(value: str | None, default: float) -> float:
    if value is None or not value.strip():
        return default
    try:
        return float(value)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    llm_provider: LLMProvider
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    vlm_model: str
    embedding_base_url: str
    embedding_api_key: str
    embedding_model: str
    ocr_confidence_threshold: float
    enable_pii_scrub: bool
    llm_force_stream: bool = False
    llm_timeout_seconds: float = 45.0
    max_upload_bytes: int = 10 * 1024 * 1024
    max_pdf_pages: int = 10

    @property
    def model_api_enabled(self) -> bool:
        if self.llm_provider == "cloud_api":
            return bool(self.llm_base_url and self.llm_api_key and self.llm_model)
        if self.llm_provider == "local_ollama":
            return bool(self.llm_base_url and self.llm_model)
        return False

    @property
    def vlm_enabled(self) -> bool:
        return self.model_api_enabled and bool(self.vlm_model)

    @property
    def embedding_enabled(self) -> bool:
        if self.llm_provider == "disabled":
            return False
        if self.llm_provider == "cloud_api":
            return bool(self.embedding_base_url and self.embedding_api_key and self.embedding_model)
        return bool(self.embedding_base_url and self.embedding_model)


def get_settings() -> Settings:
    raw_provider = os.getenv("YXH_LLM_PROVIDER", "disabled").strip().lower()
    if raw_provider not in {"disabled", "cloud_api", "local_ollama"}:
        raw_provider = "disabled"

    default_base = (
        "http://127.0.0.1:11434/v1"
        if raw_provider == "local_ollama"
        else "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    llm_base_url = os.getenv("YXH_LLM_BASE_URL", default_base).strip()
    llm_api_key = os.getenv("YXH_LLM_API_KEY", "").strip()
    if raw_provider == "local_ollama" and not llm_api_key:
        llm_api_key = "ollama"

    llm_model = os.getenv("YXH_LLM_MODEL", "qwen-plus").strip()
    vlm_model = os.getenv("YXH_VLM_MODEL", "").strip()

    embedding_base_url = os.getenv("YXH_EMBEDDING_BASE_URL", llm_base_url).strip()
    embedding_api_key = os.getenv("YXH_EMBEDDING_API_KEY", llm_api_key).strip()
    embedding_model = os.getenv(
        "YXH_EMBEDDING_MODEL",
        "bge-m3" if raw_provider == "local_ollama" else "text-embedding-v4",
    ).strip()

    threshold = min(max(_parse_float(os.getenv("YXH_OCR_CONFIDENCE_THRESHOLD"), 0.85), 0.1), 0.99)

    return Settings(
        llm_provider=raw_provider,  # type: ignore[arg-type]
        llm_base_url=llm_base_url,
        llm_api_key=llm_api_key,
        llm_model=llm_model,
        vlm_model=vlm_model,
        embedding_base_url=embedding_base_url,
        embedding_api_key=embedding_api_key,
        embedding_model=embedding_model,
        ocr_confidence_threshold=threshold,
        enable_pii_scrub=_parse_bool(os.getenv("YXH_ENABLE_PII_SCRUB"), True),
        llm_force_stream=_parse_bool(os.getenv("YXH_LLM_FORCE_STREAM"), False),
        llm_timeout_seconds=_parse_float(os.getenv("YXH_LLM_TIMEOUT_SECONDS"), 45.0),
    )
