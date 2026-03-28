# register.py 流程图

## 1. 总览

这份图只描述当前真实流程：

1. `register.py` 负责注册账号并产出账号 JSON
2. `codex_dashboard.py` 在上层负责 Redis 保存和 CPA 上传
3. 项目里已经没有旧版转换步骤

---

## 2. `register.py` 独立运行流程

```mermaid
flowchart TD
    A["程序启动 __main__"] --> B["设置 PROXY_URL / OUTPUT_FILE"]
    B --> C["check_ip(proxy) 检查代理出口"]
    C --> D["创建 counter / file_lock / stop_event"]
    D --> E["ThreadPoolExecutor 启动多个线程"]
    E --> F["每个线程循环执行 run_and_save()"]
    F --> G["调用 run(PROXY_URL)"]
    G --> H{"是否注册成功"}
    H -- "是" --> I["加锁并追加写入 accounts.json"]
    H -- "否" --> J["打印失败原因"]
    I --> K["sleep 2 秒后继续下一轮"]
    J --> K
    K --> F
```

---

## 3. 单个账号注册流程

```mermaid
flowchart TD
    A["run(proxy)"] --> B["创建代理 Session"]
    B --> C["get_email() 创建临时邮箱"]
    C --> D["generate_oauth_url() 初始化注册 OAuth"]
    D --> E["访问 auth_url 拿到 oai-did"]
    E --> F["_get_sentinel() 获取 sentinel token"]
    F --> G["authorize/continue + screen_hint=signup"]
    G --> H["user/register 设置密码"]
    H --> I["email-otp/send 发送注册验证码"]
    I --> J["wait_for_message() 轮询邮箱"]
    J --> K["提取 6 位注册 OTP"]
    K --> L["email-otp/validate 校验注册 OTP"]
    L --> M["create_account 提交姓名和生日"]
    M --> N["新建第二个 Session s2"]
    N --> O["generate_oauth_url() 初始化登录 OAuth"]
    O --> P["再次获取 oai-did"]
    P --> Q["authorize/continue + screen_hint=login"]
    Q --> R["password/verify 校验密码"]
    R --> S["访问 email-verification 触发登录验证码"]
    S --> T["读取收件箱并排除旧 OTP"]
    T --> U["提取登录 OTP"]
    U --> V["email-otp/validate 校验登录 OTP"]
    V --> W["访问 continue_url"]
    W --> X["解析 Cookie 中的 workspace"]
    X --> Y["workspace/select"]
    Y --> Z{"是否出现 organization_select"}
    Z -- "是" --> ZA["organization/select"]
    Z -- "否" --> ZB["直接继续"]
    ZA --> ZC["跟踪重定向"]
    ZB --> ZC
    ZC --> ZD["捕获 localhost callback URL"]
    ZD --> ZE["submit_callback_url()"]
    ZE --> ZF["交换 token 并返回账号 JSON"]
```

---

## 4. OAuth 换 token 流程

```mermaid
flowchart TD
    A["submit_callback_url(callback_url, state, code_verifier)"] --> B["_parse_callback_url()"]
    B --> C{"是否带 error"}
    C -- "是" --> D["抛出 OAuth 错误"]
    C -- "否" --> E["校验 code / state"]
    E --> F["请求 TOKEN_URL"]
    F --> G["拿到 access_token / refresh_token / id_token"]
    G --> H["_jwt_claims_no_verify(id_token)"]
    H --> I["提取 email / account_id"]
    I --> J["组装账号 JSON 字符串"]
```

---

## 5. 面板服务接入后的流程

```mermaid
flowchart TD
    A["codex_dashboard.py 定时检测"] --> B["CPAClient.count_healthy_accounts()"]
    B --> C{"CPA 数量是否低于目标"}
    C -- "否" --> D["停止注册或保持空闲"]
    C -- "是" --> E["启动注册 worker"]
    E --> F["调用 register.run(...)"]
    F --> G["拿到单账号 JSON"]
    G --> H["UpstashRedisClient.store_account()"]
    H --> I["CPAClient.upload_account()"]
    I --> J["更新统计和日志"]
```

---

## 6. 关键对象关系

```mermaid
flowchart LR
    A["OAuthStart"] --> B["auth_url"]
    A --> C["state"]
    A --> D["code_verifier"]
    A --> E["redirect_uri"]

    F["邮箱 Provider"] --> G["address"]
    F --> H["wait_for_message()"]

    I["run() 返回值"] --> J["单账号 JSON 字符串"]
    J --> K["accounts.json"]
    J --> L["Redis / CPA"]
```

---

## 7. 最重要的调用链

```text
__main__
  -> check_ip()
  -> run_and_save()
  -> run()
  -> get_email()
  -> generate_oauth_url()
  -> _get_sentinel()
  -> 注册 OTP 验证
  -> 登录 OTP 验证
  -> workspace / organization 选择
  -> submit_callback_url()
  -> accounts.json
```

---

## 8. 建议阅读顺序

1. [`run()`](/Users/hyq/Downloads/0321/register.py)
   先看主流程。

2. [`submit_callback_url()`](/Users/hyq/Downloads/0321/register.py)
   再看 OAuth token 交换。

3. [`check_ip()`](/Users/hyq/Downloads/0321/register.py)
   然后看代理预检查。

4. [`get_email()`](/Users/hyq/Downloads/0321/email_providers.py)
   最后看邮箱抽象层。
