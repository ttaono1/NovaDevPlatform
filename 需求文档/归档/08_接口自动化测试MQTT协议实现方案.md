# 08_接口自动化测试MQTT协议实现方案

> **文档状态**：已归档 ✅
> **方案背景**：为了支持物联网 (IoT) 及高并发消息队列场景下的接口测试，AI-TestOps 在原有 HTTP 协议之上，扩展实现了对 MQTT 协议（支持标准连接、安全加密、双向认证、消息发布/订阅/等待及混合编排）的完整自动化测试能力。

---

# 一、功能全景设计

MQTT 协议在接口自动化测试中被拆分为 **4 种核心步骤类型**，支持在同一个测试场景内与 HTTP 步骤进行无缝混合编排、上下文变量传递及断言校验。

```
                    ┌──────────────────────────────┐
                    │       MQTT 协议测试步骤       │
                    └──────────────┬───────────────┘
                                   │
      ┌────────────────┬───────────┴────┬────────────────┐
      ▼                ▼                ▼                ▼
【mqtt_publish】 【mqtt_subscribe】 【mqtt_wait】  【mqtt_pub_sub】
   发布消息         长连接订阅消息     阻塞等待接收      发布并等待响应
```

### 1.1 核心步骤类型
1. **`mqtt_publish` (消息发布)**：
   * **作用**：向指定主题发布 Payload。
   * **参数**：Broker 地址、Topic、QoS、Retain 标记、Payload 文本/JSON。
2. **`mqtt_subscribe` (消息订阅)**：
   * **作用**：在后台建立持久连接并订阅主题，接收到的消息会自动暂存在内存缓冲区中，不阻塞后续测试步骤。
   * **参数**：Broker 地址、Topic、QoS。
3. **`mqtt_wait` (消息等待)**：
   * **作用**：阻塞等待前面已订阅主题中的指定消息。支持超时退出及内容断言。
   * **参数**：等待的 Topic、超时时间 (秒)、验证规则。
4. **`mqtt_pub_sub` (发布并等待订阅)**：
   * **作用**：单步骤内完成“发布命令 → 等待并捕获响应消息”的闭环测试，是最常用的控制/反馈测试链路。
   * **参数**：Broker 地址、发布 Topic、发布 Payload、订阅 Topic、超时时间。

---

# 二、系统架构与核心组件

## 2.1 运行时流程设计
MQTT 的异步/长连接特性与传统 HTTP “请求-响应”模式不同。执行器底层采用异步 `gmqtt` 库实现，通过全局连接池与消息捕获缓存区来保障多步骤间的数据流动。

```
TestScenarioRunner (场景执行器)
  │
  ├── 1. 解析环境变量 (Broker URL, 证书配置等)
  │
  ├── 2. 顺序执行步骤 (按 order_index 排序):
  │     ├── 执行 Step [HTTP]: 登录获取 Token 写入局部变量
  │     │
  │     ├── 执行 Step [mqtt_subscribe]: 订阅设备状态上报 Topic
  │     │     └── 异步启动 gmqtt 客户端连接 Broker，进入监听状态
  │     │
  │     ├── 执行 Step [mqtt_publish]: 向设备下发控制指令 (Payload 中引用 Token)
  │     │
  │     └── 执行 Step [mqtt_wait]: 阻塞等待设备状态 Topic 的最新消息
  │           └── 从缓存区读取设备上报的数据，执行 JSONPath 提取及断言校验
  │
  └── 3. 释放资源，关闭所有活跃的 MQTT 客户端连接
```

## 2.2 核心代码设计 (`backend/app/core/executor/runners.py`)

* **`MqttClientHelper`**：单例/连接管理器。负责维护每个测试执行实例内 Broker 地址与 `gmqtt.Client` 的映射，避免高频重复建立 TCP/TLS 连接。
* **异步监听与缓存**：订阅成功后，接收到的消息会暂存在 `MqttClientHelper.message_queues[client_id][topic]` 队列中，供后续的 `mqtt_wait` 步骤消费。

---

# 三、安全与证书支持 (mTLS)

为了支持工业级和金融级的 MQTT 安全传输，方案原生支持 **单向 TLS 加密** 与 **双向客户端证书认证 (mTLS)**。

### 3.1 证书配置模型 (`Certificate` Schema)
在数据库及系统配置中，证书以明文/文件映射方式管理：
```python
class CertificateCreate(BaseModel):
    name: str                   # 证书名称
    ca_cert: str                # CA 根证书文本 (PEM 格式)
    client_cert: Optional[str]  # 客户端证书文本 (PEM 格式，双向认证必填)
    client_key: Optional[str]   # 客户端私钥文本 (PEM 格式，双向认证必填)
```

### 3.2 SSL 上下文加载
在建立连接前，执行器会动态生成 SSL 上下文并注入 `gmqtt.Client`：
```python
# 核心伪代码示例
ssl_context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
ssl_context.load_verify_locations(cadata=ca_cert_content) # 加载CA根证书
if client_cert_content and client_key_content:
    # 写入临时文件或通过内存加载客户端双向认证证书与私钥
    ssl_context.load_cert_chain(certfile=cert_path, keyfile=key_path)
```

---

# 四、变量渲染、提取与脚本能力

MQTT 的 Topic 和 Payload 输入框全面接入了 **三层作用域变量渲染** 系统。

### 4.1 变量语法支持
在输入框中使用 `{{变量名}}` 或 `${变量名}` 进行占位。
例如，MQTT 订阅主题配置为：
`device/{{deviceId}}/telemetry`
在执行前，执行器会自动将其渲染为实际的设备 ID（如 `device/DEV_88912/telemetry`）。

### 4.2 响应变量提取 (JSONPath)
在 `mqtt_wait` 步骤中，可配置从接收到的 Payload（必须为 JSON）中自动提取属性并存入局部变量。
* **配置示例**：
  * **提取变量名**：`deviceStatus`
  * **表达式类型**：`JSONPath`
  * **提取表达式**：`$.state.status`
* **执行效果**：当收到 `{"state": {"status": "online"}}` 时，系统自动提取并将局部变量 `deviceStatus` 设为 `online`，供后续的 HTTP 或 MQTT 步骤使用。

### 4.3 预处理与后置 Python 脚本
执行器支持在步骤中嵌入自定义 Python 脚本，以满足动态签名（HMAC）、时间戳生成等高级需求。
* **API 调试与测试脚本模板**：
  ```python
  import time
  import uuid
  import json
  from urllib.parse import urlparse

  # ===== 读取变量 =====
  base_url = variables.get("baseUrl")
  secret_key = variables.get("secretKey")

  # ===== 动态计算参数 =====
  timestamp = str(int(time.time()))
  random_string = uuid.uuid4().hex

  # 将生成的变量写回上下文，供后续 MQTT Topic/Payload 引用
  variables["timestamp"] = timestamp
  variables["randomString"] = random_string
  ```

---

# 五、前端界面集成与交互优化

在前端界面（Vue 3 + Ant Design Vue），MQTT 测试能力集成于以下三个核心模块：

1. **接口资产管理 (ApiProjectManager.vue)**：
   * 支持协议选择 `MQTT`。提供了定制 of MQTT 编辑表单，包括 Broker、Topic、QoS 以及 Payload 输入框。
   * **样式优化**：在接口列表中，针对 MQTT 步骤的 Broker 地址及发布/订阅主题（`↑` 表示发布，`↓` 表示订阅）提供了 `flex` 流式徽章展示。超长主题名称会自动截断（`text-overflow: ellipsis`）并提供鼠标悬停 Tooltip 提示。
2. **场景步骤编排 (ScenarioEditor.vue)**：
   * 测试步骤支持拖拽排序（通过 `vuedraggable` 组件）。添加步骤时默认顺延，不再乱序。
   * 新增的 MQTT 步骤可以直接作为测试步骤插入到场景链路中，支持双击/点击配置其独有的 JSON 结构。
3. **执行记录看板 (ApiExecutions.vue)**：
   * 在执行结果中，用户可以点击 MQTT 步骤查看 **实时消息流模态框**。
   * 模态框以时间线（Timeline）方式直观展现 MQTT 消息的发送与接收细节，并标明每个消息的 QoS 级别和 Payload 内容。

---

# 六、开发总结与建议

* **稳定性保证**：所有的网络操作（TLS握手、QoS消息确认）全部采用非阻塞的 `asyncio` 写法，保证了单次测试场景的响应性能，在并发测试下不会阻塞后台调度主线程。
* **测试用例归档建议**：在配置 MQTT 测试时，请优先在**环境变量配置**中配置标准的全局 Broker 地址（如 `mqtt_broker`），而在具体的接口资产和步骤中直接使用 `{{mqtt_broker}}` 进行引用，从而实现测试用例在 `DEV` / `TEST` / `PROD` 间的平滑切换。
