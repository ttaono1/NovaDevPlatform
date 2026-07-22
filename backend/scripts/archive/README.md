# 归档脚本说明

这里的脚本不参与正式部署流程（见根目录 `DEPLOY.md`），归档到这里只是为了不跟正式部署步骤混在
一起造成误用。按用途分两类：

## 一、已被 `seed_all_prompts.py` 取代（不要再运行）

`seed_all_prompts.py`（在 `backend/` 根目录）是提示词种子数据的**唯一权威来源**，自包含、
不依赖外部文件、幂等可重复执行。以下 4 个脚本是它取代之前的历史实现，内容已经并入
`seed_all_prompts.py`：

- `import_api_test_prompts.py` —— 依赖 `../api-test/prompts/*.md` 外部文件，换机器/换环境跑不了。
- `import_self_healing_prompt.py` —— 只导入自愈诊断这一条提示词。
- `seed_report_prompt.py` —— 只导入测试报告 AI 分析这一条提示词。
- `update_system_prompts.py` —— 只更新 `generate`/`review` 这两条提示词。

## 二、api-test 项目一次性数据迁移脚本（历史用途已完成）

AI-TestOps 早期从姊妹项目 `api-test` 迁移集成配置数据时写的一次性脚本，把 `api-test` 里的
YAML 配置文件导入到 AI-TestOps 对应的数据库表。这次迁移已经在原始环境上执行过，正常情况下
不会再需要重新运行（除非要在一台全新环境上重新灌一遍 api-test 遗留下来的历史配置）：

- `import_api_test_apifox_config.py` —— Apifox 集成配置（回归排除清单等）。
- `import_api_test_auto_login.py` —— 项目自动登录配置。
- `import_api_test_db_inspector.py` —— 业务数据库探查器配置。
- `import_api_test_feishu_config.py` —— 飞书集成配置。**⚠️ 注意：这个脚本源码里硬编码了一个
  真实的飞书机器人 Webhook 地址（不是占位符），运行前请确认该 Webhook 是否仍然有效，
  过期/需要轮换的话不要直接导入旧值。**
- `import_api_test_model_config.py` —— AI 模型结构化配置（api_key 留空需手填）。
- `import_api_test_regions.py` —— 区域服务器配置（CN/US/DE/SG，这份是真实数据）。
- `import_api_test_sources.py` —— 飞书文档批量导入源占位配置（这份本身就是空模板，不是真实数据）。

## 什么时候才需要重新跑这些脚本

- 第一类：**不需要**，永远用 `seed_all_prompts.py`。
- 第二类：只有在需要把 api-test 项目的历史集成配置重新导入到一个新数据库时才用得上——
  正常的服务器迁移/重新部署不需要，全新部署走 `DEPLOY.md` 的标准初始化步骤即可。
