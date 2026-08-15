"""验证知识文档覆盖、Qdrant 检索和增量索引。"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from pathlib import Path
from zipfile import ZipFile

import pytest
from langchain_core.embeddings import Embeddings

from app.core.state_manager import StateManager
from app.rag.synchronizer import KnowledgeIndexSynchronizer
from app.rag.vector_store import (
    HotelKnowledgeBase,
    knowledge_version,
    load_documents,
    validate_manual_content,
)


class KeywordEmbeddings(Embeddings):
    document_batches: int = 0
    batch_sizes: list[int] = []

    def _embed(self, text: str) -> list[float]:
        words = ("入住", "早餐", "停车", "泳池", "清洁", "报修", "投诉", "发票")
        values = [1.0 if word in text else 0.0 for word in words]
        return values if any(values) else [0.1] * len(words)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.document_batches += 1
        self.batch_sizes.append(len(texts))
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


def docs_dir() -> Path:
    return Path(__file__).parents[1] / "app" / "rag" / "docs"


def test_business_documents_have_meaningful_coverage() -> None:
    documents = load_documents(docs_dir())
    assert len(documents) >= 10
    assert {item.metadata["section"] for item in documents} >= {
        "入住与退房",
        "早餐",
        "故障报修",
        "投诉与补偿",
        "隐私与安全",
    }


def test_uploaded_text_and_docx_manuals_are_loaded(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "common_qna.csv").write_text(
        "id,question,answer\nq1,早餐几点,早餐 7 点开始\n",
        encoding="utf-8",
    )
    (docs / "security.txt").write_text(
        "安全手册\n发现火情时立即联系前台并疏散。",
        encoding="utf-8",
    )
    with ZipFile(docs / "front-desk.docx", "w") as archive:
        archive.writestr(
            "word/document.xml",
            (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                'wordprocessingml/2006/main"><w:body>'
                "<w:p><w:r><w:t>前厅手册</w:t></w:r></w:p>"
                "<w:p><w:r><w:t>入住时核验预订信息。</w:t></w:r></w:p>"
                "</w:body></w:document>"
            ),
        )

    documents = load_documents(docs)

    assert any(
        item.metadata["source"] == "security.txt" and "火情" in item.page_content
        for item in documents
    )
    assert any(
        item.metadata["source"] == "front-desk.docx" and "核验" in item.page_content
        for item in documents
    )


def test_manual_validation_rejects_control_characters_and_scripts() -> None:
    with pytest.raises(ValueError, match="控制字符"):
        validate_manual_content("unsafe.txt", b"hotel rules\x00hidden")
    with pytest.raises(ValueError, match="脚本"):
        validate_manual_content("unsafe.md", b"# Rules\n<script>alert(1)</script>")


def test_qdrant_retriever_returns_source() -> None:
    embeddings = KeywordEmbeddings()
    knowledge = HotelKnowledgeBase(
        docs_dir(),
        embeddings,
        qdrant_url="",
        collection="test_hotel_docs",
        vector_size=8,
        score_threshold=0.5,
    )
    documents = asyncio.run(knowledge.retrieve("早餐几点"))
    assert documents[0].metadata["id"] == "hotel_rule-3"
    first_business_embeddings = sum(
        size for size in embeddings.batch_sizes if size > 1
    )

    knowledge._retriever = None
    asyncio.run(knowledge.retrieve("早餐几点"))

    assert sum(size for size in embeddings.batch_sizes if size > 1) == (
        first_business_embeddings
    )
    assert knowledge.index_version is not None


def test_versioned_index_deploy_and_status() -> None:
    knowledge = HotelKnowledgeBase(
        docs_dir(),
        KeywordEmbeddings(),
        qdrant_url="",
        collection="hotel_docs_active",
        collection_prefix="hotel_docs",
        vector_size=8,
        score_threshold=0.5,
        auto_index=False,
    )

    deployed = asyncio.run(knowledge.deploy())
    status = asyncio.run(knowledge.status())
    documents = asyncio.run(knowledge.retrieve("早餐几点"))

    assert deployed["active_collection"] == status["active_collection"]
    assert deployed["active_collection"] in status["versions"]
    assert documents[0].metadata["id"] == "hotel_rule-3"


def test_metadata_title_change_creates_new_index_version(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    markdown = docs / "hotel_rule.md"
    markdown.write_text("# 原酒店\n\n## 早餐\n早餐 7 点开始。", encoding="utf-8")
    (docs / "common_qna.csv").write_text(
        "id,question,answer\nq1,早餐几点,早餐 7 点开始\n",
        encoding="utf-8",
    )
    knowledge = HotelKnowledgeBase(
        docs,
        KeywordEmbeddings(),
        qdrant_url="",
        collection="hotel_docs_active",
        collection_prefix="hotel_docs",
        vector_size=8,
        score_threshold=0.5,
        auto_index=False,
    )

    first = asyncio.run(knowledge.deploy())
    markdown.write_text("# 成功酒店\n\n## 早餐\n早餐 7 点开始。", encoding="utf-8")
    second = asyncio.run(knowledge.deploy())

    assert first["version"] != second["version"]


def test_file_change_automatically_switches_qdrant_index(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    manual = docs / "hotel_rule.md"
    manual.write_text("# 酒店手册\n\n## 早餐\n早餐 7 点开始。", encoding="utf-8")
    (docs / "common_qna.csv").write_text(
        "id,question,answer\nq1,早餐几点,早餐 7 点开始\n",
        encoding="utf-8",
    )
    knowledge = HotelKnowledgeBase(
        docs,
        KeywordEmbeddings(),
        qdrant_url="",
        collection="auto_sync_active",
        collection_prefix="auto_sync",
        vector_size=8,
        score_threshold=0.5,
        auto_index=False,
    )
    state = StateManager(tmp_path / "state.db", auto_migrate=True)

    async def scenario() -> tuple[str, dict[str, object]]:
        synchronizer = KnowledgeIndexSynchronizer(
            knowledge,
            state,
            asyncio.Lock(),
            poll_seconds=0.01,
        )
        await synchronizer.sync_current()
        manual.write_text(
            "# 酒店手册\n\n## 早餐\n早餐 7 点开始。\n\n## 无线网络\n客房 WiFi：8888888",
            encoding="utf-8",
        )
        expected = knowledge_version(docs)
        task = asyncio.create_task(synchronizer.run())
        try:
            for _ in range(100):
                status = await knowledge.status()
                if status["active_version"] == expected:
                    return expected, status
                await asyncio.sleep(0.01)
            raise AssertionError("知识文件变化后索引未自动切换")
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    expected_version, status = asyncio.run(scenario())

    assert status["active_version"] == expected_version
    events = state.audit_events()
    assert sum(
        item["event_type"] == "knowledge_index_auto_synced" for item in events
    ) == 2
