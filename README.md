# DeepSeek Harness 通用 Agent

用 Python 在云服务器上提供一个有工具和会话记忆的 HTTP Agent。FastAPI 接收消息，官方 `deepseek-harness-sdk` 启动 Harness，由它调用你配置的模型、执行 Python 工具，再把工具结果交给模型生成回复。SDK 自带运行时，服务器只需安装 Docker 和 Compose。

例如，发送“调用工具计算 17 × 23”，模型可以调用 `calculate` 得到 `391`。下一次请求带上返回的 `session_id`，就能接着问“把刚才的结果除以 17”。内置工具支持十进制四则运算和按时区查询当前时间。

## 在云服务器启动

将项目复制到 Linux 服务器，在项目目录创建配置文件并生成访问令牌。

```bash
cp .env.example .env
chmod 600 .env
openssl rand -hex 32
```

将生成的随机值填入 `.env` 的 `AGENT_API_TOKEN`，然后填写模型服务的三个参数。

| 配置项 | 填写内容 |
| --- | --- |
| `MODEL_BASE_URL` | 服务商给出的 API 根地址，例如 `https://gateway.example.com/v1`。运行时会追加 `/chat/completions` |
| `MODEL_NAME` | 网关接受的模型 ID，例如自建 vLLM 的 served model name |
| `MODEL_API_KEY` | 网关的 Bearer 密钥。对忽略鉴权的自建服务，可填非空值 `local` |
| `AGENT_API_TOKEN` | 客户端访问本 Agent 的独立令牌，至少 16 个字符 |

模型端点需支持 **OpenAI Chat Completions、SSE 流式响应和 function tools**。容器中的 `127.0.0.1` 指向 Agent 自身。模型在其他容器时，可将两个服务接到同一 Docker 网络，再填写模型服务名和端口。

```bash
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:8000/health
docker compose logs --tail=50 agent
```

健康接口返回 `{"status":"ok"}` 表示 API 已启动。下面的对话请求会检验模型路由、凭据和工具调用。修改 `.env` 后执行 `docker compose up -d` 使新配置生效。更换模型时可发起新会话验证。

默认端口只绑定服务器本机。个人使用可在自己的电脑执行 `ssh -L 18000:127.0.0.1:8000 用户名@云服务器`，打开 `http://127.0.0.1:18000/docs`，在 **Authorize** 中填写 Agent 令牌。面向其他客户端开放时，可由服务器上的 HTTPS 反向代理转发到 `127.0.0.1:8000`，代理读取超时应大于 `AGENT_TURN_TIMEOUT`。

## 调用与续聊

首次请求只需提交消息。下面的命令从运行中的容器读取 Agent 令牌。

```bash
TOKEN=$(docker compose exec -T agent printenv AGENT_API_TOKEN)
curl -sS http://127.0.0.1:8000/v1/chat \
  -H "Authorization: Bearer ${TOKEN}" -H 'Content-Type: application/json' \
  -d '{"message":"请调用工具计算 17 乘以 23"}'
```

接口会返回类似下面的 JSON，回复正文由所用模型生成。

```json
{"session_id":"6b7826ea-9921-40f5-aad1-e29136156b61","reply":"391","finish_reason":"completed"}
```

下一次请求使用上次返回的会话 ID。

```bash
curl -sS http://127.0.0.1:8000/v1/chat \
  -H "Authorization: Bearer ${TOKEN}" -H 'Content-Type: application/json' \
  -d '{"session_id":"6b7826ea-9921-40f5-aad1-e29136156b61","message":"把刚才的结果除以 17"}'
```

省略 ID 会开始独立会话。请求等待整个回合完成后返回，`finish_reason=max-tokens` 表示模型触及输出上限，正文可能截断。默认同时执行两个回合，同一会话同一时间执行一条消息。会话日志写入 Compose 的 `conversations` 命名卷，重建容器后仍可用原 ID 续聊。部署按一个受信任的调用方设计，访问令牌覆盖该服务的所有会话。

| HTTP 状态 | 含义 |
| --- | --- |
| 401 / 404 | Agent 令牌错误，或提交的会话 ID 不存在 |
| 409 / 429 | 该会话正在运行，或服务并发已满 |
| 502 | 模型或运行时失败，可用响应头 `X-Session-ID` 对照服务日志排查 |
| 504 | 整个回合超时，服务已终止该回合 |

`AGENT_CONCURRENCY` 和 `AGENT_TURN_TIMEOUT` 控制并发数和回合总时限（秒）。`MODEL_CONTEXT_WINDOW` 和 `MODEL_MAX_TOKENS` 应按实际模型设置。`AGENT_SYSTEM_PROMPT` 可用于修改助手的职责和答复风格。

## 扩展 Python 工具

在 `agent/tools.py` 中新增带类型标注和说明的函数，并使用现有的 `@server.tool()` 装饰器。执行 `docker compose up -d --build` 后，Harness 会通过 MCP 自动发现新工具，模型以 `mcp__general__函数名` 调用。工具进程通过标准输出传输 MCP 消息，业务日志应写入标准错误。

模型连接与工具注册配置在 `agent/harness.patch.yml`。默认模型请求使用 `system` 角色和 `max_tokens` 字段。需要 `max_completion_tokens` 的网关可修改 `compat.maxTokensField`。推理模型可按照网关协议配置 `reasoningEfforts` 和 `compat.thinkingFormat`。[官方模型网关配置](https://github.com/deepseek-ai/deepseek-harness/blob/HEAD/docs/user/guide/providers.md) · [官方 Python SDK](https://github.com/deepseek-ai/deepseek-harness/blob/HEAD/python/sdk/README.md)

## 本地运行与验证

在 Linux 上使用 Python 3.12 创建虚拟环境并运行集成测试。

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

集成测试使用真实 Harness 运行时和本地模拟模型网关，覆盖鉴权、自定义模型路由、工具执行、重启续聊、会话隔离和网关拒绝请求。配置好 `.env` 后，执行 `uvicorn agent.api:app --host 127.0.0.1 --port 8000` 可启动本地服务，默认会话目录为 `./data`。
