"""
接口测试用文件模型

支持 multipart/form-data 文件上传型接口的调试/执行:上传的文件存本地磁盘,
step_config 里的 body_files 只存 file_id 引用,执行器(runners.py)在真正发请求前
按 id 查这张表把字节读出来拼进 httpx 的 files= 参数——跟证书(Certificate)按id在
执行器内部查库解析的模式完全一致,不是新发明一套。
"""

import uuid

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class TestFile(BaseModel):
    """
    接口测试用上传文件

    Attributes:
        name: 展示名称,默认用原始文件名
        filename: 原始文件名(含扩展名),发起multipart请求时作为文件名传给对方
        file_path: 本地磁盘存储路径,内部使用,不对外暴露
        file_size: 字节数
        content_type: MIME类型
        project_id: 所属项目,为空则为全局文件
    """

    __tablename__ = "test_files"

    name: Mapped[str] = mapped_column(String(200), nullable=False, comment="展示名称,默认用原始文件名")
    filename: Mapped[str] = mapped_column(String(255), nullable=False, comment="原始文件名(含扩展名)")
    file_path: Mapped[str] = mapped_column(String(500), nullable=False, comment="本地磁盘存储路径")
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    content_type: Mapped[str | None] = mapped_column(String(100), nullable=True, comment="MIME类型,发起multipart请求时用")
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="所属项目ID,为空则为全局文件",
    )

    def __repr__(self) -> str:
        return f"<TestFile(id={self.id}, filename={self.filename})>"
