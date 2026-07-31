"""面向住客的对话 API。"""

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Path, Request
from fastapi.responses import StreamingResponse

from app.core.state_manager import ChatRequest, ChatResponse
from app.memory import MemoryManager
from app.workflow.flow_engine import FlowEngine

router = APIRouter(prefix="/api/v1", tags=["chat"])


@router.post("/chat", response_model=ChatResponse)
async def chat(payload: ChatRequest, request: Request) -> ChatResponse:
    """把已校验的对话请求交给统一流程引擎处理。"""

    engine: FlowEngine = request.app.state.engine
    return await engine.handle(payload)


@router.get("/chat/history/{session_id}")
async def chat_history(
    request: Request,
    session_id: str = Path(
        min_length=1,
        max_length=80,
        pattern=r"^[A-Za-z0-9_-]+$",
    ),
) -> list[dict[str, object]]:
    """返回当前浏览器会话最近的脱敏对话记录。"""

    memory: MemoryManager = request.app.state.memory
    return await memory.get_history(session_id)


def _stream_event(event: str, data: object) -> bytes:
    """编码单条 NDJSON 事件，确保中文保持可读。"""

    return (
        json.dumps({"event": event, "data": data}, ensure_ascii=False) + "\n"
    ).encode()


def _text_chunks(text: str, size: int = 4) -> list[str]:
    """按较小字符块拆分中文回复，兼顾可读动画和传输开销。"""

    return [text[index : index + size] for index in range(0, len(text), size)]


def _response_shell(response: ChatResponse) -> dict[str, object]:
    """保留结果元数据但清空正文，供前端提前创建稳定的消息结构。"""

    payload = response.model_dump(mode="json")
    for result in payload["results"]:
        result["message"] = ""
    return payload


@router.post("/chat/stream")
async def chat_stream(payload: ChatRequest, request: Request) -> StreamingResponse:
    """持续发送处理进度、文本增量和最终结构化响应。"""

    engine: FlowEngine = request.app.state.engine

    async def events() -> AsyncIterator[bytes]:
        task = asyncio.create_task(engine.handle(payload))
        progress_messages = (
            "正在读取会话记忆",
            "正在识别需求",
            "Agent 正在调用酒店服务",
            "正在等待外部服务返回",
        )
        progress_index = 0
        response: ChatResponse | None = None
        try:
            while response is None:
                message = progress_messages[min(progress_index, len(progress_messages) - 1)]
                yield _stream_event("status", {"message": message})
                try:
                    response = await asyncio.wait_for(
                        asyncio.shield(task),
                        timeout=1.5,
                    )
                except TimeoutError:
                    progress_index += 1
        finally:
            if response is None and not task.done():
                task.cancel()
        yield _stream_event("result_start", _response_shell(response))
        for index, result in enumerate(response.results):
            for chunk in _text_chunks(result.message):
                yield _stream_event("delta", {"index": index, "text": chunk})
                # 主动让出事件循环并形成可感知的小批次，避免代理层合并全部正文。
                await asyncio.sleep(0.03)
        yield _stream_event("result", response.model_dump(mode="json"))

    return StreamingResponse(
        events(),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
