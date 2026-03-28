import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

from curl_cffi import requests as curl_requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
import uvicorn

from register import check_ip, run


BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "service_config.json"
WEB_DIR = BASE_DIR / "web"


class ConsoleMirror:
    def __init__(self, sink, original):
        self.sink = sink
        self.original = original
        self.buffer = ""
        self.lock = threading.Lock()

    @property
    def encoding(self) -> str:
        return getattr(self.original, "encoding", "utf-8")

    def write(self, data: str) -> int:
        text = str(data or "")
        if not text:
            return 0
        self.original.write(text)
        self.original.flush()
        with self.lock:
            self.buffer += text
            while "\n" in self.buffer:
                line, self.buffer = self.buffer.split("\n", 1)
                line = line.rstrip("\r")
                if line.strip():
                    self.sink(line)
        return len(text)

    def flush(self) -> None:
        self.original.flush()

    def isatty(self) -> bool:
        isatty = getattr(self.original, "isatty", None)
        if callable(isatty):
            return bool(isatty())
        return False


@dataclass
class ServiceConfig:
    target_count: int = 1000
    check_interval_seconds: int = 3600
    redis_cleanup_interval_seconds: int = 3600
    proxy_url: str = "http://127.0.0.1:7890"
    concurrent_workers: int = 3
    automation_enabled: bool = False
    registration_provider: str = "tempmail_lol"
    registration_email_note: str = "支持 TempMail.lol、DuckMail、YYDS Mail。"
    duckmail_api_key: str = ""
    duckmail_preferred_domain: str = ""
    duckmail_expires_in: int = 3600
    yyds_base_url: str = ""
    yyds_api_key: str = ""
    yyds_preferred_domain: str = ""
    yyds_expires_in: int = 3600
    cpa_base_url: str = ""
    cpa_management_key: str = ""
    cpa_verify_tls: bool = True
    upstash_rest_url: str = ""
    upstash_rest_token: str = ""
    upstash_key_prefix: str = "codex"


@dataclass
class RuntimeState:
    current_cpa_count: int = 0
    current_redis_count: int = 0
    target_count: int = 1000
    automation_enabled: bool = False
    registration_running: bool = False
    slot_reservations: int = 0
    total_registered_success: int = 0
    total_registered_failed: int = 0
    total_uploaded_success: int = 0
    total_redis_saved: int = 0
    last_check_at: Optional[str] = None
    next_check_at: Optional[str] = None
    last_redis_cleanup_at: Optional[str] = None
    next_redis_cleanup_at: Optional[str] = None
    last_registration_at: Optional[str] = None
    last_error: str = ""
    total_redis_cleaned: int = 0


class ConfigPayload(BaseModel):
    target_count: int = Field(default=1000, ge=1)
    check_interval_seconds: int = Field(default=3600, ge=60)
    redis_cleanup_interval_seconds: int = Field(default=3600, ge=0)
    proxy_url: str = "http://127.0.0.1:7890"
    concurrent_workers: int = Field(default=3, ge=1, le=10)
    automation_enabled: bool = False
    registration_provider: str = "tempmail_lol"
    registration_email_note: str = "支持 TempMail.lol、DuckMail、YYDS Mail。"
    duckmail_api_key: str = ""
    duckmail_preferred_domain: str = ""
    duckmail_expires_in: int = Field(default=3600, ge=0)
    yyds_base_url: str = ""
    yyds_api_key: str = ""
    yyds_preferred_domain: str = ""
    yyds_expires_in: int = Field(default=3600, ge=0)
    cpa_base_url: str = ""
    cpa_management_key: str = ""
    cpa_verify_tls: bool = True
    upstash_rest_url: str = ""
    upstash_rest_token: str = ""
    upstash_key_prefix: str = "codex"


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _env_str(name: str, default: str) -> str:
    raw = os.getenv(name)
    if raw is None:
        return default
    return str(raw)


def payload_to_dict(payload: ConfigPayload) -> Dict[str, Any]:
    if hasattr(payload, "model_dump"):
        return payload.model_dump()
    return payload.dict()


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def parse_iso_timestamp(value: Any) -> Optional[int]:
    text = str(value or "").strip()
    if not text:
        return None


def apply_env_overrides(config: ServiceConfig) -> ServiceConfig:
    return ServiceConfig(
        target_count=_env_int("TARGET_COUNT", config.target_count),
        check_interval_seconds=_env_int("CHECK_INTERVAL_SECONDS", config.check_interval_seconds),
        redis_cleanup_interval_seconds=_env_int("REDIS_CLEANUP_INTERVAL_SECONDS", config.redis_cleanup_interval_seconds),
        proxy_url=_env_str("PROXY_URL", config.proxy_url),
        concurrent_workers=_env_int("CONCURRENT_WORKERS", config.concurrent_workers),
        automation_enabled=_env_bool("AUTOMATION_ENABLED", config.automation_enabled),
        registration_provider=_env_str("REGISTRATION_PROVIDER", config.registration_provider),
        registration_email_note=_env_str("REGISTRATION_EMAIL_NOTE", config.registration_email_note),
        duckmail_api_key=_env_str("DUCKMAIL_API_KEY", config.duckmail_api_key),
        duckmail_preferred_domain=_env_str("DUCKMAIL_PREFERRED_DOMAIN", config.duckmail_preferred_domain),
        duckmail_expires_in=_env_int("DUCKMAIL_EXPIRES_IN", config.duckmail_expires_in),
        yyds_base_url=_env_str("YYDS_BASE_URL", config.yyds_base_url),
        yyds_api_key=_env_str("YYDS_API_KEY", config.yyds_api_key),
        yyds_preferred_domain=_env_str("YYDS_PREFERRED_DOMAIN", config.yyds_preferred_domain),
        yyds_expires_in=_env_int("YYDS_EXPIRES_IN", config.yyds_expires_in),
        cpa_base_url=_env_str("CPA_BASE_URL", config.cpa_base_url),
        cpa_management_key=_env_str("CPA_MANAGEMENT_KEY", config.cpa_management_key),
        cpa_verify_tls=_env_bool("CPA_VERIFY_TLS", config.cpa_verify_tls),
        upstash_rest_url=_env_str("UPSTASH_REST_URL", config.upstash_rest_url),
        upstash_rest_token=_env_str("UPSTASH_REST_TOKEN", config.upstash_rest_token),
        upstash_key_prefix=_env_str("UPSTASH_KEY_PREFIX", config.upstash_key_prefix),
    )
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        return None


def build_account_filename(account: Dict[str, Any]) -> str:
    email = str(account.get("email", "")).strip()
    account_id = str(account.get("account_id", "")).strip()
    stem = email or account_id or "account"
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in stem).strip(".-")
    safe = safe or "account"
    return "codex-{0}-{1}-{2}.json".format(
        int(time.time() * 1000),
        threading.get_ident(),
        safe,
    )


class UpstashRedisClient:
    def __init__(self, config: ServiceConfig):
        self.config = config

    def enabled(self) -> bool:
        return bool(self.config.upstash_rest_url and self.config.upstash_rest_token)

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": "Bearer {0}".format(self.config.upstash_rest_token),
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _request_json(self, method: str, path: str, payload: Optional[Any] = None) -> Any:
        url = self.config.upstash_rest_url.rstrip("/") + path
        data = None
        headers = self._headers()
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            raise RuntimeError("Upstash 请求失败: {0}: {1}".format(exc.code, raw)) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError("Upstash 连接失败: {0}".format(exc)) from exc

        try:
            payload_obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError("Upstash 返回的不是 JSON: {0}".format(raw[:300])) from exc

        if isinstance(payload_obj, dict) and payload_obj.get("error"):
            raise RuntimeError("Upstash 返回错误: {0}".format(payload_obj["error"]))
        return payload_obj

    def store_account(self, account: Dict[str, Any], file_name: str) -> None:
        if not self.enabled():
            return

        prefix = self.config.upstash_key_prefix.strip() or "codex"
        account_key = "{0}:account:{1}".format(prefix, file_name)
        index_key = "{0}:accounts".format(prefix)
        payload = json.dumps(account, ensure_ascii=False)
        commands = [
            ["SET", account_key, payload],
            ["SADD", index_key, file_name],
        ]
        result = self._request_json("POST", "/pipeline", commands)
        if not isinstance(result, list):
            raise RuntimeError("Upstash pipeline 返回格式异常")

    def count_accounts(self) -> int:
        if not self.enabled():
            return 0
        prefix = self.config.upstash_key_prefix.strip() or "codex"
        result = self._request_json("GET", "/scard/{0}".format(urllib.parse.quote("{0}:accounts".format(prefix), safe="")))
        return int((result or {}).get("result") or 0)

    def _account_key(self, file_name: str) -> str:
        prefix = self.config.upstash_key_prefix.strip() or "codex"
        return "{0}:account:{1}".format(prefix, file_name)

    def _index_key(self) -> str:
        prefix = self.config.upstash_key_prefix.strip() or "codex"
        return "{0}:accounts".format(prefix)

    def list_account_names(self) -> List[str]:
        if not self.enabled():
            return []
        result = self._request_json("GET", "/smembers/{0}".format(urllib.parse.quote(self._index_key(), safe="")))
        members = (result or {}).get("result") or []
        return [str(item).strip() for item in members if str(item).strip()]

    def cleanup_expired_accounts(self, now_ts: Optional[int] = None) -> int:
        if not self.enabled():
            return 0

        names = self.list_account_names()
        if not names:
            return 0

        now_ts = int(now_ts or time.time())
        fetch_commands = [["GET", self._account_key(name)] for name in names]
        fetch_results = self._request_json("POST", "/pipeline", fetch_commands)
        if not isinstance(fetch_results, list):
            raise RuntimeError("Upstash 读取账号列表返回格式异常")

        expired_names: List[str] = []
        missing_names: List[str] = []

        for name, result in zip(names, fetch_results):
            raw_value = None
            if isinstance(result, dict):
                raw_value = result.get("result")
            if not raw_value:
                missing_names.append(name)
                continue
            try:
                account = json.loads(raw_value)
            except json.JSONDecodeError:
                continue
            expired_ts = parse_iso_timestamp(account.get("expired"))
            if expired_ts is not None and expired_ts <= now_ts:
                expired_names.append(name)

        removable_names = expired_names + missing_names
        if not removable_names:
            return 0

        cleanup_commands: List[List[str]] = []
        for name in removable_names:
            cleanup_commands.append(["DEL", self._account_key(name)])
            cleanup_commands.append(["SREM", self._index_key(), name])

        cleanup_results = self._request_json("POST", "/pipeline", cleanup_commands)
        if not isinstance(cleanup_results, list):
            raise RuntimeError("Upstash 清理过期账号返回格式异常")
        return len(removable_names)


class CPAClient:
    def __init__(self, config: ServiceConfig):
        self.config = config

    def enabled(self) -> bool:
        return bool(self.config.cpa_base_url and self.config.cpa_management_key)

    def _session(self) -> curl_requests.Session:
        session = curl_requests.Session(impersonate="chrome")
        session.headers.update(
            {
                "Authorization": "Bearer {0}".format(self.config.cpa_management_key),
                "Accept": "application/json",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Cache-Control": "no-cache",
                "Pragma": "no-cache",
                "Referer": "{0}/management.html".format(self.config.cpa_base_url.rstrip("/")),
            }
        )
        return session

    def list_auth_files(self) -> List[Dict[str, Any]]:
        if not self.enabled():
            return []

        url = "{0}/v0/management/auth-files".format(self.config.cpa_base_url.rstrip("/"))
        session = self._session()
        resp = session.get(url, timeout=30, verify=self.config.cpa_verify_tls)
        if resp.status_code != 200:
            raise RuntimeError("CPA 获取 auth-files 失败: {0}: {1}".format(resp.status_code, resp.text[:300]))
        payload = resp.json()
        return list(payload.get("files", []))

    def count_healthy_accounts(self) -> int:
        files = self.list_auth_files()
        healthy = []
        for item in files:
            if item.get("runtime_only") is True:
                continue
            if item.get("disabled") is True:
                continue
            if item.get("unavailable") is True:
                continue
            status = str(item.get("status", "")).lower()
            if status in ("ready", "active", ""):
                healthy.append(item)
        return len(healthy)

    def upload_account(self, account: Dict[str, Any], file_name: str) -> None:
        if not self.enabled():
            raise RuntimeError("CPA 配置未完成")

        url = "{0}/v0/management/auth-files?name={1}".format(
            self.config.cpa_base_url.rstrip("/"),
            urllib.parse.quote(file_name),
        )
        payload = json.dumps(account, ensure_ascii=False, indent=2).encode("utf-8")
        session = self._session()
        resp = session.post(
            url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Origin": self.config.cpa_base_url.rstrip("/"),
            },
            timeout=30,
            verify=self.config.cpa_verify_tls,
        )
        if resp.status_code == 200:
            return

        resp2 = session.post(
            url,
            files={"file": (file_name, payload, "application/json")},
            headers={"Origin": self.config.cpa_base_url.rstrip("/")},
            timeout=30,
            verify=self.config.cpa_verify_tls,
        )
        if resp2.status_code != 200:
            raise RuntimeError(
                "CPA 上传失败: raw={0} {1} | multipart={2} {3}".format(
                    resp.status_code,
                    resp.text[:200],
                    resp2.status_code,
                    resp2.text[:200],
                )
            )


class ServiceManager:
    def __init__(self, config_path: Path):
        self.config_path = config_path
        self.config_lock = threading.Lock()
        self.state_lock = threading.Lock()
        self.log_lock = threading.Lock()
        self.console_logs: Deque[Dict[str, str]] = deque(maxlen=400)
        self.event_logs: Deque[Dict[str, str]] = deque(maxlen=200)
        self.stop_event = threading.Event()
        self.check_now_event = threading.Event()
        self.redis_cleanup_event = threading.Event()
        self.registration_stop_event = threading.Event()
        self.registration_thread: Optional[threading.Thread] = None
        self.monitor_thread: Optional[threading.Thread] = None
        self.redis_cleanup_thread: Optional[threading.Thread] = None
        self.original_stdout = sys.stdout
        self.original_stderr = sys.stderr
        self._install_console_capture()
        self.config = self._load_config()
        self.state = RuntimeState(
            target_count=self.config.target_count,
            automation_enabled=self.config.automation_enabled,
            next_check_at=self._future_iso(self.config.check_interval_seconds),
            next_redis_cleanup_at=self._future_iso(self.config.redis_cleanup_interval_seconds),
        )
        self._log("服务初始化完成")

    def _future_iso(self, delta_seconds: int) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + delta_seconds))

    def _email_provider_options(self, config: ServiceConfig) -> Dict[str, Any]:
        provider = (config.registration_provider or "tempmail_lol").strip().lower()
        if provider == "duckmail":
            return {
                "api_key": config.duckmail_api_key,
                "preferred_domain": config.duckmail_preferred_domain,
                "expires_in": config.duckmail_expires_in,
            }
        if provider in ("yyds_mail", "yydsmail", "yyds"):
            return {
                "base_url": config.yyds_base_url,
                "api_key": config.yyds_api_key,
                "preferred_domain": config.yyds_preferred_domain,
                "expires_in": config.yyds_expires_in,
            }
        return {}

    def _install_console_capture(self) -> None:
        if not isinstance(sys.stdout, ConsoleMirror):
            sys.stdout = ConsoleMirror(self._append_console_log, sys.stdout)
        if not isinstance(sys.stderr, ConsoleMirror):
            sys.stderr = ConsoleMirror(self._append_console_log, sys.stderr)

    def _append_console_log(self, message: str) -> None:
        with self.log_lock:
            self.console_logs.append({"time": now_iso(), "message": message})

    def _log(self, message: str) -> None:
        with self.log_lock:
            self.event_logs.appendleft({"time": now_iso(), "message": message})

    def _load_config(self) -> ServiceConfig:
        if not self.config_path.exists():
            config = ServiceConfig()
            self._save_config(config)
            return apply_env_overrides(config)
        raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        return apply_env_overrides(ServiceConfig(**raw))

    def _save_config(self, config: ServiceConfig) -> None:
        self.config_path.write_text(
            json.dumps(asdict(config), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def get_config(self) -> Dict[str, Any]:
        with self.config_lock:
            return asdict(self.config)

    def update_config(self, payload: ConfigPayload) -> Dict[str, Any]:
        with self.config_lock:
            self.config = ServiceConfig(**payload_to_dict(payload))
            self._save_config(self.config)

        with self.state_lock:
            self.state.target_count = self.config.target_count
            self.state.automation_enabled = self.config.automation_enabled
            self.state.next_check_at = self._future_iso(self.config.check_interval_seconds)
            if self.config.redis_cleanup_interval_seconds > 0:
                self.state.next_redis_cleanup_at = self._future_iso(self.config.redis_cleanup_interval_seconds)
            else:
                self.state.next_redis_cleanup_at = None

        self._log("配置已更新")
        if self.config.automation_enabled:
            self.check_now_event.set()
        self.redis_cleanup_event.set()
        return asdict(self.config)

    def get_state(self) -> Dict[str, Any]:
        with self.state_lock:
            state_data = asdict(self.state)
        with self.log_lock:
            logs = list(self.console_logs)
        return {"state": state_data, "logs": logs}

    def clear_logs(self) -> None:
        with self.log_lock:
            self.console_logs.clear()
            self.event_logs.clear()
        self._log("日志已清空")

    def start(self) -> None:
        if self.monitor_thread and self.monitor_thread.is_alive():
            return
        self.monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True, name="codex-monitor")
        self.monitor_thread.start()
        self.redis_cleanup_thread = threading.Thread(
            target=self._redis_cleanup_loop,
            daemon=True,
            name="codex-redis-cleanup",
        )
        self.redis_cleanup_thread.start()
        self._log("后台监控线程已启动")
        self.check_now_event.set()
        self.redis_cleanup_event.set()

    def shutdown(self) -> None:
        self.stop_event.set()
        self.registration_stop_event.set()
        self.check_now_event.set()
        self.redis_cleanup_event.set()
        if self.monitor_thread:
            self.monitor_thread.join(timeout=2)
        if self.redis_cleanup_thread:
            self.redis_cleanup_thread.join(timeout=2)
        if self.registration_thread:
            self.registration_thread.join(timeout=2)

    def trigger_check(self) -> None:
        self.check_now_event.set()
        self._log("已触发立即检测")

    def stop_registration(self) -> None:
        self.registration_stop_event.set()
        self._log("已请求停止注册任务")

    def start_registration_if_needed(self, reason: str) -> Dict[str, Any]:
        with self.config_lock:
            config = self.config

        cpa_client = CPAClient(config)
        if not cpa_client.enabled():
            message = "已阻止启动注册：CPA 配置未完成"
            with self.state_lock:
                self.state.last_error = "CPA 配置未完成"
            self._log(message)
            return {"started": False, "reason": message}

        try:
            self._refresh_counts()
        except Exception as exc:
            with self.state_lock:
                self.state.last_error = str(exc)
            message = "已阻止启动注册：启动前检测失败 - {0}".format(exc)
            self._log(message)
            return {"started": False, "reason": message}

        with self.state_lock:
            if self.state.registration_running:
                return {"started": False, "reason": "注册任务已在运行中"}
            if self.state.current_cpa_count >= self.state.target_count:
                message = "已阻止启动注册：CPA 数量已满足目标 ({0}/{1})".format(
                    self.state.current_cpa_count,
                    self.state.target_count,
                )
                self._log(message)
                return {"started": False, "reason": message}
            self.state.registration_running = True
            self.state.last_error = ""
        self.registration_stop_event.clear()
        self.registration_thread = threading.Thread(
            target=self._registration_loop,
            args=(reason,),
            daemon=True,
            name="codex-registration",
        )
        self.registration_thread.start()
        self._log("注册任务已启动: {0}".format(reason))
        return {"started": True, "reason": reason}

    def _refresh_counts(self) -> None:
        with self.config_lock:
            config = self.config
        cpa_client = CPAClient(config)
        redis_client = UpstashRedisClient(config)

        cpa_count = 0
        redis_count = 0
        if cpa_client.enabled():
            cpa_count = cpa_client.count_healthy_accounts()
        if redis_client.enabled():
            redis_count = redis_client.count_accounts()

        with self.state_lock:
            self.state.current_cpa_count = cpa_count
            self.state.current_redis_count = redis_count
            self.state.target_count = config.target_count
            self.state.automation_enabled = config.automation_enabled
            self.state.last_check_at = now_iso()
            self.state.next_check_at = self._future_iso(config.check_interval_seconds)
        self._log("检测完成，CPA={0}，Redis={1}，目标={2}".format(cpa_count, redis_count, config.target_count))

    def _monitor_loop(self) -> None:
        while not self.stop_event.is_set():
            with self.config_lock:
                config = self.config

            triggered = self.check_now_event.wait(timeout=max(config.check_interval_seconds, 1))
            self.check_now_event.clear()

            with self.config_lock:
                config = self.config

            if not config.automation_enabled and not triggered:
                with self.state_lock:
                    self.state.next_check_at = self._future_iso(config.check_interval_seconds)
                continue

            try:
                self._refresh_counts()
                with self.state_lock:
                    cpa_count = self.state.current_cpa_count
                    target = self.state.target_count
                if cpa_count < target:
                    self.start_registration_if_needed("CPA 数量不足，准备补量")
            except Exception as exc:
                with self.state_lock:
                    self.state.last_error = str(exc)
                    self.state.last_check_at = now_iso()
                    self.state.next_check_at = self._future_iso(config.check_interval_seconds)
                self._log("检测失败: {0}".format(exc))

    def _redis_cleanup_loop(self) -> None:
        while not self.stop_event.is_set():
            with self.config_lock:
                config = self.config
                interval = config.redis_cleanup_interval_seconds

            if interval <= 0:
                with self.state_lock:
                    self.state.next_redis_cleanup_at = None
                triggered = self.redis_cleanup_event.wait(timeout=60)
                self.redis_cleanup_event.clear()
                if triggered:
                    continue
                continue

            triggered = self.redis_cleanup_event.wait(timeout=max(interval, 1))
            self.redis_cleanup_event.clear()
            if self.stop_event.is_set():
                break

            with self.config_lock:
                config = self.config
                interval = config.redis_cleanup_interval_seconds

            if interval <= 0:
                with self.state_lock:
                    self.state.next_redis_cleanup_at = None
                continue

            try:
                redis_client = UpstashRedisClient(config)
                removed_count = 0
                current_count = 0
                if redis_client.enabled():
                    removed_count = redis_client.cleanup_expired_accounts()
                    current_count = redis_client.count_accounts()
                with self.state_lock:
                    self.state.current_redis_count = current_count
                    self.state.last_redis_cleanup_at = now_iso()
                    self.state.next_redis_cleanup_at = self._future_iso(interval)
                    if removed_count:
                        self.state.total_redis_cleaned += removed_count
                if removed_count:
                    print("[*] Redis 过期 token 清理完成，移除 {0} 条，当前剩余 {1} 条".format(removed_count, current_count))
                elif triggered:
                    print("[*] Redis 过期 token 立即清理完成，当前剩余 {0} 条".format(current_count))
            except Exception as exc:
                with self.state_lock:
                    self.state.last_error = str(exc)
                    self.state.last_redis_cleanup_at = now_iso()
                    self.state.next_redis_cleanup_at = self._future_iso(interval)
                print("[!] Redis 过期 token 清理失败: {0}".format(exc))

    def _reserve_slot(self) -> bool:
        with self.state_lock:
            if self.registration_stop_event.is_set():
                return False
            current = self.state.current_cpa_count
            target = self.state.target_count
            if current + self.state.slot_reservations >= target:
                return False
            self.state.slot_reservations += 1
            return True

    def _release_slot(self, success: bool, redis_saved: bool) -> None:
        with self.state_lock:
            self.state.slot_reservations = max(self.state.slot_reservations - 1, 0)
            if success:
                self.state.current_cpa_count += 1
                if redis_saved:
                    self.state.current_redis_count += 1

    def _registration_loop(self, reason: str) -> None:
        self._log("开始执行注册补量: {0}".format(reason))
        try:
            with self.config_lock:
                config = self.config
            if config.proxy_url:
                check_ip(config.proxy_url)
        except Exception as exc:
            with self.state_lock:
                self.state.last_error = str(exc)
                self.state.registration_running = False
            self._log("注册前 IP 检测失败: {0}".format(exc))
            return

        with self.config_lock:
            worker_count = self.config.concurrent_workers

        def worker(worker_id: int) -> None:
            while not self.registration_stop_event.is_set() and not self.stop_event.is_set():
                if not self._reserve_slot():
                    break

                success = False
                redis_saved = False
                try:
                    with self.config_lock:
                        config_now = self.config

                    raw = run(
                        config_now.proxy_url,
                        email_provider=config_now.registration_provider,
                        email_provider_config=self._email_provider_options(config_now),
                    )
                    if not raw or not raw.strip().startswith("{"):
                        raise RuntimeError("注册返回异常: {0}".format((raw or "")[:200]))

                    account = json.loads(raw)
                    file_name = build_account_filename(account)
                    redis_client = UpstashRedisClient(config_now)
                    cpa_client = CPAClient(config_now)

                    if redis_client.enabled():
                        redis_client.store_account(account, file_name)
                        redis_saved = True
                    cpa_client.upload_account(account, file_name)

                    with self.state_lock:
                        self.state.total_registered_success += 1
                        self.state.total_uploaded_success += 1
                        if redis_saved:
                            self.state.total_redis_saved += 1
                        self.state.last_registration_at = now_iso()
                    self._log("Worker {0} 注册成功并已上传 CPA: {1}".format(worker_id, file_name))
                    success = True
                except Exception as exc:
                    with self.state_lock:
                        self.state.total_registered_failed += 1
                        self.state.last_error = str(exc)
                    self._log("Worker {0} 注册失败: {1}".format(worker_id, exc))
                finally:
                    self._release_slot(success=success, redis_saved=redis_saved)
                    time.sleep(2)

        try:
            with ThreadPoolExecutor(max_workers=worker_count) as executor:
                futures = [executor.submit(worker, idx + 1) for idx in range(worker_count)]
                for future in futures:
                    future.result()
        finally:
            with self.state_lock:
                self.state.registration_running = False
                self.state.slot_reservations = 0
            self._log("注册补量任务已结束")
            try:
                self._refresh_counts()
            except Exception as exc:
                self._log("注册结束后刷新统计失败: {0}".format(exc))


manager = ServiceManager(CONFIG_PATH)
app = FastAPI(title="Codex Control Panel")
app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


@app.on_event("startup")
def on_startup() -> None:
    manager.start()


@app.on_event("shutdown")
def on_shutdown() -> None:
    manager.shutdown()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(str(WEB_DIR / "index.html"))


@app.get("/config")
def config_page() -> FileResponse:
    return FileResponse(str(WEB_DIR / "config.html"))


@app.get("/api/stats")
def api_stats() -> JSONResponse:
    return JSONResponse(manager.get_state())


@app.get("/healthz")
def healthz() -> JSONResponse:
    return JSONResponse({"ok": True, "service": "codex-dashboard"})


@app.get("/api/config")
def api_config() -> JSONResponse:
    return JSONResponse(manager.get_config())


@app.put("/api/config")
def api_update_config(payload: ConfigPayload) -> JSONResponse:
    try:
        config = manager.update_config(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return JSONResponse(config)


@app.post("/api/check-now")
def api_check_now() -> JSONResponse:
    manager.trigger_check()
    return JSONResponse({"ok": True})


@app.post("/api/start-registration")
def api_start_registration() -> JSONResponse:
    result = manager.start_registration_if_needed("手动触发注册")
    return JSONResponse({"ok": True, **result})


@app.post("/api/stop-registration")
def api_stop_registration() -> JSONResponse:
    manager.stop_registration()
    return JSONResponse({"ok": True})


@app.post("/api/logs/clear")
def api_clear_logs() -> JSONResponse:
    manager.clear_logs()
    return JSONResponse({"ok": True})


def get_access_urls(host: str, port: int) -> List[str]:
    urls = ["http://127.0.0.1:{0}".format(port), "http://localhost:{0}".format(port)]
    if host == "0.0.0.0":
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.connect(("8.8.8.8", 80))
            local_ip = sock.getsockname()[0]
            sock.close()
            if local_ip and local_ip not in ("127.0.0.1", "0.0.0.0"):
                urls.append("http://{0}:{1}".format(local_ip, port))
        except Exception:
            pass
    else:
        urls.append("http://{0}:{1}".format(host, port))
    return urls


def main() -> None:
    host = os.getenv("HOST", "0.0.0.0")
    port = _env_int("PORT", 8080)
    print("[*] Codex Control Panel 启动中...")
    for url in get_access_urls(host, port):
        print("[*] 访问地址: {0}".format(url))
    uvicorn.run(app, host=host, port=port, reload=False, access_log=False)


if __name__ == "__main__":
    main()
