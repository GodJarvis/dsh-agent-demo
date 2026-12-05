import asyncio
import fcntl
import json
import logging
import os
import secrets
import signal
import sys
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, StringConstraints

from .settings import Settings

logger = logging.getLogger("uvicorn.error")


class ChatInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32000)
    ]
    session_id: UUID | None = None


class ChatOutput(BaseModel):
    session_id: UUID
    reply: str
    finish_reason: Literal["completed", "max-tokens"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings()
    app.state.settings = settings
    app.state.root = settings.agent_data_dir.resolve()
    app.state.root.mkdir(parents=True, exist_ok=True)
    app.state.slots = asyncio.Semaphore(settings.agent_concurrency)
    yield


app = FastAPI(title="通用 Agent", lifespan=lifespan)
bearer = HTTPBearer(auto_error=False)


async def authorize(
    request: Request,
    auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
):
    token = request.app.state.settings.agent_api_token.get_secret_value()
    if auth is None or not secrets.compare_digest(
        auth.credentials.encode(), token.encode()
    ):
        raise HTTPException(401, "访问令牌无效", headers={"WWW-Authenticate": "Bearer"})


@app.get("/health")
async def health():
    return {"status": "ok"}


async def run_turn(settings: Settings, directory: Path, body: ChatInput) -> dict:
    # 子进程只接收模型凭据。服务端访问令牌留在 API 进程。
    inherited = (
        "PATH",
        "HOME",
        "LANG",
        "TZ",
        "SSL_CERT_FILE",
        "NODE_EXTRA_CA_CERTS",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
    )
    env = {name: os.environ[name] for name in inherited if name in os.environ}
    env.update(
        MODEL_BASE_URL=str(settings.model_base_url).rstrip("/"),
        MODEL_NAME=settings.model_name,
        MODEL_API_KEY=settings.model_api_key.get_secret_value(),
        MODEL_CONTEXT_WINDOW=str(settings.model_context_window),
        MODEL_MAX_TOKENS=str(settings.model_max_tokens),
        DSH_SYSTEM_PROMPT=settings.agent_system_prompt,
    )
    payload = json.dumps(
        {
            "directory": str(directory),
            "message": body.message,
            "resume": body.session_id is not None,
        }
    ).encode()
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "agent.worker",
        env=env,
        cwd=Path(__file__).resolve().parents[1],
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(payload), settings.agent_turn_timeout
        )
    except (TimeoutError, asyncio.CancelledError) as exc:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        await process.communicate()
        if isinstance(exc, TimeoutError):
            raise HTTPException(504, "Agent 回合超时") from exc
        raise
    if process.returncode:
        # 诊断只写服务日志，去除可能由模型网关回显的密钥。
        diagnostic = stderr.decode(errors="replace")[-3000:].replace(
            settings.model_api_key.get_secret_value(), "[redacted]"
        )
        logger.error(
            "Harness 启动或执行失败 session=%s\n%s", directory.name, diagnostic
        )
        raise HTTPException(502, "Harness 执行失败，请检查服务日志")
    result = json.loads(stdout)
    if result["finish_reason"] not in ("completed", "max-tokens"):
        logger.warning(
            "模型调用未完成 session=%s reason=%s upstream_status=%s",
            directory.name,
            result["finish_reason"],
            result.get("upstream_status"),
        )
        raise HTTPException(502, "模型调用未完成，请检查模型配置和网关日志")
    return result


@app.post("/v1/chat", response_model=ChatOutput, dependencies=[Depends(authorize)])
async def chat(body: ChatInput, request: Request):
    state = request.app.state
    if state.slots.locked():
        raise HTTPException(429, "Agent 正忙，请稍后重试", headers={"Retry-After": "2"})
    async with state.slots:
        session_id = body.session_id or uuid4()
        directory = state.root / str(session_id)
        if body.session_id is None:
            directory.mkdir(mode=0o700)
        elif not directory.is_dir():
            raise HTTPException(404, "会话不存在")
        with (directory / "turn.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise HTTPException(409, "该会话正在执行上一条消息") from exc
            try:
                result = await run_turn(state.settings, directory, body)
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), "X-Session-ID": str(session_id)}
                raise
        return ChatOutput(session_id=session_id, **result)
