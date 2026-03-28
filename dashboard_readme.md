# Codex Control Panel 使用说明

## 1. 这次新增了什么

这次增加了一个本地控制台服务：

1. 后端服务：[`codex_dashboard.py`](/Users/hyq/Downloads/0321/codex_dashboard.py)
2. 默认配置：[`service_config.json`](/Users/hyq/Downloads/0321/service_config.json)
3. 前端页面：
   [`index.html`](/Users/hyq/Downloads/0321/web/index.html)
   [`styles.css`](/Users/hyq/Downloads/0321/web/styles.css)
   [`app.js`](/Users/hyq/Downloads/0321/web/app.js)

## 2. 它现在支持的能力

### 账号成功后自动处理

每次注册成功后，服务会：

1. 生成单独的账号文件名
2. 把账号 JSON 作为独立 value 存到 Upstash Redis
3. 把同一份账号 JSON 上传到 CPA

Redis 里会按这种形式保存：

1. `codex:account:<filename>`：单个账号 JSON
2. `codex:accounts`：账号文件名集合

其中前缀 `codex` 可以在配置里改。

### 自动补量

服务会按配置周期检测 CPA 当前数量。

如果：

1. 目标数量是 `1000`
2. 当前 CPA 可用数量是 `999`

那么会自动启动注册流程补量。  
当达到目标数量后，当前批次会自然收敛并停止继续补。

### 控制台页面

页面分为两部分：

1. 统计面板
2. 配置页面

统计面板可以看：

1. CPA 数量
2. Redis 数量
3. 目标数量
4. 当前注册状态
5. 成功/失败统计
6. 最近日志

配置页面可以改：

1. 目标个数
2. 检测间隔
3. 代理地址
4. 并发线程数
5. 注册邮箱提供方
6. CPA 地址和管理密钥
7. Upstash 地址和 Token
8. 是否启用自动补量

## 3. 当前关于“注册邮箱”的实现说明

这里有一个重要说明：

当前注册逻辑已经支持在 [`register.py`](/Users/hyq/Downloads/0321/register.py) 里按 provider 切换邮箱服务。  
页面当前支持：

1. `TempMail.lol`
2. `DuckMail`
3. `YYDS Mail`

其中：

1. `DuckMail` 按公开 API 直接接入
2. `YYDS Mail` 当前按 Mail.tm / DuckMail 兼容 API 方式接入，需要你填写它的 `API Base URL`

如果你的 YYDS Mail 接口结构和这个兼容模型不一致，我们可以再按它的真实文档单独适配。

## 4. 运行方式

建议使用你现在已经在用的 `uv` 环境运行：

```bash
uv run codex_dashboard
```

启动后访问：

```text
http://127.0.0.1:8080
```

## 5. 第一次需要填的配置

至少需要填这几项：

1. `CPA 地址`
2. `CPA 管理密钥`
3. `Upstash REST 地址`
4. `Upstash Token`

建议一起确认：

1. `代理地址`
2. `目标个数`
3. `检测间隔`
4. `并发线程数`

## 6. 我建议你先这样试

第一轮建议保守一点：

1. 目标数量先设成 `5`
2. 自动补量先关闭
3. 先点“立即检测”
4. 再点“手动补量”
5. 看 CPA 和 Redis 是否都成功增加

确认链路全通之后，再把目标调到正式值并打开自动补量。
