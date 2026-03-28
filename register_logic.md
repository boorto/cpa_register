# register.py 逻辑梳理

## 1. 现在这份脚本在做什么

`register.py` 现在只负责一件核心事情：

1. 自动注册 OpenAI Codex 账号
2. 完成登录与 OAuth 换 token
3. 把单个账号配置保存为 JSON

它已经不再生成任何旧版导入文件。

如果你是从面板服务 [`codex_dashboard.py`](/Users/hyq/Downloads/0321/codex_dashboard.py) 调用它，那么流程会变成：

1. `register.py` 负责产出单个账号 JSON
2. `codex_dashboard.py` 负责把这个账号保存到 Upstash Redis
3. `codex_dashboard.py` 负责把这个账号上传到 CPA

也就是说，`register.py` 是“注册器”，不是“上传器”。

---

## 2. 整体执行流程

### 2.1 独立运行 `register.py`

`__main__` 的主流程是：

1. 设置代理 `PROXY_URL`
2. 设置输出文件 `OUTPUT_FILE`
3. 调用 `check_ip()` 检查代理出口
4. 创建线程池和并发控制对象
5. 每个线程循环执行 `run_and_save()`
6. 每次注册成功后，把返回的账号 JSON 追加写入 `accounts.json`

### 2.2 面板服务调用 `register.py`

当 [`codex_dashboard.py`](/Users/hyq/Downloads/0321/codex_dashboard.py) 调用 `run()` 时：

1. 先判断 CPA 数量是否低于目标值
2. 不足时触发注册 worker
3. 每个 worker 调用 `run(...)`
4. `run(...)` 返回账号 JSON 字符串
5. 面板把它解析成对象
6. 保存到 Upstash Redis
7. 上传到 CPA

---

## 3. 主链路怎么记

可以把主流程记成下面这条线：

```text
check_ip()
  -> run()
  -> get_email()
  -> generate_oauth_url()
  -> _get_sentinel()
  -> 注册 OTP 验证
  -> 登录 OTP 验证
  -> workspace / organization 选择
  -> submit_callback_url()
  -> 返回账号 JSON
  -> 写入 accounts.json 或交给面板上传
```

---

## 4. 每个方法的作用

下面只保留当前真实存在的方法说明。

### 4.1 密码生成

#### `get_password()`

作用：
生成注册 OpenAI 账号时使用的密码。

逻辑：

1. 随机生成 10 位字母数字
2. 固定追加 `Aa1@!`

结果：
保证密码同时包含大小写、数字和特殊字符。

---

### 4.2 OAuth 工具方法

#### `_b64url_no_pad(raw)`

作用：
把字节串转成去掉 `=` 的 Base64URL 字符串。

用途：
给 PKCE 参数编码。

#### `_sha256_b64url_no_pad(s)`

作用：
先做 SHA-256，再做无填充 Base64URL 编码。

用途：
生成 PKCE 的 `code_challenge`。

#### `_random_state(nbytes=16)`

作用：
生成 OAuth `state` 参数。

用途：
防止回调被串改。

#### `_pkce_verifier()`

作用：
生成 OAuth PKCE 所需的 `code_verifier`。

#### `_parse_callback_url(callback_url)`

作用：
从 OAuth 回调地址中统一提取：

1. `code`
2. `state`
3. `error`
4. `error_description`

特点：

1. 支持完整 URL
2. 支持只传 query
3. 支持 fragment 参数

#### `_jwt_claims_no_verify(id_token)`

作用：
只解析 JWT payload，不校验签名。

用途：
本地提取邮箱、账号 ID 等字段。

#### `_to_int(v)`

作用：
把值安全转成整数。

失败时：
返回 `0`。

#### `_post_form(url, data, timeout=30)`

作用：
用标准库发起 `application/x-www-form-urlencoded` POST 请求。

用途：
向 OAuth token 接口换取 token。

---

### 4.3 OAuth 上下文对象

#### `class OAuthStart`

作用：
保存一次 OAuth 初始化阶段的关键上下文。

字段：

1. `auth_url`：授权地址
2. `state`：回调校验值
3. `code_verifier`：PKCE 校验参数
4. `redirect_uri`：回调地址

#### `generate_oauth_url(redirect_uri=..., scope=...)`

作用：
生成一套完整的 OAuth 授权参数，并返回 `OAuthStart`。

输出内容：

1. 可访问的授权地址
2. 当前请求对应的 `state`
3. 当前请求对应的 `code_verifier`

#### `submit_callback_url(callback_url, expected_state, code_verifier, redirect_uri=..., session=None)`

作用：
把浏览器回调地址里的授权码换成真正的账号凭证。

做的事情：

1. 解析 callback URL
2. 校验是否有 OAuth 错误
3. 校验 `code` 和 `state`
4. 请求 token 接口
5. 读取 `access_token`、`refresh_token`、`id_token`
6. 从 `id_token` 中提取 `email`、`account_id`
7. 组装成最终账号 JSON 字符串

它是整条流程里“真正拿到账号凭证”的出口。

---

### 4.4 注册与登录主流程

#### `_get_sentinel(s, did)`

作用：
向 OpenAI Sentinel 服务申请风控 token。

用途：
注册、登录某些关键接口必须带这个 token，否则会失败。

#### `check_ip(proxy)`

作用：
检查代理出口 IP 和地区。

逻辑：

1. 通过 Cloudflare trace 查看当前出口
2. 打印 `Location` 和 `IP`
3. 如果地区是 `CN`、`HK`、`RU`，直接抛异常
4. 网络抖动时最多重试 3 次

#### `run(proxy, email_provider="tempmail_lol", email_provider_config=None)`

作用：
完成一次完整的账号注册、登录和 token 交换流程。

这是脚本最核心的方法。

主要步骤：

1. 创建带代理的浏览器会话
2. 调用 `get_email()` 生成邮箱和收件箱对象
3. 初始化 OAuth，获取 `oai-did`
4. 调用 `_get_sentinel()` 申请 sentinel token
5. 发起注册预提交
6. 设置密码
7. 发送注册 OTP
8. 轮询邮箱读取注册验证码
9. 验证注册 OTP
10. 提交姓名和生日创建账号
11. 新建第二个会话走登录流程
12. 再次触发并验证登录 OTP
13. 读取 workspace 信息
14. 必要时选择 organization
15. 手动跟踪重定向拿到 callback URL
16. 调用 `submit_callback_url()` 换取 token
17. 返回账号 JSON 字符串

返回值：

1. 成功时返回 JSON 字符串
2. 失败时返回错误提示字符串

---

## 5. 运行入口里的并发逻辑

### `CONCURRENT_WORKERS`

作用：
定义默认并发线程数。

当前默认值：
`3`

### `run_and_save()`

作用：
线程池中的单个 worker 循环执行的函数。

逻辑：

1. 调用 `run(PROXY_URL)` 发起注册
2. 如果返回的是 JSON：
   - 成功计数加一
   - 追加写入 `accounts.json`
3. 如果失败：
   - 打印失败原因
4. 每轮结束后休眠，避免频率太高

注意：
这里现在只写 `accounts.json`，不再生成其它转换文件。

---

## 6. 输出数据长什么样

成功注册后，每个账号会被保存成一个 JSON 对象，典型字段包括：

1. `id_token`
2. `access_token`
3. `refresh_token`
4. `account_id`
5. `last_refresh`
6. `email`
7. `type`
8. `expired`

独立运行 `register.py` 时，这些对象会以“逐行追加 JSON”的形式写入 [`accounts.json`](/Users/hyq/Downloads/0321/accounts.json)。

这种文件不是标准 JSON 数组，而是“多个 JSON 对象直接串接”。

---

## 7. 方法之间的关系

```text
run()
  -> get_email()
  -> generate_oauth_url()
  -> _get_sentinel()
  -> submit_callback_url()
       -> _parse_callback_url()
       -> _post_form() / session.post()
       -> _jwt_claims_no_verify()
```

---

## 8. 你最值得优先看的几个方法

如果你准备继续改这个项目，优先看这几个：

1. [`run()`](/Users/hyq/Downloads/0321/register.py)
   核心注册和登录流程都在这里。

2. [`submit_callback_url()`](/Users/hyq/Downloads/0321/register.py)
   负责把 OAuth 回调换成 token。

3. [`check_ip()`](/Users/hyq/Downloads/0321/register.py)
   负责代理预检查。

4. [`get_email()`](/Users/hyq/Downloads/0321/email_providers.py)
   负责按不同邮箱服务商创建邮箱对象。

---

## 9. 一句话总结

这份脚本现在的职责可以概括为：

“自动完成 OpenAI Codex 账号注册与双邮箱验证码验证，最终换出 OAuth 凭证，并把单个账号结果交给本地文件或上层面板服务处理。”
