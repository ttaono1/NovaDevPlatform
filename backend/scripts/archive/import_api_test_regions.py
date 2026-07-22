"""
导入 api-test 的区域服务器配置(regions.yaml)到 system_regions 表

数据是真实的(CN已上线,US已上线,DE/SG未上线但配置完整),不是占位模板,可以直接导入使用。
"""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.models.api_test_integration_config import SystemRegion
from app.models import *  # noqa: F401,F403

RESOLUTION_ENDPOINT = {"test": "https://api-test.ugeecloud.com", "prod": "https://api.ugeecloud.com"}
DEFAULT_REGION = "CN"

REGIONS = [
    {
        "region_code": "CN", "region_name": "中国服务器", "group_type": "domestic",
        "app_urls": {"test": "https://api-test.ugeecloud.com", "prod": "https://cn.ugeecloud.com"},
        "admin_urls": {"test": "http://api-test.ugeecloud.com:7777", "prod": "http://admin.ugeecloud.com"},
        "route_expected": {"test": "https://api-test.ugeecloud.com", "prod": "https://cn.ugeecloud.com"},
        "countries": ["CN"],
    },
    {
        "region_code": "US", "region_name": "美国服务器", "group_type": "overseas",
        "app_urls": {"test": None, "prod": "https://us.ugeecloud.com"},
        "admin_urls": {"test": "http://api-test.ugeecloud.com:7777", "prod": "http://admin-us.ugeecloud.com"},
        "route_expected": {"test": "https://us.ugeecloud.com", "prod": "https://us.ugeecloud.com"},
        "countries": ["US", "CA", "MX", "BR", "AR", "CL", "CO", "PE", "UY", "EC", "VE", "PY"],
    },
    {
        "region_code": "DE", "region_name": "德国服务器", "group_type": "overseas",
        "app_urls": {"test": None, "prod": None},
        "admin_urls": {"test": "http://api-test.ugeecloud.com:7777", "prod": None},
        "route_expected": {"test": "https://de.ugeecloud.com", "prod": "https://de.ugeecloud.com"},
        "countries": [
            "DE", "FR", "LU", "IT", "ES", "PT", "NL", "BE", "AT", "IE", "PL", "RO", "GR", "CZ", "HU",
            "SE", "BG", "SK", "DK", "FI", "HR", "LT", "LV", "SI", "EE", "CY", "MT", "GB", "NO", "IS",
            "CH", "IL", "MC", "MK", "RS", "UA", "RU", "TR", "SA", "AE", "IR", "IQ", "QA", "KW", "OM",
            "LB", "JO", "BH", "YE", "ZA", "ZW", "MZ", "EG", "MA", "TN", "MU", "UG", "KE", "TZ", "CI",
            "GH", "NG",
        ],
    },
    {
        "region_code": "SG", "region_name": "新加坡服务器", "group_type": "overseas",
        "app_urls": {"test": None, "prod": None},
        "admin_urls": {"test": "http://api-test.ugeecloud.com:7777", "prod": None},
        "route_expected": {"test": "https://sg.ugeecloud.com", "prod": "https://sg.ugeecloud.com"},
        "countries": ["SG", "MY", "ID", "VN", "PH", "TH", "JP", "KR", "AU", "NZ", "IN", "PK", "BD", "LK", "MV", "HK", "TW"],
    },
]


async def import_regions():
    engine = create_async_engine(settings.database_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        for region in REGIONS:
            result = await session.execute(
                select(SystemRegion).where(SystemRegion.region_code == region["region_code"])
            )
            existing = result.scalars().first()

            if existing:
                for k, v in region.items():
                    setattr(existing, k, v)
                existing.resolution_endpoint = RESOLUTION_ENDPOINT
                existing.is_default_region = region["region_code"] == DEFAULT_REGION
                print(f"✅ 更新: {region['region_code']} {region['region_name']}")
            else:
                session.add(SystemRegion(
                    **region,
                    resolution_endpoint=RESOLUTION_ENDPOINT,
                    is_default_region=region["region_code"] == DEFAULT_REGION,
                ))
                print(f"✅ 新建: {region['region_code']} {region['region_name']}")

        await session.commit()

    await engine.dispose()
    print(f"🎉 区域配置导入完成,共 {len(REGIONS)} 个区域")


if __name__ == "__main__":
    asyncio.run(import_regions())
