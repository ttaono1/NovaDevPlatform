# AI-TestOps RBAC (基于角色的权限控制) 架构方案归档

## 1. 架构概述

AI-TestOps 采用了多租户（Tenant）支持的细粒度基于角色的权限控制 (RBAC) 架构。权限控制方案全面覆盖了从数据库模型、后端接口防线到前端路由、组件级别（按钮级）的保护。

整体权限模型分为三个核心层级实体：
- **用户 (User)**：系统的实际登录人员
- **权限组/角色 (Group)**：通常对应业务团队的职能（如：产品经理、开发、测试、管理员等）
- **权限项 (Permission)**：系统功能的最小控制单元，如"查看缺陷"、"删除用例"

*补充说明*：为应对复杂情况，系统支持向用户直接赋予独立授权 (Direct Permissions)。实际鉴权时，用户的权限集 `= 所在组的权限组合 ∪ 个人独立权限`。

## 2. 权限命名规范

所有权限颗粒度均按照 `{模块}:{子模块}:{操作}` 的标准化标识进行命名（例如 `defect:list:delete`），确保前后端鉴权口径一致且高可读。

* 模块维度划分（共计九大主模块）：
  1. `dashboard`：仪表盘
  2. `defect`：缺陷管理
  3. `case`：测试用例库
  4. `ai`：AI测试用例生成
  5. `api`：接口测试
  6. `uitest`：UI自动化测试
  7. `tools`：其他工具
  8. `mgmt`：项目管理
  9. `sys`、`config`：统一配置中心

* 操作维度常规命名：
  - `view`: 查看/进入页面权限
  - `create`: 新建权限
  - `edit` / `update`: 编辑修改权限
  - `delete`: 删除权限
  - `export` / `import`: 导入导出权限
  - `execute`: 运行/执行任务权限

## 3. 后端权限实现落地

1. **依赖注入卡口 (Dependency Injection)**：
   在 FastAPI 后端路由中，通过提取用户的权限实现统一拦截。
   特权路由（如：`/api/v1/sys/users`、系统核心配置修改）直接基于 `Depends(get_current_superuser)` 判断。该判定对 `User.is_superuser == True` 的超级管理员直接予以放行。

2. **数据隔离 (Tenant & Project Isolation)**：
   普通的列表接口（如上述 `/users` 拉取人员名单以供指派责任人等），虽然对全体登录用户开放，但会在 SQL 逻辑底层强制 `where(User.tenant_id == current_user.tenant_id)`，确保不同组织的职员不发生越权泄露。

3. **Schema 层智能翻译**：
   在输出层，针对带有权限/租户信息的关键返回（如：`UserRead`），启用了 Pydantic 的 `from_attributes=True` 支持，将底层的 SQLAlchemy 关系型 `Group` 查询平滑地翻译成嵌套的字典数据提供给前端。

## 4. 前端权限实现落地

1. **Pinia 状态级核心防线** (`/stores/user.ts`)：
   提供了全局可访问的 `hasPermission(code: string)` Getter 方法。该方法内部会自动识别并豁免 `is_superuser` 类型的超级管理员账号（对于超管始终返回 true）。

2. **路由智能守卫机制** (`/router/index.ts`)：
   - 给各路由节点补充 `meta.permission` 标记。
   - 用户登入或浏览器刷新会检查并缓存个人权限。
   - 当用户访问 `defects` 这种带权限的路由时，若被判定无操作权：
      - 系统不再直接粗暴抛出 `403` 拦截页。
      - 而是触发 **智能重定向 (Smart Redirect)**，在优先路由队列 `ORDERED_PERMISSION_ROUTES` 中找到第一个当前用户有权访问的替代页面进行跳转。
   - 当普通用户未被系统分配任何模块的浏览权限时，才被跳转至专属的 `/no-permission` 引导页提示其联系管理员排查。

3. **菜单与按钮级 Gating (DOM 层拦截)**：
   - 左侧 `MainLayout.vue` 导航栏会通过 `v-if="userStore.hasPermission('...')"` 来隐藏相关一二级导航菜单。无相关权限，菜单即隐身。
   - 每个模块列表页（如版本列表、缺陷工作台、AI提示词管理等），对 "编辑"、"删除"、"复制" 等关键按钮全面使用了 `v-if` 条件渲染。由于使用的是 `v-if` 并非 `disabled` 属性，黑客无法通过开发者工具删除属性来获得被锁定的操作能力，兼顾了体验与绝对安全。

## 5. 权限分配器底层细节（管理员视图）

系统内的权限分配树统一采用 **三层渲染（大模块 -> 子模块 -> 具体操作）**。
- 为了应对前端 Ant Design 的 TreeSelect 虚拟父级陷阱（当选择了父节点后提交数据只会返回如 `module:缺陷管理` 这种非真实 UUID 字符串的情况）。
- TreeSelect 设置了 `:show-checked-strategy="SHOW_ALL"` 确保提交行为可以收集包含子叶子（真正的权限主键 UUID）在内的所有节点。
- 发送更新请求时，执行了标准的拦截过滤逻辑 `filter(id => !id.startsWith('module:'))`，成功分离虚拟层与实体层，保证存入数据库映射表 (`sys_user_permissions` / `sys_user_groups`) 的全是有效的真实 UUID，不会造成后端 500 或关联更新失败。

## 6. 系统默认初始化

在系统新环境部署的 `init_db.py` 阶段，会自动向库表写入涵盖所有 78 项关键动作的核心权限字典数据，并保证 `SuperAdmin` 角色的天然通行。管理员随后即可在前端的 `统一配置中心` -> `职能团队 / 权限组管理` 页面灵活通过树形界面进行交叉自由分配。
