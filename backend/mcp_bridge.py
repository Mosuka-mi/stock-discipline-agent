"""MCP 客户端桥：把外部 MCP 服务器上的工具，接进本项目自己的工具注册表。

接入之后，模型看到的工具来源有两个，但对它是透明的：

    tools.SCHEMAS   ← 本地 @register_tool 的工具 + 从 MCP 服务器发现的工具
    tools.FUNCTIONS ← 本地函数            + MCP 工具调用的 async 适配器

之所以能这样挂，是因为 routes/chat.py 执行工具时会判断
`inspect.iscoroutinefunction(func)`——异步函数直接 await，同步函数丢线程池。
所以 MCP 的异步调用不需要改对话主循环一行代码。

配置 backend/mcp_servers.json（不存在则跳过，不影响启动）：

    {
      "servers": {
        "trade-discipline": {
          "command": "trade-discipline-mcp",
          "args": [],
          "enabled": true
        }
      }
    }

三条设计约束：

1. **启动失败不能拖垮服务**。任何一个 MCP 服务器连不上，只记日志并跳过，
   agent 仍用本地工具正常工作。
2. **连接必须活到进程结束**。stdio 的 session 是长连接，用 AsyncExitStack
   持有，shutdown 时统一关闭；不能每次调用都重连。
3. **工具名冲突时拒绝注册**。两个同名工具会静默覆盖，模型只会看到后一个。

注意：`start()` 和 `stop()` 必须在**同一个事件循环**里调用。AsyncExitStack 里的
anyio 任务组绑定创建它的循环，跨循环关闭会永久阻塞。FastAPI 的 lifespan 天然满足，
但在脚本或测试里很容易踩到。
"""

import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack
from pathlib import Path

import tools

CONFIG_PATH = Path(__file__).parent / "mcp_servers.json"

_stacks: list[AsyncExitStack] = []
_sessions: dict[str, object] = {}
_registered: dict[str, str] = {}     # 工具名 -> 来源服务器名


def _load_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        print(f"[mcp] 配置解析失败，跳过：{exc}")
        return {}
    return data.get("servers", {})


def _resolve_command(conf: dict) -> str:
    """`python` / `python3` 占位符解析成当前解释器。

    本地与 serverless 的 PATH 不一样：Vercel 上不一定有 `python`，
    但 `sys.executable` 一定指向装了评分库的那个解释器。
    """
    command = conf["command"]
    return sys.executable if command in ("python", "python3") else command


def _to_openai_schema(mcp_tool) -> dict:
    """MCP 的 Tool 转成本项目 register_tool 用的那种 schema。"""
    return {
        "type": "function",
        "function": {
            "name": mcp_tool.name,
            "description": (mcp_tool.description or "").strip(),
            "parameters": mcp_tool.input_schema or {"type": "object", "properties": {}},
        },
    }


def _parse_content(result, tool_name: str) -> dict:
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if text:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return {"content": text}
    return {"error": f"{tool_name} 没有返回内容"}


def _make_adapter(session, tool_name: str):
    """MCP 返回的是 content 块列表，这里转回 dict——和本地工具保持同一种返回形态。"""

    async def call(**kwargs):
        result = await session.call_tool(tool_name, kwargs)
        return _parse_content(result, tool_name)

    call.__name__ = f"mcp_{tool_name}"
    return call


def _make_stateless_adapter(params, tool_name: str):
    """serverless 模式：每次调用短开一个 stdio 会话，调完即关。

    serverless 没有跨请求的常驻进程，长连接会在实例冻结/回收后失效；
    每次重连约 0.9s（含 Python 启动与握手），相对 LLM 延迟可以接受。
    """

    async def call(**kwargs):
        from mcp import ClientSession
        from mcp.client.stdio import stdio_client

        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool_name, kwargs)
        return _parse_content(result, tool_name)

    call.__name__ = f"mcp_{tool_name}"
    return call


def _register(server_name: str, adapter_factory, mcp_tools) -> int:
    count = 0
    for item in mcp_tools:
        if item.name in tools.FUNCTIONS:
            print(f"[mcp] 工具名冲突，跳过 {item.name}（来自 {server_name}）")
            continue
        schema = _to_openai_schema(item)
        tools.SCHEMAS.append(schema)
        tools.FUNCTIONS[item.name] = adapter_factory(item.name)
        _registered[item.name] = server_name
        count += 1
    return count


async def start() -> int:
    """连接所有启用的 MCP 服务器并注册它们的工具。返回注册成功的工具数。"""
    if os.environ.get("MCP_DISABLED", "").lower() in ("1", "true"):
        print("[mcp] 已通过 MCP_DISABLED 禁用")
        return 0

    servers = _load_config()
    if not servers:
        return 0

    try:
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client
    except ImportError:
        print("[mcp] 未安装 mcp，跳过外部工具（pip install mcp）")
        return 0

    stateless = os.environ.get("MCP_STATELESS", "").lower() in ("1", "true")
    total = 0
    for name, conf in servers.items():
        if not conf.get("enabled", True):
            continue
        stack = AsyncExitStack()
        try:
            # 子进程必须能 import 到评分库：serverless 的 sys.executable 是系统
            # Python，依赖却在 venv 的 site-packages 里，所以把父进程的
            # sys.path 原样通过 PYTHONPATH 传给子进程。
            child_env = dict(os.environ)
            child_env["PYTHONPATH"] = os.pathsep.join(
                [p for p in sys.path if p]
                + ([child_env["PYTHONPATH"]] if child_env.get("PYTHONPATH") else [])
            )
            child_env.update(conf.get("env") or {})
            params = StdioServerParameters(
                command=_resolve_command(conf),
                args=conf.get("args", []),
                env=child_env,
            )
            read, write = await stack.enter_async_context(stdio_client(params))
            session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            listed = await session.list_tools()
            if stateless:
                # 只借这次连接发现 schema；调用时再短连，不持有会话
                n = _register(
                    name,
                    lambda tool_name, p=params: _make_stateless_adapter(p, tool_name),
                    listed.tools,
                )
            else:
                n = _register(
                    name,
                    lambda tool_name, s=session: _make_adapter(s, tool_name),
                    listed.tools,
                )
        except Exception as exc:
            await stack.aclose()
            print(f"[mcp] {name} 启动失败，已跳过：{type(exc).__name__}: {exc}")
            continue

        if stateless:
            await stack.aclose()
        else:
            _stacks.append(stack)
            _sessions[name] = session
        total += n
        mode = "stateless" if stateless else "persistent"
        print(f"[mcp] {name} 已接入（{mode}），注册 {n} 个工具")

    return total


async def stop() -> None:
    """逆序关闭所有连接，并摘掉注入的工具。必须在 lifespan 里调用，否则子进程会残留。"""
    for tool_name in list(_registered):
        tools.FUNCTIONS.pop(tool_name, None)
        tools.SCHEMAS[:] = [
            s for s in tools.SCHEMAS if s["function"]["name"] != tool_name
        ]
    _registered.clear()

    while _stacks:
        stack = _stacks.pop()
        try:
            await stack.aclose()
        except (RuntimeError, asyncio.CancelledError):
            pass          # stdio 子进程在退出阶段被取消属正常
    _sessions.clear()


def registered_tools() -> dict[str, str]:
    """工具名 -> 来源服务器，供 /health 或调试使用。"""
    return dict(_registered)
