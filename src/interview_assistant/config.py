"""Validated configuration; each application owns its settings instance."""

import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, PositiveFloat, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="INTERVIEW_",
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    environment: Literal["local", "test", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    database_url: SecretStr | None = Field(default=None, repr=False)
    data_dir: Path = Path("data")
    database_probe_timeout_seconds: PositiveFloat = 3.0
    qwen_api_key: SecretStr | None = Field(default=None, repr=False)
    qwen_model: str | None = None
    qwen_asr_model: str | None = None
    voice_enabled: bool = False
    voice_asr_model: str = "qwen3-asr-flash-realtime"
    voice_asr_ws_url: str | None = None
    voice_allowed_origins: tuple[str, ...] = ()
    qwen_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    qwen_timeout_seconds: float = Field(default=120, ge=10, le=300)
    # 简历提取与实时面试分开预算，避免为批处理延长实时等待。
    qwen_resume_timeout_seconds: float = Field(default=240, ge=10, le=300)
    qwen_max_output_tokens: int = Field(default=8192, ge=1024, le=32768)
    qwen_enable_thinking: bool | None = False
    # DashScope 是国内直连服务：默认忽略系统/环境代理，避免本地代理把
    # 流式帧延迟放大数倍（首字从亚秒级拖到数秒）。确需走代理时再显式打开。
    qwen_trust_env: bool = False
    # 只用于面试的判定与提问；资料抽取单独使用 temperature=0。
    qwen_interview_temperature: float = Field(default=0.8, ge=0.0, le=1.5)
    ocr_model_dir: Path | None = None

    @field_validator("qwen_base_url")
    @classmethod
    def validate_model_url(cls, value: str) -> str:
        from urllib.parse import urlsplit

        parsed = urlsplit(value)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("qwen_base_url 必须是无凭据、查询参数和片段的 HTTP(S) 接口基础地址")
        return value.rstrip("/")

    @field_validator("qwen_model", "qwen_asr_model")
    @classmethod
    def validate_model_name(cls, value: str | None) -> str | None:
        if value is not None and (not value.strip() or len(value) > 150):
            raise ValueError("Qwen 模型标识不能为空，最多 150 字符")
        return value.strip() if value else None

    @field_validator("voice_asr_model")
    @classmethod
    def validate_voice_model(cls, value: str) -> str:
        if not value.strip() or len(value) > 150:
            raise ValueError("实时语音模型标识不能为空，最多 150 字符")
        return value.strip()

    @field_validator("voice_asr_ws_url")
    @classmethod
    def validate_voice_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        allowed = host in {"dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com"} or bool(
            re.fullmatch(r"[a-z0-9-]+\.(cn-beijing|ap-southeast-1)\.maas\.aliyuncs\.com", host)
        )
        if (parsed.scheme != "wss" or not allowed or parsed.port not in {None, 443}
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or parsed.path != "/api-ws/v1/realtime"):
            raise ValueError("voice_asr_ws_url 必须为百炼 realtime WSS 地址，不含凭据或查询参数")
        return value

    @field_validator("voice_allowed_origins")
    @classmethod
    def validate_voice_origins(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        for value in values:
            parsed = urlsplit(value)
            local_http = parsed.scheme == "http" and parsed.hostname in {
                "localhost", "127.0.0.1", "::1",
            }
            if (not parsed.hostname or not (parsed.scheme == "https" or local_http)
                    or parsed.username or parsed.password or parsed.path or parsed.query
                    or parsed.fragment or value.endswith("/") or "*" in value):
                raise ValueError("voice_allowed_origins 需填写精确来源，不含路径或通配符")
            _ = parsed.port
        return tuple(dict.fromkeys(values))

    @property
    def resolved_voice_origins(self) -> tuple[str, ...]:
        if self.voice_allowed_origins:
            return self.voice_allowed_origins
        if self.environment == "local":
            return (
                "http://127.0.0.1:5173", "http://localhost:5173",
                "http://127.0.0.1:8000", "http://localhost:8000",
            )
        return ()

    @property
    def voice_realtime_configured(self) -> bool:
        return bool(self.voice_enabled and self.qwen_api_key and self.voice_asr_ws_url
                    and self.resolved_voice_origins)

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        try:
            url = make_url(value.get_secret_value())
        except (ArgumentError, ValueError):
            raise ValueError("database_url must be a valid SQLAlchemy URL") from None
        if url.drivername not in {"mysql+aiomysql", "sqlite+aiosqlite"} or not url.database:
            raise ValueError(
                "database_url must use mysql+aiomysql or sqlite+aiosqlite and name a database"
            )
        if url.drivername == "sqlite+aiosqlite" and url.database == ":memory:":
            raise ValueError("SQLite development mode requires a persistent database file")
        return value

    @property
    def voice_transcription_configured(self) -> bool:
        return self.qwen_api_key is not None and self.qwen_asr_model is not None

    @property
    def resolved_database_url(self) -> str | None:
        if self.database_url is not None:
            return self.database_url.get_secret_value()
        if self.environment == "local":
            return URL.create(
                "sqlite+aiosqlite",
                database=(self.data_dir / "interview.sqlite3").resolve().as_posix(),
            ).render_as_string(hide_password=False)
        return None
