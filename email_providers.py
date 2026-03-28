import json
import random
import secrets
import string
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from curl_cffi import requests


def random_mailbox_name(length: int = 12) -> str:
    chars = string.ascii_lowercase + string.digits
    return "".join(random.choice(chars) for _ in range(length))


@dataclass
class Message:
    from_addr: str = ""
    subject: str = ""
    body: str = ""
    html_body: str = ""


class TempMailLolInbox:
    provider_name = "TempMail.lol"

    def __init__(self, proxies: Optional[Dict[str, str]] = None):
        self.s = requests.Session(proxies=proxies, impersonate="chrome")
        self.s.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
        )
        resp = self.s.post("https://api.tempmail.lol/v2/inbox/create", json={})
        resp.raise_for_status()
        data = resp.json()
        self.address = data["address"]
        self.token = data["token"]
        print(f"[+] 生成邮箱: {self.address} ({self.provider_name})")
        print("[*] 自动轮询已启动（token 已保存）")

    def _get_messages(self) -> List[Message]:
        resp = self.s.get(f"https://api.tempmail.lol/v2/inbox?token={self.token}")
        resp.raise_for_status()
        messages = []
        for item in resp.json().get("emails", []):
            messages.append(
                Message(
                    from_addr=item.get("from", ""),
                    subject=item.get("subject", ""),
                    body=item.get("body", "") or "",
                    html_body=item.get("html", "") or "",
                )
            )
        return messages

    def wait_for_message(self, timeout: int = 600, filter_func=None) -> Message:
        print(f"[*] 等待 OpenAI 验证码（{self.provider_name} 轮询，最多 {timeout} 秒）")
        start = time.time()
        while time.time() - start < timeout:
            messages = self._get_messages()
            print(f"[*] 已轮询 {int(time.time() - start)} 秒，收到 {len(messages)} 封邮件...")
            for msg in messages:
                if not filter_func or filter_func(msg):
                    print(f"[+] 收到匹配邮件: {msg.subject}")
                    return msg
            time.sleep(2)
        raise TimeoutError(f"[-] {timeout} 秒内未收到 OpenAI 验证码")


class MailTmCompatibleInbox:
    def __init__(
        self,
        *,
        base_url: str,
        proxies: Optional[Dict[str, str]] = None,
        api_key: str = "",
        preferred_domain: str = "",
        expires_in: Optional[int] = None,
        provider_name: str = "Mail.tm Compatible",
    ):
        self.base_url = base_url.rstrip("/")
        self.provider_name = provider_name
        self.api_key = api_key.strip()
        self.preferred_domain = preferred_domain.strip()
        self.expires_in = expires_in
        self.s = requests.Session(proxies=proxies, impersonate="chrome")
        self.s.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
        )
        self._bootstrap()

    def _auth_headers(self, use_token: bool = False) -> Dict[str, str]:
        headers: Dict[str, str] = {}
        if use_token and getattr(self, "token", ""):
            headers["Authorization"] = f"Bearer {self.token}"
        elif self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _bootstrap(self) -> None:
        domain = self._choose_domain()
        username = random_mailbox_name()
        self.address = f"{username}@{domain}"
        self.password = secrets.token_urlsafe(18)
        payload: Dict[str, Any] = {
            "address": self.address,
            "password": self.password,
        }
        if self.expires_in is not None:
            payload["expiresIn"] = self.expires_in

        resp = self.s.post(
            f"{self.base_url}/accounts",
            json=payload,
            headers=self._auth_headers(use_token=False),
        )
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"{self.provider_name} 创建邮箱失败: {resp.status_code}: {resp.text}")

        account_data = resp.json()
        self.account_id = account_data.get("id", "")

        token_resp = self.s.post(
            f"{self.base_url}/token",
            json={"address": self.address, "password": self.password},
        )
        if token_resp.status_code != 200:
            raise RuntimeError(f"{self.provider_name} 获取 token 失败: {token_resp.status_code}: {token_resp.text}")
        token_data = token_resp.json()
        self.token = token_data.get("token", "")
        if not self.token:
            raise RuntimeError(f"{self.provider_name} 返回的 token 为空")

        print(f"[+] 生成邮箱: {self.address} ({self.provider_name})")
        print("[*] 自动轮询已启动（token 已保存）")

    def _choose_domain(self) -> str:
        resp = self.s.get(
            f"{self.base_url}/domains",
            headers=self._auth_headers(use_token=False),
        )
        if resp.status_code != 200:
            raise RuntimeError(f"{self.provider_name} 获取域名失败: {resp.status_code}: {resp.text}")
        payload = resp.json()
        domains = payload.get("hydra:member", [])
        if not domains:
            raise RuntimeError(f"{self.provider_name} 没有可用域名")

        if self.preferred_domain:
            for item in domains:
                if item.get("domain") == self.preferred_domain:
                    return self.preferred_domain
            raise RuntimeError(f"{self.provider_name} 不存在指定域名: {self.preferred_domain}")

        return str(domains[0].get("domain", "")).strip()

    def _fetch_message_detail(self, message_id: str) -> Message:
        resp = self.s.get(
            f"{self.base_url}/messages/{message_id}",
            headers=self._auth_headers(use_token=True),
        )
        if resp.status_code != 200:
            raise RuntimeError(f"{self.provider_name} 获取邮件详情失败: {resp.status_code}: {resp.text}")
        data = resp.json()
        html = data.get("html", "")
        if isinstance(html, list):
            html = "\n".join(str(item) for item in html)
        sender = data.get("from") or {}
        return Message(
            from_addr=sender.get("address", "") or sender.get("name", ""),
            subject=data.get("subject", "") or "",
            body=data.get("text", "") or "",
            html_body=html or "",
        )

    def _get_messages(self) -> List[Message]:
        resp = self.s.get(
            f"{self.base_url}/messages",
            headers=self._auth_headers(use_token=True),
        )
        if resp.status_code != 200:
            raise RuntimeError(f"{self.provider_name} 获取邮件列表失败: {resp.status_code}: {resp.text}")
        payload = resp.json()
        members = payload.get("hydra:member", [])
        messages: List[Message] = []
        for item in members:
            message_id = item.get("id")
            if not message_id:
                continue
            try:
                messages.append(self._fetch_message_detail(message_id))
            except Exception:
                continue
        return messages

    def wait_for_message(self, timeout: int = 600, filter_func=None) -> Message:
        print(f"[*] 等待 OpenAI 验证码（{self.provider_name} 轮询，最多 {timeout} 秒）")
        start = time.time()
        while time.time() - start < timeout:
            messages = self._get_messages()
            print(f"[*] 已轮询 {int(time.time() - start)} 秒，收到 {len(messages)} 封邮件...")
            for msg in messages:
                if not filter_func or filter_func(msg):
                    print(f"[+] 收到匹配邮件: {msg.subject}")
                    return msg
            time.sleep(2)
        raise TimeoutError(f"[-] {timeout} 秒内未收到 OpenAI 验证码")


class DuckMailInbox(MailTmCompatibleInbox):
    def __init__(self, proxies: Optional[Dict[str, str]] = None, options: Optional[Dict[str, Any]] = None):
        opts = options or {}
        super().__init__(
            base_url="https://api.duckmail.sbs",
            proxies=proxies,
            api_key=str(opts.get("api_key", "") or ""),
            preferred_domain=str(opts.get("preferred_domain", "") or ""),
            expires_in=opts.get("expires_in"),
            provider_name="DuckMail",
        )


class YYDSMailInbox:
    def __init__(self, proxies: Optional[Dict[str, str]] = None, options: Optional[Dict[str, Any]] = None):
        opts = options or {}
        base_url = str(opts.get("base_url", "") or "").strip()
        if not base_url:
            raise RuntimeError("YYDS Mail 需要先配置 API Base URL")
        self.base_url = base_url.rstrip("/")
        if self.base_url.endswith("/v1"):
            self.base_url = self.base_url[:-3]
        self.provider_name = "YYDS Mail"
        self.api_key = str(opts.get("api_key", "") or "").strip()
        self.preferred_domain = str(opts.get("preferred_domain", "") or "").strip()
        self.preferred_address = str(opts.get("preferred_address", "") or "").strip()
        self.expires_in = opts.get("expires_in")
        self.s = requests.Session(proxies=proxies, impersonate="chrome")
        self.s.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
        )
        self._bootstrap_yyds()

    def _extract_data(self, resp, action: str) -> Any:
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"{self.provider_name} {action}失败: {resp.status_code}: {resp.text}")
        try:
            payload = resp.json()
        except Exception as exc:
            raise RuntimeError(f"{self.provider_name} {action}返回不是 JSON: {resp.text[:300]}") from exc
        if not payload.get("success", False):
            raise RuntimeError(f"{self.provider_name} {action}失败: {payload.get('error') or payload}")
        return payload.get("data")

    def _headers(self, use_temp_token: bool = False) -> Dict[str, str]:
        headers: Dict[str, str] = {}
        if use_temp_token and getattr(self, "token", ""):
            headers["Authorization"] = f"Bearer {self.token}"
        elif self.api_key:
            headers["X-API-Key"] = self.api_key
        return headers

    def _bootstrap_yyds(self) -> None:
        payload: Dict[str, Any] = {}
        if self.preferred_address:
            payload["address"] = self.preferred_address
        elif self.preferred_domain:
            payload["domain"] = self.preferred_domain
        if self.expires_in is not None:
            payload["expiresIn"] = self.expires_in

        resp = self.s.post(
            f"{self.base_url}/v1/accounts",
            json=payload,
            headers=self._headers(use_temp_token=False),
        )
        data = self._extract_data(resp, "创建邮箱")
        self.address = str(data.get("address", "")).strip()
        self.token = str(data.get("token", "")).strip()
        self.account_id = str(data.get("id", "")).strip()
        self.source = str(data.get("source", "")).strip()
        if not self.address or not self.token:
            raise RuntimeError(f"{self.provider_name} 创建邮箱失败: 返回 address/token 为空")

        print(f"[+] 生成邮箱: {self.address} ({self.provider_name})")
        print("[*] 自动轮询已启动（token 已保存）")

    def _fetch_message_detail(self, message_id: str) -> Message:
        resp = self.s.get(
            f"{self.base_url}/v1/messages/{message_id}",
            headers=self._headers(use_temp_token=True),
        )
        data = self._extract_data(resp, "获取邮件详情")
        html = data.get("html", "") or ""
        if isinstance(html, list):
            html = "\n".join(str(item) for item in html)
        sender = data.get("from") or {}
        if isinstance(sender, dict):
            from_addr = sender.get("address", "") or sender.get("name", "")
        else:
            from_addr = str(sender)
        return Message(
            from_addr=from_addr,
            subject=str(data.get("subject", "") or ""),
            body=str(data.get("text", "") or data.get("body", "") or ""),
            html_body=str(html),
        )

    def _get_messages(self) -> List[Message]:
        resp = self.s.get(
            f"{self.base_url}/v1/messages?address={urllib.parse.quote(self.address)}",
            headers=self._headers(use_temp_token=True),
        )
        data = self._extract_data(resp, "获取邮件列表")
        raw_messages = data.get("messages", []) if isinstance(data, dict) else []
        messages: List[Message] = []
        for item in raw_messages:
            message_id = item.get("id")
            if not message_id:
                continue
            try:
                messages.append(self._fetch_message_detail(str(message_id)))
            except Exception:
                subject = str(item.get("subject", "") or "")
                snippet = str(item.get("text", "") or item.get("snippet", "") or "")
                messages.append(Message(subject=subject, body=snippet))
        return messages

    def wait_for_message(self, timeout: int = 600, filter_func=None) -> Message:
        print(f"[*] 等待 OpenAI 验证码（{self.provider_name} 轮询，最多 {timeout} 秒）")
        start = time.time()
        while time.time() - start < timeout:
            messages = self._get_messages()
            print(f"[*] 已轮询 {int(time.time() - start)} 秒，收到 {len(messages)} 封邮件...")
            for msg in messages:
                if not filter_func or filter_func(msg):
                    print(f"[+] 收到匹配邮件: {msg.subject}")
                    return msg
            time.sleep(2)
        raise TimeoutError(f"[-] {timeout} 秒内未收到 OpenAI 验证码")


def get_email(
    *,
    proxies: Optional[Dict[str, str]] = None,
    provider: str = "tempmail_lol",
    provider_options: Optional[Dict[str, Any]] = None,
):
    normalized = (provider or "tempmail_lol").strip().lower()
    options = provider_options or {}

    if normalized in ("tempmail_lol", "tempmail.lol", "tempmail"):
        inbox = TempMailLolInbox(proxies=proxies)
    elif normalized in ("duckmail", "duck_mail"):
        inbox = DuckMailInbox(proxies=proxies, options=options)
    elif normalized in ("yyds_mail", "yydsmail", "yyds"):
        inbox = YYDSMailInbox(proxies=proxies, options=options)
    else:
        raise RuntimeError(f"不支持的邮箱 provider: {provider}")

    return inbox.address, inbox
