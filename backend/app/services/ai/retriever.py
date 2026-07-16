"""
RAG 检索器模块 (Retriever)

在向量库中查找最相关的 Top-K 文档片段。

================================================================================
【设计说明】检索流程
================================================================================

1. 接收用户输入的"测试需求"或"功能点"
2. 调用 Embedding 服务生成查询向量
3. 在 pgvector 中执行相似度搜索
4. 返回 Top-K 最相关的文档片段

================================================================================
"""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.vector_store import DocumentChunk
from app.services.ai.config import ai_settings
from app.services.ai.ingestion import BaseEmbedding, get_embedding_service


@dataclass
class RetrievalResult:
    """检索结果"""
    chunk_id: str
    document_id: str
    content: str
    score: float
    metadata: dict[str, Any]


class RAGRetriever:
    """
    RAG 检索器
    
    基于 pgvector 的向量相似度搜索。
    
    Example:
        ```python
        retriever = RAGRetriever(session)
        
        results = await retriever.retrieve(
            query="用户可以通过 MQTT 控制设备开关",
            project_id="proj-001",
            top_k=5,
        )
        
        for result in results:
            print(f"[{result.score:.3f}] {result.content[:100]}...")
        ```
    """
    
    def __init__(
        self,
        session: AsyncSession,
        embedding: BaseEmbedding | None = None,
    ):
        self._session = session
        self._embedding = embedding or get_embedding_service()
    
    async def retrieve(
        self,
        query: str,
        project_id: str | None = None,
        document_id: str | None = None,
        top_k: int | None = None,
        score_threshold: float = 0.0,
    ) -> list[RetrievalResult]:
        """
        检索相关文档片段
        
        Args:
            query: 查询文本
            project_id: 限定项目 ID
            document_id: 限定文档 ID
            top_k: 返回数量
            score_threshold: 最低相似度阈值
        
        Returns:
            list[RetrievalResult]: 检索结果列表
        """
        top_k = top_k or ai_settings.retrieval_top_k
        
        # 1. 生成查询向量
        query_embedding = await self._embedding.embed_query(query)
        
        # 2. 构建查询
        # 使用 pgvector 的 <=> 操作符计算余弦距离
        # 注意：余弦距离 = 1 - 余弦相似度，越小越相似
        embedding_str = f"[{','.join(str(x) for x in query_embedding)}]"
        
        sql = text("""
            SELECT 
                id,
                document_id,
                content,
                source_file,
                1 - (embedding <=> :embedding::vector) as similarity
            FROM document_chunks
            WHERE embedding IS NOT NULL
        """ + (
            " AND project_id = :project_id" if project_id else ""
        ) + (
            " AND document_id = :document_id" if document_id else ""
        ) + """
            ORDER BY embedding <=> :embedding::vector
            LIMIT :limit
        """)
        
        params: dict[str, Any] = {
            "embedding": embedding_str,
            "limit": top_k,
        }
        if project_id:
            params["project_id"] = UUID(project_id)
        if document_id:
            params["document_id"] = UUID(document_id)
        
        # 3. 执行查询
        result = await self._session.execute(sql, params)
        rows = result.fetchall()
        
        # 4. 构建结果
        results = []
        for row in rows:
            similarity = float(row.similarity)
            
            if similarity < score_threshold:
                continue
            
            results.append(RetrievalResult(
                chunk_id=str(row.id),
                document_id=str(row.document_id),
                content=row.content,
                score=similarity,
                metadata={
                    "source_file": row.source_file,
                },
            ))
        
        return results
    
    async def retrieve_by_ids(
        self,
        chunk_ids: list[str],
    ) -> list[RetrievalResult]:
        """
        根据 ID 列表获取文档片段
        
        Args:
            chunk_ids: 分块 ID 列表
        
        Returns:
            list[RetrievalResult]: 检索结果列表
        """
        if not chunk_ids:
            return []
        
        stmt = select(DocumentChunk).where(
            DocumentChunk.id.in_([UUID(cid) for cid in chunk_ids])
        )
        
        result = await self._session.execute(stmt)
        chunks = result.scalars().all()
        
        return [
            RetrievalResult(
                chunk_id=str(chunk.id),
                document_id=str(chunk.document_id),
                content=chunk.content,
                score=1.0,
                metadata={
                    "source_file": chunk.source_file,
                },
            )
            for chunk in chunks
        ]


class InMemoryRetriever:
    """
    内存检索器
    
    用于测试或无数据库场景。
    """
    
    def __init__(self, embedding: BaseEmbedding | None = None):
        self._embedding = embedding or get_embedding_service()
        self._chunks: list[dict] = []
    
    def add_chunks(self, chunks: list[dict]) -> None:
        """添加文档片段"""
        self._chunks.extend(chunks)
    
    async def retrieve(
        self,
        query: str,
        top_k: int | None = None,
    ) -> list[RetrievalResult]:
        """检索相关片段"""
        import numpy as np
        
        if not self._chunks:
            return []
        
        top_k = top_k or ai_settings.retrieval_top_k
        
        # 生成查询向量
        query_embedding = await self._embedding.embed_query(query)
        query_vec = np.array(query_embedding)
        
        # 计算相似度
        results = []
        for chunk in self._chunks:
            if chunk.get("embedding") is None:
                continue
            
            chunk_vec = np.array(chunk["embedding"])
            similarity = np.dot(query_vec, chunk_vec) / (
                np.linalg.norm(query_vec) * np.linalg.norm(chunk_vec)
            )
            
            results.append({
                **chunk,
                "score": float(similarity),
            })
        
        # 排序并返回 Top-K
        results.sort(key=lambda x: x["score"], reverse=True)
        
        return [
            RetrievalResult(
                chunk_id=r.get("chunk_id", ""),
                document_id=r.get("document_id", ""),
                content=r.get("content", ""),
                score=r["score"],
                metadata=r.get("metadata", {}),
            )
            for r in results[:top_k]
        ]
