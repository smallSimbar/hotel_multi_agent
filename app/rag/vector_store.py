"""酒店知识库：加载业务文档并在 Qdrant 中维护增量向量索引。"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import re
import unicodedata
import uuid
import zipfile
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_core.vectorstores import VectorStoreRetriever
from langchain_qdrant import QdrantVectorStore
from qdrant_client import QdrantClient
from qdrant_client.models import (
    CreateAlias,
    CreateAliasOperation,
    DeleteAlias,
    DeleteAliasOperation,
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointIdsList,
    VectorParams,
)

from app.core.human_check import detect_prompt_injection

SUPPORTED_MANUAL_EXTENSIONS = frozenset({".md", ".txt", ".docx"})
MAX_MANUAL_TEXT_CHARS = 2_000_000
MAX_DOCX_ENTRIES = 500
MAX_DOCX_UNCOMPRESSED_BYTES = 25 * 1024 * 1024


class UnavailableKnowledgeBase:
    """Embedding 未配置时的显式不可用实现。"""

    backend = "unconfigured"

    async def retrieve(self, query: str) -> list[Document]:
        del query
        raise RuntimeError("未配置 DASHSCOPE_API_KEY，无法生成 Embedding")

    async def health(self) -> bool:
        """未配置知识库始终返回不可用。"""

        return False


class HotelKnowledgeBase:
    """封装文档索引、版本计算、增量更新和相似度检索。"""

    def __init__(
        self,
        docs_dir: Path,
        embeddings: Embeddings,
        qdrant_url: str,
        collection: str,
        vector_size: int,
        score_threshold: float,
        *,
        collection_prefix: str | None = None,
        auto_index: bool = True,
    ) -> None:
        self.docs_dir = docs_dir
        self.embeddings = embeddings
        self.collection = collection
        self.collection_prefix = collection_prefix or collection
        self.vector_size = vector_size
        self.score_threshold = score_threshold
        self.client = (
            QdrantClient(url=qdrant_url, timeout=5, check_compatibility=False)
            if qdrant_url
            else QdrantClient(":memory:")
        )
        self._retriever: VectorStoreRetriever | None = None
        self.index_version: str | None = None
        self.auto_index = auto_index
        self._lock = asyncio.Lock()

    @property
    def backend(self) -> str:
        return "langchain_qdrant"

    async def retrieve(self, query: str) -> list[Document]:
        """确保索引存在后执行带阈值的相似度检索。"""

        await self.ensure_index()
        if self._retriever is None:
            raise RuntimeError("Qdrant Retriever 未初始化")
        return await self._retriever.ainvoke(query)

    async def ensure_index(self) -> None:
        """连接已部署索引；测试模式可按需自动创建。"""

        if self._retriever is not None:
            return
        async with self._lock:
            if self._retriever is not None:
                return
            operation = self._initialize_sync if self.auto_index else self._connect_sync
            await asyncio.to_thread(operation)

    async def health(self) -> bool:
        """验证活动别名或集合存在且能读取集合信息。"""

        try:
            await asyncio.to_thread(self.client.get_collection, self.collection)
            return True
        except Exception:
            return False

    async def deploy(self) -> dict[str, str | None]:
        """构建不可变版本集合，并原子切换活动别名。"""

        async with self._lock:
            return await asyncio.to_thread(self._deploy_sync)

    async def rollback(self, version: str) -> dict[str, str | None]:
        """把活动别名回滚到指定的已存在版本。"""

        if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", version):
            raise ValueError("索引版本格式无效")
        async with self._lock:
            return await asyncio.to_thread(self._rollback_sync, version)

    async def status(self) -> dict[str, object]:
        """返回活动版本和当前保留的全部版本集合。"""

        return await asyncio.to_thread(self._status_sync)

    async def rebuild(self) -> None:
        """显式删除并重建整个集合，用于模型维度或语料策略变更。"""

        async with self._lock:
            await asyncio.to_thread(self._rebuild_sync)

    def _rebuild_sync(self) -> None:
        if self.client.collection_exists(self.collection):
            self.client.delete_collection(self.collection)
        self._retriever = None
        self._initialize_sync()

    def _initialize_sync(self) -> None:
        """创建集合，仅向量化发生变化的文档，并删除已移除文档。"""

        if not self.client.collection_exists(self.collection):
            self.client.create_collection(
                collection_name=self.collection,
                vectors_config=VectorParams(
                    size=self.vector_size,
                    distance=Distance.COSINE,
                ),
                metadata={
                    "source": "app/rag/docs",
                    "embedding": "text-embedding-v4",
                },
            )
        vector_store = QdrantVectorStore(
            client=self.client,
            collection_name=self.collection,
            embedding=self.embeddings,
        )
        documents, self.index_version = prepare_documents(self.docs_dir)
        ids = [
            str(uuid.uuid5(uuid.NAMESPACE_URL, str(document.metadata["id"])))
            for document in documents
        ]
        # 先读取稳定 UUID 对应的载荷，用内容哈希判断是否需要重新向量化。
        existing = {
            str(point.id): point
            for point in self.client.retrieve(
                collection_name=self.collection,
                ids=ids,
                with_payload=True,
                with_vectors=False,
            )
        }
        changed_documents: list[Document] = []
        changed_ids: list[str] = []
        for point_id, document in zip(ids, documents, strict=True):
            point = existing.get(point_id)
            metadata = (
                point.payload.get("metadata", {})
                if point is not None and point.payload
                else {}
            )
            if metadata.get("content_hash") != document.metadata["content_hash"]:
                changed_documents.append(document)
                changed_ids.append(point_id)
        if changed_documents:
            vector_store.add_documents(documents=changed_documents, ids=changed_ids)
        # 清理当前知识目录中已经删除的文档，避免旧政策继续被检索。
        indexed_points, _ = self.client.scroll(
            collection_name=self.collection,
            scroll_filter=Filter(
                must=[
                    FieldCondition(
                        key="metadata.index_namespace",
                        match=MatchValue(value=str(self.docs_dir.resolve())),
                    )
                ]
            ),
            limit=10_000,
            with_payload=False,
            with_vectors=False,
        )
        stale_ids = {str(point.id) for point in indexed_points} - set(ids)
        if stale_ids:
            self.client.delete(
                collection_name=self.collection,
                points_selector=PointIdsList(points=sorted(stale_ids)),
            )
        self._retriever = vector_store.as_retriever(
            search_type="similarity_score_threshold",
            search_kwargs={"k": 3, "score_threshold": self.score_threshold},
        )

    def _connect_sync(self) -> None:
        self.client.get_collection(self.collection)
        vector_store = QdrantVectorStore(
            client=self.client,
            collection_name=self.collection,
            embedding=self.embeddings,
        )
        self._retriever = vector_store.as_retriever(
            search_type="similarity_score_threshold",
            search_kwargs={"k": 3, "score_threshold": self.score_threshold},
        )

    def _deploy_sync(self) -> dict[str, str | None]:
        documents, version = prepare_documents(self.docs_dir)
        target = f"{self.collection_prefix}_{version}"
        target_ready = False
        if self.client.collection_exists(target):
            collection_info = self.client.get_collection(target)
            target_ready = collection_info.points_count == len(documents)
            if not target_ready:
                self.client.delete_collection(target)
        if not target_ready:
            self.client.create_collection(
                collection_name=target,
                vectors_config=VectorParams(
                    size=self.vector_size,
                    distance=Distance.COSINE,
                ),
                metadata={
                    "source": "app/rag/docs",
                    "index_version": version,
                },
            )
            vector_store = QdrantVectorStore(
                client=self.client,
                collection_name=target,
                embedding=self.embeddings,
            )
            ids = [
                str(uuid.uuid5(uuid.NAMESPACE_URL, str(document.metadata["id"])))
                for document in documents
            ]
            vector_store.add_documents(documents=documents, ids=ids)
        previous = self._switch_alias_sync(target)
        self.index_version = version
        self._retriever = None
        self._connect_sync()
        return {"active_collection": target, "version": version, "previous": previous}

    def _rollback_sync(self, version: str) -> dict[str, str | None]:
        target = f"{self.collection_prefix}_{version}"
        if not self.client.collection_exists(target):
            raise ValueError(f"索引版本不存在：{version}")
        if self.client.get_collection(target).points_count == 0:
            raise ValueError(f"索引版本不完整，不能回滚：{version}")
        previous = self._switch_alias_sync(target)
        self.index_version = version
        self._retriever = None
        self._connect_sync()
        return {"active_collection": target, "version": version, "previous": previous}

    def _switch_alias_sync(self, target: str) -> str | None:
        aliases = {
            item.alias_name: item.collection_name
            for item in self.client.get_aliases().aliases
        }
        previous = aliases.get(self.collection)
        operations: list[CreateAliasOperation | DeleteAliasOperation] = []
        if previous:
            operations.append(
                DeleteAliasOperation(
                    delete_alias=DeleteAlias(alias_name=self.collection)
                )
            )
        operations.append(
            CreateAliasOperation(
                create_alias=CreateAlias(
                    collection_name=target,
                    alias_name=self.collection,
                )
            )
        )
        self.client.update_collection_aliases(
            change_aliases_operations=operations
        )
        return previous

    def _status_sync(self) -> dict[str, object]:
        aliases = {
            item.alias_name: item.collection_name
            for item in self.client.get_aliases().aliases
        }
        active_collection = aliases.get(self.collection)
        version_prefix = f"{self.collection_prefix}_"
        versions = sorted(
            item.name
            for item in self.client.get_collections().collections
            if item.name.startswith(version_prefix)
        )
        return {
            "alias": self.collection,
            "active_collection": active_collection,
            "active_version": (
                active_collection.removeprefix(version_prefix)
                if active_collection and active_collection.startswith(version_prefix)
                else None
            ),
            "versions": versions,
        }


def load_documents(docs_dir: Path) -> list[Document]:
    """加载业务手册和 CSV 高频问答，生成统一 Document 列表。"""

    documents: list[Document] = []
    for path in sorted(docs_dir.iterdir()):
        if path.suffix.lower() == ".md":
            documents.extend(load_markdown(path))
        elif path.suffix.lower() == ".txt":
            documents.extend(load_plain_text(path))
        elif path.suffix.lower() == ".docx":
            documents.extend(load_docx(path))
    csv_path = docs_dir / "common_qna.csv"
    with csv_path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            documents.append(
                Document(
                    page_content=f"问题：{row['question']}\n答案：{row['answer']}",
                    metadata={
                        "id": row["id"],
                        "title": "高频问答",
                        "section": row["question"],
                        "source": csv_path.name,
                    },
                )
            )
    return documents


def prepare_documents(docs_dir: Path) -> tuple[list[Document], str]:
    """加载并标记文档，计算与版本化部署完全一致的语料版本。"""

    documents = load_documents(docs_dir)
    namespace = str(docs_dir.resolve())
    for document in documents:
        document.metadata["content_hash"] = document_hash(document)
        document.metadata["index_namespace"] = namespace
    version = hashlib.sha256(
        "\n".join(
            f"{document.metadata['id']}:{document.metadata['content_hash']}"
            for document in documents
        ).encode()
    ).hexdigest()[:16]
    return documents, version


def knowledge_version(docs_dir: Path) -> str:
    """返回当前磁盘语料将生成的索引版本。"""

    return prepare_documents(docs_dir)[1]


def document_hash(document: Document) -> str:
    """同时计算正文和来源元数据，确保标题修改也会生成新索引版本。"""

    metadata = document.metadata
    content = "\n".join(
        (
            document.page_content,
            str(metadata.get("id", "")),
            str(metadata.get("title", "")),
            str(metadata.get("section", "")),
            str(metadata.get("source", "")),
        )
    )
    return hashlib.sha256(content.encode()).hexdigest()


def load_markdown(path: Path) -> list[Document]:
    """按二级标题切分 Markdown，每节保留稳定来源元数据。"""

    text = path.read_text(encoding="utf-8")
    title_match = re.search(r"^# (.+)$", text, re.MULTILINE)
    title = title_match.group(1) if title_match else path.stem
    sections = list(re.finditer(r"^## (.+)$", text, re.MULTILINE))
    if not sections:
        content = re.sub(r"^# .+$", "", text, count=1, flags=re.MULTILINE).strip()
        return (
            [
                Document(
                    page_content=" ".join(content.split()),
                    metadata={
                        "id": f"{path.stem}-1",
                        "title": title,
                        "section": "正文",
                        "source": path.name,
                    },
                )
            ]
            if content
            else []
        )
    documents: list[Document] = []
    for index, section in enumerate(sections):
        end = sections[index + 1].start() if index + 1 < len(sections) else len(text)
        content = " ".join(text[section.end() : end].strip().split())
        section_name = section.group(1).strip()
        documents.append(
            Document(
                page_content=content,
                metadata={
                    "id": f"{path.stem}-{index + 1}",
                    "title": title,
                    "section": section_name,
                    "source": path.name,
                },
            )
        )
    return documents


def load_plain_text(path: Path) -> list[Document]:
    """把 UTF-8 纯文本按段落组合成适合检索的稳定分块。"""

    text = path.read_text(encoding="utf-8")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    title = lines[0] if lines else path.stem
    return _chunk_blocks(path, lines[1:] or lines, title, "txt")


def load_docx(path: Path) -> list[Document]:
    """使用 DOCX 的标准 XML 内容读取正文，避免引入重量级解析依赖。"""

    blocks = _docx_blocks(path.read_bytes())
    title = blocks[0] if blocks else path.stem
    return _chunk_blocks(path, blocks[1:] or blocks, title, "docx")


def validate_manual_content(filename: str, content: bytes) -> None:
    """在落盘前检查格式、资源上限和明显的知识库投毒指令。"""

    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_MANUAL_EXTENSIONS:
        raise ValueError("仅支持 .md、.txt 和 .docx 格式")
    if suffix in {".md", ".txt"}:
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Markdown 和纯文本手册必须使用 UTF-8 编码") from exc
        if not text.strip():
            raise ValueError("手册内容不能为空")
        _validate_manual_text(text)
        return
    blocks = _docx_blocks(content)
    if not blocks:
        raise ValueError("DOCX 文件无有效正文")
    _validate_manual_text("\n".join(blocks))


def _validate_manual_text(text: str) -> None:
    """拒绝不可见控制字符、脚本载荷和覆盖系统指令的内容。"""

    if len(text) > MAX_MANUAL_TEXT_CHARS:
        raise ValueError("手册可索引正文不能超过 200 万字符")
    if any(
        unicodedata.category(character) == "Cc"
        and character not in {"\n", "\r", "\t"}
        for character in text
    ):
        raise ValueError("手册包含不允许的控制字符")
    if re.search(r"<(script|iframe|object)\b|javascript\s*:", text, re.I):
        raise ValueError("手册包含不允许的脚本或嵌入内容")
    if detect_prompt_injection(text).blocked:
        # 管理员身份不等于文档内容可信，疑似指令覆盖必须在向量化之前截断。
        raise ValueError("手册疑似包含覆盖系统指令或索取内部信息的内容")


def _docx_blocks(content: bytes) -> list[str]:
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_DOCX_ENTRIES:
                raise ValueError("DOCX 文件条目数量异常")
            if any(entry.flag_bits & 0x1 for entry in entries):
                raise ValueError("不支持加密的 DOCX 文件")
            if sum(entry.file_size for entry in entries) > MAX_DOCX_UNCOMPRESSED_BYTES:
                raise ValueError("DOCX 解压后内容不能超过 25 MB")
            document_info = archive.getinfo("word/document.xml")
            if (
                document_info.file_size > 1024 * 1024
                and document_info.compress_size > 0
                and document_info.file_size / document_info.compress_size > 200
            ):
                raise ValueError("DOCX 正文压缩比异常")
            document_xml = archive.read("word/document.xml")
    except (KeyError, zipfile.BadZipFile) as exc:
        raise ValueError("DOCX 文件结构无效") from exc
    try:
        root = ElementTree.fromstring(document_xml)
    except ElementTree.ParseError as exc:
        raise ValueError("DOCX 正文 XML 无效") from exc
    paragraphs: list[str] = []
    for paragraph in root.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"):
        text = "".join(
            node.text or ""
            for node in paragraph.iter(
                "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"
            )
        ).strip()
        if text:
            paragraphs.append(text)
    return paragraphs


def _chunk_blocks(
    path: Path,
    blocks: list[str],
    title: str,
    id_suffix: str,
    *,
    max_chars: int = 1200,
) -> list[Document]:
    chunks: list[str] = []
    current: list[str] = []
    current_length = 0
    for block in blocks:
        if current and current_length + len(block) + 1 > max_chars:
            chunks.append("\n".join(current))
            current = []
            current_length = 0
        current.append(block)
        current_length += len(block) + 1
    if current:
        chunks.append("\n".join(current))
    return [
        Document(
            page_content=chunk,
            metadata={
                "id": f"{path.stem}-{id_suffix}-{index}",
                "title": title,
                "section": f"正文 {index}",
                "source": path.name,
            },
        )
        for index, chunk in enumerate(chunks, start=1)
    ]
