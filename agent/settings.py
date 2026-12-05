from pathlib import Path

from pydantic import Field, HttpUrl, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
        protected_namespaces=(),
    )

    agent_api_token: SecretStr = Field(min_length=16)
    model_base_url: HttpUrl
    model_api_key: SecretStr = Field(min_length=1)
    model_name: str = Field(min_length=1)
    model_context_window: int = Field(default=32768, gt=0)
    model_max_tokens: int = Field(default=4096, gt=0)
    agent_data_dir: Path = Path("./data")
    agent_turn_timeout: int = Field(default=120, gt=0)
    agent_concurrency: int = Field(default=2, gt=0)
    agent_system_prompt: str = (
        "你是通用任务助手。根据需要调用工具，使用用户的语言回答。"
    )

    @field_validator("model_base_url")
    @classmethod
    def check_base_url(cls, value: HttpUrl) -> HttpUrl:
        if value.username or value.password or value.query or value.fragment:
            raise ValueError("模型服务地址应只包含协议、主机和 API 路径")
        return value

    @model_validator(mode="after")
    def check_limits(self):
        if self.model_max_tokens >= self.model_context_window:
            raise ValueError("MODEL_MAX_TOKENS 必须小于 MODEL_CONTEXT_WINDOW")
        return self
