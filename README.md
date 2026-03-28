# Codex Dashboard

本项目用于批量注册 Codex 账号，并把账号同步到 CPA 与 Upstash Redis，同时提供一个本地控制台页面查看状态、配置参数和实时日志。

## 主要能力

- 自动注册 OpenAI Codex 账号
- 支持 `TempMail.lol`、`DuckMail`、`YYDS Mail`
- 注册成功后自动上传到 CPA
- 同步保存账号到 Upstash Redis
- 按目标数量自动补量
- 定时清理 Redis 中已过期的 token
- 提供 FastAPI 控制台页面

## 项目结构

- [`codex_dashboard.py`](./codex_dashboard.py): FastAPI 服务、定时检测、Redis 清理、CPA 上传
- [`register.py`](./register.py): 注册主流程
- [`email_providers.py`](./email_providers.py): 邮箱 provider 适配层
- [`upload_to_cliproxyapi.py`](./upload_to_cliproxyapi.py): 把本地 `accounts.json` 补传到 CPA
- [`web/`](./web): 前端页面
- [`service_config.example.json`](./service_config.example.json): 配置模板

## 启动

```bash
uv run codex_dashboard.py
```

默认启动后访问：

```text
http://127.0.0.1:8080
```

## 配置

首次使用时：

1. 复制 [`service_config.example.json`](./service_config.example.json) 为 `service_config.json`
2. 填入 CPA、Upstash、邮箱 provider 等配置
3. 启动服务并在 `/config` 页面调整参数

## 安全说明

以下文件已被 `.gitignore` 排除，不会提交到仓库：

- `service_config.json`
- `accounts.json`
- `cliproxyapi_auths/`
- 本地虚拟环境与缓存目录

如果你要公开上传仓库，建议只提交模板配置和源码，不要提交实际账号数据与密钥。
