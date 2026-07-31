"""部署、查看和回滚 Qdrant 知识索引的命令行工具。"""

from __future__ import annotations

import argparse
import asyncio

from langchain_openai import OpenAIEmbeddings
from pydantic import SecretStr

from app.core.config import BASE_DIR, settings
from app.rag.vector_store import HotelKnowledgeBase


def build_knowledge() -> HotelKnowledgeBase:
    """根据应用配置创建只用于索引运维的知识库对象。"""

    if not settings.dashscope_api_key:
        raise RuntimeError("索引部署需要 DASHSCOPE_API_KEY")
    embeddings = OpenAIEmbeddings(
        api_key=SecretStr(settings.dashscope_api_key),
        base_url=settings.dashscope_base_url,
        model=settings.embedding_model,
        check_embedding_ctx_length=False,
    )
    return HotelKnowledgeBase(
        docs_dir=BASE_DIR / "app" / "rag" / "docs",
        embeddings=embeddings,
        qdrant_url=settings.qdrant_url,
        collection=settings.qdrant_alias,
        collection_prefix=settings.qdrant_collection,
        vector_size=settings.embedding_dimensions,
        score_threshold=settings.retrieval_score_threshold,
        auto_index=False,
    )


async def run(command: str, version: str | None) -> None:
    """执行索引运维命令并打印结果。"""

    knowledge = build_knowledge()
    result: object
    if command == "deploy":
        result = await knowledge.deploy()
    elif command == "rollback":
        if not version:
            raise ValueError("rollback 命令必须提供 --version")
        result = await knowledge.rollback(version)
    else:
        result = await knowledge.status()
    print(result)


def main() -> None:
    """解析 deploy、status 和 rollback 子命令。"""

    parser = argparse.ArgumentParser(description="酒店知识索引运维")
    parser.add_argument("command", choices=("deploy", "status", "rollback"))
    parser.add_argument("--version")
    arguments = parser.parse_args()
    asyncio.run(run(arguments.command, arguments.version))


if __name__ == "__main__":
    main()
