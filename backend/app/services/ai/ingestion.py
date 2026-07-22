"""
文档摄入模块 (Document Ingestion)

负责读取需求文档、分块、向量化并存入 pgvector。

================================================================================
【设计说明】文档摄入流程
================================================================================

1. 加载文档（Markdown/TXT/PDF）
2. 文本分块（Text Split / Chunking）
3. 调用 Embedding 接口生成向量
4. 存入 pgvector 表

支持的文件格式：
- Markdown (.md)
- 纯文本 (.txt)
- PDF (.pdf) - 需要额外依赖

================================================================================
"""

import hashlib
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.services.ai.config import LLMProvider, ai_settings


@dataclass
class DocumentChunkData:
    """文档分块数据"""
    chunk_index: int
    content: str
    embedding: list[float] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class DocumentData:
    """文档数据"""
    document_id: str
    filename: str
    content: str
    file_hash: str
    chunks: list[DocumentChunkData] = field(default_factory=list)


# ============== Embedding 服务 ==============

class BaseEmbedding:
    """Embedding 抽象基类"""
    
    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """批量生成文本向量"""
        raise NotImplementedError
    
    async def embed_query(self, text: str) -> list[float]:
        """生成查询向量"""
        embeddings = await self.embed_texts([text])
        return embeddings[0]


class MockEmbedding(BaseEmbedding):
    """
    Mock Embedding 服务
    
    用于测试，返回随机向量。
    """
    
    def __init__(self, dimension: int = 1536):
        self.dimension = dimension
    
    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """生成随机向量（用于测试）"""
        embeddings = []
        for text in texts:
            # 基于文本内容生成伪随机向量（保证相同文本得到相同向量）
            seed = int(hashlib.md5(text.encode()).hexdigest()[:8], 16)
            np.random.seed(seed)
            vec = np.random.randn(self.dimension).astype(float)
            # 归一化
            vec = vec / np.linalg.norm(vec)
            embeddings.append(vec.tolist())
        return embeddings


class OpenAIEmbedding(BaseEmbedding):
    """
    OpenAI Embedding 服务
    
    使用 text-embedding-3-small 或其他模型。
    """
    
    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
    ):
        self.api_key = api_key or ai_settings.openai_api_key
        self.model = model or ai_settings.embedding_model
        self.base_url = base_url or ai_settings.openai_base_url
        self._client = None
    
    async def _get_client(self):
        if self._client is None:
            import httpx
            self._client = httpx.AsyncClient(
                base_url=self.base_url or "https://api.openai.com/v1",
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=60.0,
            )
        return self._client
    
    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """调用 OpenAI Embedding API"""
        client = await self._get_client()
        
        response = await client.post(
            "/embeddings",
            json={
                "model": self.model,
                "input": texts,
            },
        )
        response.raise_for_status()
        
        data = response.json()
        embeddings = [item["embedding"] for item in data["data"]]
        return embeddings


def get_embedding_service() -> BaseEmbedding:
    """
    获取 Embedding 服务实例
    
    根据配置自动选择 Mock 或 OpenAI。
    """
    provider = ai_settings.embedding_provider
    
    if provider == LLMProvider.MOCK:
        return MockEmbedding(dimension=ai_settings.embedding_dimension)
    elif provider == LLMProvider.OPENAI:
        return OpenAIEmbedding()
    else:
        # 默认使用 Mock
        return MockEmbedding(dimension=ai_settings.embedding_dimension)


# ============== 文档加载器 ==============

class DocumentLoader:
    """
    文档加载器
    
    支持 Markdown、TXT 格式。
    """
    
    @staticmethod
    def load_file(file_path: str | Path) -> str:
        """加载文件内容"""
        path = Path(file_path)
        
        if not path.exists():
            raise FileNotFoundError(f"文件不存在: {file_path}")
        
        suffix = path.suffix.lower()
        
        if suffix in (".md", ".txt", ".markdown"):
            return DocumentLoader._load_text(path)
        elif suffix == ".pdf":
            # PDF 需要额外处理
            return DocumentLoader._load_pdf(path)
        elif suffix in (".docx", ".doc"):
            return DocumentLoader._load_word(path)
        else:
            # 尝试作为纯文本读取
            return DocumentLoader._load_text(path)

    @staticmethod
    def _load_text(path: Path) -> str:
        """加载文本文件 (自动检测编码)"""
        try:
            # First try UTF-8
            return path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            # Try GB18030 (superset of GBK and GB2312)
            try:
                return path.read_text(encoding="gb18030")
            except UnicodeDecodeError:
                # Fallback: Detect encoding with chardet
                try:
                    import chardet
                    content_bytes = path.read_bytes()
                    result = chardet.detect(content_bytes)
                    encoding = result['encoding']
                    if encoding:
                         return content_bytes.decode(encoding)
                except ImportError:
                    pass
                
                # Final fallback
                return path.read_text(encoding="latin-1", errors="replace")

    @staticmethod
    def _load_word(path: Path) -> str:
        """加载 Word 文件 (.docx)"""
        suffix = path.suffix.lower()
        if suffix == ".docx":
            try:
                import docx
                doc = docx.Document(path)
                full_text = []
                for para in doc.paragraphs:
                    full_text.append(para.text)
                
                # Extract tables too
                for table in doc.tables:
                    for row in table.rows:
                        row_text = [cell.text for cell in row.cells]
                        full_text.append(" | ".join(row_text))
                
                return "\n".join(full_text)
            except ImportError:
                return "请安装 python-docx 以支持 .docx 解析: pip install python-docx"
            except Exception as e:
                return f"Word 解析失败: {str(e)}"
        else:
            return "暂不支持 .doc 格式 (仅支持 .docx). 请另存为 .docx 或 .txt 上传。"
    
    @staticmethod
    def _load_pdf(path: Path) -> str:
        """加载 PDF 文件"""
        try:
            import pypdf
            
            reader = pypdf.PdfReader(str(path))
            text_parts = []
            for page in reader.pages:
                text_parts.append(page.extract_text())
            return "\n\n".join(text_parts)
        except ImportError:
            raise ImportError("请安装 pypdf 库: pip install pypdf")
    
    @staticmethod
    def compute_hash(content: str) -> str:
        """计算内容哈希"""
        return hashlib.sha256(content.encode()).hexdigest()


# ============== 文本分块器 ==============

class TextSplitter:
    """
    文本分块器
    
    使用 LangChain 的 RecursiveCharacterTextSplitter。
    """
    
    def __init__(
        self,
        chunk_size: int | None = None,
        chunk_overlap: int | None = None,
    ):
        self.chunk_size = chunk_size or ai_settings.chunk_size
        self.chunk_overlap = chunk_overlap or ai_settings.chunk_overlap
        
        self._splitter = RecursiveCharacterTextSplitter(
            chunk_size=self.chunk_size,
            chunk_overlap=self.chunk_overlap,
            length_function=len,
            separators=["\n\n", "\n", "。", "！", "？", ".", "!", "?", " ", ""],
        )
    
    def split(self, text: str) -> list[str]:
        """分割文本"""
        return self._splitter.split_text(text)


# ============== 文档摄入服务 ==============

class IngestionService:
    """
    文档摄入服务
    
    负责完整的文档处理流程：加载 -> 分块 -> 向量化 -> 存储。
    
    Example:
        ```python
        service = IngestionService()
        
        # 从文件摄入
        doc = await service.ingest_file(
            file_path="docs/requirements.md",
            project_id="proj-001",
        )
        
        # 从文本摄入
        doc = await service.ingest_text(
            text="## 功能需求\\n...",
            filename="inline_doc.md",
            project_id="proj-001",
        )
        ```
    """
    
    def __init__(
        self,
        embedding: BaseEmbedding | None = None,
        splitter: TextSplitter | None = None,
    ):
        self._embedding = embedding or get_embedding_service()
        self._splitter = splitter or TextSplitter()
    
    async def ingest_file(
        self,
        file_path: str | Path,
        project_id: str,
        document_id: str | None = None,
    ) -> DocumentData:
        """
        从文件摄入文档
        
        Args:
            file_path: 文件路径
            project_id: 项目 ID
            document_id: 文档 ID（可选，默认自动生成）
        
        Returns:
            DocumentData: 处理后的文档数据
        """
        path = Path(file_path)
        content = DocumentLoader.load_file(path)
        
        return await self.ingest_text(
            text=content,
            filename=path.name,
            project_id=project_id,
            document_id=document_id,
        )
    
    async def ingest_text(
        self,
        text: str,
        filename: str,
        project_id: str,
        document_id: str | None = None,
    ) -> DocumentData:
        """
        从文本摄入文档
        
        Args:
            text: 文档内容
            filename: 文件名
            project_id: 项目 ID
            document_id: 文档 ID
        
        Returns:
            DocumentData: 处理后的文档数据
        """
        doc_id = document_id or str(uuid.uuid4())
        file_hash = DocumentLoader.compute_hash(text)
        
        # 1. 分块
        chunk_texts = self._splitter.split(text)
        
        # 2. 批量向量化
        embeddings = await self._embedding.embed_texts(chunk_texts)
        
        # 3. 构建分块数据
        chunks = []
        for i, (chunk_text, embedding) in enumerate(zip(chunk_texts, embeddings)):
            chunks.append(DocumentChunkData(
                chunk_index=i,
                content=chunk_text,
                embedding=embedding,
                metadata={
                    "document_id": doc_id,
                    "project_id": project_id,
                    "source_file": filename,
                },
            ))
        
        return DocumentData(
            document_id=doc_id,
            filename=filename,
            content=text,
            file_hash=file_hash,
            chunks=chunks,
        )
    
    async def save_to_db(
        self,
        doc: DocumentData,
        project_id: str,
        session,  # AsyncSession
    ) -> None:
        """
        保存文档到数据库
        
        Args:
            doc: 文档数据
            project_id: 项目 ID
            session: SQLAlchemy 异步 Session
        """
        from app.models.vector_store import DocumentChunk, RequirementDocument
        
        # 1. 保存文档元信息
        req_doc = RequirementDocument(
            id=uuid.UUID(doc.document_id),
            project_id=uuid.UUID(project_id),
            filename=doc.filename,
            file_hash=doc.file_hash,
            status="completed",
            chunk_count=len(doc.chunks),
        )
        session.add(req_doc)
        
        # 2. 保存分块
        for chunk in doc.chunks:
            db_chunk = DocumentChunk(
                document_id=uuid.UUID(doc.document_id),
                project_id=uuid.UUID(project_id),
                chunk_index=chunk.chunk_index,
                content=chunk.content,
                embedding=chunk.embedding,
                source_file=doc.filename,
            )
            session.add(db_chunk)
        
        await session.commit()
