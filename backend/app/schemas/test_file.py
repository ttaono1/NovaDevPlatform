"""
接口测试用文件 Pydantic Schema
"""

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict


class TestFileRead(BaseModel):
    id: uuid.UUID
    name: str
    filename: str
    file_size: int
    content_type: Optional[str] = None
    project_id: Optional[uuid.UUID] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
