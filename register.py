import os
import json
import re
import time
import random
import string
import base64
import hashlib
import secrets
import urllib.parse
import urllib.request
import urllib.error
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict
from dataclasses import dataclass

from curl_cffi import requests
from email_providers import Message, get_email

# ====================== 强密码生成 ======================
def get_password() -> str:
    """生成注册时使用的密码。"""
    chars = string.ascii_letters + string.digits
    base_pwd = ''.join(random.choices(chars, k=10))
    return base_pwd + "Aa1@!"

# ====================== OAuth 模块（完整保留） ======================
AUTH_URL = "https://auth.openai.com/oauth/authorize"
TOKEN_URL = "https://auth.openai.com/oauth/token"
CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
DEFAULT_REDIRECT_URI = f"http://localhost:1455/auth/callback"
DEFAULT_SCOPE = "openid email profile offline_access"

def _b64url_no_pad(raw: bytes) -> str:
    """把字节串转成不带 '=' 填充的 base64url。"""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

def _sha256_b64url_no_pad(s: str) -> str:
    """计算 PKCE code_challenge 所需的 SHA256 + base64url 值。"""
    return _b64url_no_pad(hashlib.sha256(s.encode("ascii")).digest())

def _random_state(nbytes: int = 16) -> str:
    """生成 OAuth state，用于防止回调串改。"""
    return secrets.token_urlsafe(nbytes)

def _pkce_verifier() -> str:
    """生成 PKCE code_verifier。"""
    return secrets.token_urlsafe(64)

def _parse_callback_url(callback_url: str) -> Dict[str, str]:
    """兼容多种 callback 表达形式，统一提取 code/state/error。"""
    candidate = callback_url.strip()
    if not candidate:
        return {"code": "", "state": "", "error": "", "error_description": ""}
    if "://" not in candidate:
        if candidate.startswith("?"):
            candidate = f"http://localhost{candidate}"
        elif any(ch in candidate for ch in "/?#") or ":" in candidate:
            candidate = f"http://{candidate}"
        elif "=" in candidate:
            candidate = f"http://localhost/?{candidate}"
    parsed = urllib.parse.urlparse(candidate)
    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    fragment = urllib.parse.parse_qs(parsed.fragment, keep_blank_values=True)
    for key, values in fragment.items():
        if key not in query or not query[key] or not (query[key][0] or "").strip():
            query[key] = values
    def get1(k: str) -> str:
        v = query.get(k, [""])
        return (v[0] or "").strip()
    code = get1("code")
    state = get1("state")
    error = get1("error")
    error_description = get1("error_description")
    if code and not state and "#" in code:
        code, state = code.split("#", 1)
    if not error and error_description:
        error, error_description = error_description, ""
    return {"code": code, "state": state, "error": error, "error_description": error_description}

def _jwt_claims_no_verify(id_token: str) -> Dict[str, Any]:
    """只解 JWT payload，不做签名校验，用于本地提取字段。"""
    if not id_token or id_token.count(".") < 2:
        return {}
    payload_b64 = id_token.split(".")[1]
    pad = "=" * ((4 - (len(payload_b64) % 4)) % 4)
    try:
        payload = base64.urlsafe_b64decode((payload_b64 + pad).encode("ascii"))
        return json.loads(payload.decode("utf-8"))
    except Exception:
        return {}

def _to_int(v: Any) -> int:
    """把接口返回值安全转成 int，失败时返回 0。"""
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0

def _post_form(url: str, data: Dict[str, str], timeout: int = 30) -> Dict[str, Any]:
    """用标准库提交 form POST，请求 OAuth token。"""
    body = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if resp.status != 200:
                raise RuntimeError(f"Token 交换失败: {resp.status}: {raw.decode('utf-8', 'replace')}")
            return json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        raise RuntimeError(f"Token 交换失败: {exc.code}: {raw.decode('utf-8', 'replace')}") from exc

@dataclass(frozen=True)
class OAuthStart:
    """保存一次 OAuth 初始化所需的上下文。"""

    auth_url: str
    state: str
    code_verifier: str
    redirect_uri: str

def generate_oauth_url(*, redirect_uri: str = DEFAULT_REDIRECT_URI, scope: str = DEFAULT_SCOPE) -> OAuthStart:
    """生成带 PKCE 参数的 OAuth 授权地址。"""
    state = _random_state()
    code_verifier = _pkce_verifier()
    code_challenge = _sha256_b64url_no_pad(code_verifier)
    params = {
        "client_id": CLIENT_ID,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": scope,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "prompt": "login",
        "id_token_add_organizations": "true",
        "codex_cli_simplified_flow": "true",
    }
    auth_url = f"{AUTH_URL}?{urllib.parse.urlencode(params)}"
    return OAuthStart(auth_url=auth_url, state=state, code_verifier=code_verifier, redirect_uri=redirect_uri)

def submit_callback_url(*, callback_url: str, expected_state: str, code_verifier: str, redirect_uri: str = DEFAULT_REDIRECT_URI, session=None) -> str:
    """把 OAuth 回调地址里的 code 换成 token，并组装成账号配置。"""
    cb = _parse_callback_url(callback_url)
    if cb["error"]:
        desc = cb["error_description"]
        raise RuntimeError(f"OAuth 错误: {cb['error']}: {desc}".strip())
    if not cb["code"]: raise ValueError("Callback URL 缺少 ?code=")
    if not cb["state"]: raise ValueError("Callback URL 缺少 ?state=")
    if cb["state"] != expected_state: raise ValueError("State 校验不匹配")
    token_data = {"grant_type": "authorization_code", "client_id": CLIENT_ID, "code": cb["code"], "redirect_uri": redirect_uri, "code_verifier": code_verifier}
    if session is not None:
        r = session.post(TOKEN_URL, data=token_data, headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
        if r.status_code != 200:
            raise RuntimeError(f"Token 交换失败: {r.status_code}: {r.text}")
        token_resp = r.json()
    else:
        token_resp = _post_form(TOKEN_URL, token_data)
    access_token = (token_resp.get("access_token") or "").strip()
    refresh_token = (token_resp.get("refresh_token") or "").strip()
    id_token = (token_resp.get("id_token") or "").strip()
    expires_in = _to_int(token_resp.get("expires_in"))
    claims = _jwt_claims_no_verify(id_token)
    email = str(claims.get("email") or "").strip()
    auth_claims = claims.get("https://api.openai.com/auth") or {}
    account_id = str(auth_claims.get("chatgpt_account_id") or "").strip()
    now = int(time.time())
    expired_rfc3339 = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now + max(expires_in, 0)))
    now_rfc3339 = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    config = {"id_token": id_token, "access_token": access_token, "refresh_token": refresh_token, "account_id": account_id, "last_refresh": now_rfc3339, "email": email, "type": "codex", "expired": expired_rfc3339}
    return json.dumps(config, ensure_ascii=False, indent=2)

# ====================== 核心主逻辑（注册 + 登录换 Token） ======================
def _get_sentinel(s, did):
    """获取 Sentinel PoW Token"""
    # OpenAI 的部分接口需要携带 sentinel token，否则会被风控拦下。
    sen_req = json.dumps({"p": "", "id": did, "flow": "authorize_continue"})
    r = s.post("https://sentinel.openai.com/backend-api/sentinel/req", headers={"origin": "https://sentinel.openai.com", "referer": "https://sentinel.openai.com/backend-api/sentinel/frame.html?sv=20260219f9f6", "content-type": "text/plain;charset=UTF-8"}, data=sen_req)
    if r.status_code != 200:
        raise RuntimeError(f"Sentinel 验证失败: {r.text}")
    return json.dumps({"p": "", "t": "", "c": r.json().get("token", ""), "id": did, "flow": "authorize_continue"})

def check_ip(proxy: str):
    """检测代理 IP 地区，受限地区直接抛异常，含 TLS 重试"""
    proxies = {"http": proxy, "https": proxy} if proxy else None
    for attempt in range(3):
        try:
            s = requests.Session(proxies=proxies, impersonate="chrome")
            trace = s.get("https://cloudflare.com/cdn-cgi/trace", timeout=10)
            ip_re = re.search(r"^ip=(.+)$", trace.text, re.MULTILINE)
            loc_re = re.search(r"^loc=(.+)$", trace.text, re.MULTILINE)
            ip = ip_re.group(1) if ip_re else "Unknown"
            loc = loc_re.group(1) if loc_re else "Unknown"
            print(f"[*] 当前节点信息 -> Location: {loc}, IP: {ip}")
            if loc in ("CN", "HK", "RU"):
                raise RuntimeError("当前 IP 位于受限地区，请切换代理节点。")
            return
        except RuntimeError:
            raise
        except Exception as e:
            if attempt == 2:
                print(f"[!] IP 检测 3 次均失败: {e}")
            else:
                print(f"[!] IP 检测失败，重试 ({attempt+1}/3): {e}")
                time.sleep(2)

def run(proxy: str, email_provider: str = "tempmail_lol", email_provider_config: Dict[str, Any] = None) -> str:
    """完成一次完整的注册、登录和 token 交换流程。"""
    proxies = {"http": proxy, "https": proxy} if proxy else None
    s = requests.Session(proxies=proxies, impersonate="chrome")

    # 1. 生成邮箱
    print("[*] 正在生成随机私有域名邮箱...")
    email, inbox = get_email(
        proxies=proxies,
        provider=email_provider,
        provider_options=email_provider_config,
    )
    print(f"[+] 成功生成邮箱: {email}")

    # 3. OAuth 初始化（注册用）
    print("[*] 正在初始化 OAuth 流程...")
    oauth = generate_oauth_url()
    s.get(oauth.auth_url)
    # oai-did 是后续向 sentinel 服务申请 token 的关键标识。
    did = s.cookies.get("oai-did")
    if not did:
        return "[!] 错误：未能获取 oai-did Cookie"
    print(f"[+] 获取到 oai-did: {did}")

    # 4. Sentinel + SignUp
    print("[*] 正在提交注册...")
    signup_body = json.dumps({"username": {"value": email, "kind": "email"}, "screen_hint": "signup"})
    signup_resp = s.post("https://auth.openai.com/api/accounts/authorize/continue", headers={"referer": "https://auth.openai.com/create-account", "accept": "application/json", "content-type": "application/json", "openai-sentinel-token": _get_sentinel(s, did)}, data=signup_body)
    if signup_resp.status_code != 200:
        return f"[!] SignUp 失败: {signup_resp.text}"

    # 5. 设置密码 + 发送注册 OTP
    openai_pwd = get_password()
    reg_resp = s.post("https://auth.openai.com/api/accounts/user/register", headers={"referer": "https://auth.openai.com/create-account/password", "accept": "application/json", "content-type": "application/json"}, json={"password": openai_pwd, "username": email})
    if reg_resp.status_code != 200:
        return f"[!] 密码注册失败: {reg_resp.text}"
    print(f"[+] 密码设置成功（{openai_pwd}）")

    s.get("https://auth.openai.com/create-account/password")
    otp_send = s.get("https://auth.openai.com/api/accounts/email-otp/send", headers={"referer": "https://auth.openai.com/create-account/password", "accept": "application/json"})
    if otp_send.status_code != 200:
        return f"[!] OTP 发送失败: {otp_send.text}"

    # 6. 等待并验证注册 OTP
    print("[*] 正在等待邮箱 OTP 验证码...")
    def otp_filter(obj):
        # 只要主题里像验证码邮件，就交给后续正则再提取 6 位码。
        subj = getattr(obj, "subject", "") or ""
        return any(kw in subj.lower() for kw in ["openai", "验证码", "verification", "code", "otp"])
    msg = inbox.wait_for_message(timeout=300, filter_func=otp_filter)
    code_match = re.search(r'\b(\d{6})\b', msg.body or msg.html_body or msg.subject or "")
    if not code_match:
        return "[!] 未在邮件中找到 6 位验证码"
    otp_code = code_match.group(1)
    print(f"[+] 提取到注册 OTP: {otp_code}")

    validate_resp = s.post("https://auth.openai.com/api/accounts/email-otp/validate", headers={"referer": "https://auth.openai.com/email-verification", "accept": "application/json", "content-type": "application/json"}, json={"code": otp_code})
    if validate_resp.status_code != 200:
        return f"[!] OTP 验证失败: {validate_resp.text}"
    print("[+] 注册 OTP 验证成功")

    # 7. 创建账号（需要 Sentinel Token）
    print("[*] 正在创建账号信息...")
    first_names = ["James", "Emma", "Liam", "Olivia", "Noah", "Ava", "Sophia", "Mason", "Lucas", "Mia"]
    last_names = ["Smith", "Johnson", "Brown", "Davis", "Wilson", "Moore", "Taylor", "Clark", "Lee", "Hall"]
    rand_name = f"{random.choice(first_names)} {random.choice(last_names)}"
    rand_year = random.randint(1985, 2003)
    rand_month = random.randint(1, 12)
    rand_day = random.randint(1, 28)
    rand_birthdate = f"{rand_year}-{rand_month:02d}-{rand_day:02d}"
    create_resp = s.post("https://auth.openai.com/api/accounts/create_account", headers={"referer": "https://auth.openai.com/about-you", "accept": "application/json", "content-type": "application/json", "openai-sentinel-token": _get_sentinel(s, did)}, data=json.dumps({"name": rand_name, "birthdate": rand_birthdate}))
    if create_resp.status_code != 200:
        return f"[!] 创建账号失败: {create_resp.text}"
    print("[+] 账号创建成功")

    # ===== 8. 新建会话登录（重新走登录链路，拿最终 OAuth callback） =====
    for login_attempt in range(3):
      try:
        print(f"[*] 正在通过登录流程获取 Token...{f' (重试 {login_attempt}/3)' if login_attempt else ''}")
        s2 = requests.Session(proxies=proxies, impersonate="chrome")
        oauth2 = generate_oauth_url()
        s2.get(oauth2.auth_url)
        did2 = s2.cookies.get("oai-did")
        if not did2:
            return "[!] 登录会话未能获取 oai-did"

        # 8a. 登录 authorize/continue
        lc = s2.post("https://auth.openai.com/api/accounts/authorize/continue", headers={"referer": "https://auth.openai.com/log-in", "accept": "application/json", "content-type": "application/json", "openai-sentinel-token": _get_sentinel(s2, did2)}, data=json.dumps({"username": {"value": email, "kind": "email"}, "screen_hint": "login"}))
        if lc.status_code != 200:
            return f"[!] 登录失败: {lc.text}"
        s2.get(lc.json().get("continue_url", ""))

        # 8b. 密码验证
        pw = s2.post("https://auth.openai.com/api/accounts/password/verify", headers={"referer": "https://auth.openai.com/log-in/password", "accept": "application/json", "content-type": "application/json", "openai-sentinel-token": _get_sentinel(s2, did2)}, json={"password": openai_pwd})
        if pw.status_code != 200:
            return f"[!] 密码验证失败: {pw.text}"

        # 8c. 登录 OTP（导航到 email-verification 页面自动触发发送）
        s2.get("https://auth.openai.com/email-verification", headers={"referer": "https://auth.openai.com/log-in/password"})
        print("[*] 正在等待登录 OTP...")
        time.sleep(2)

        otp2 = None
        for attempt in range(40):
            try:
                msgs = inbox._get_messages()
            except Exception:
                time.sleep(2)
                continue
            all_codes = []
            for m in msgs:
                body = m.body or m.html_body or m.subject or ""
                codes = re.findall(r'\b(\d{6})\b', body)
                if codes:
                    all_codes.append(codes[-1])
            # 登录验证码和注册验证码通常会先后到达，这里通过排除旧码来取最新的登录 OTP。
            new_codes = [c for c in all_codes if c != otp_code]
            if new_codes:
                otp2 = new_codes[-1]
                break
            time.sleep(2)

        if not otp2:
            return "[!] 未收到登录 OTP"
        print(f"[+] 提取到登录 OTP: {otp2}")

        val = s2.post("https://auth.openai.com/api/accounts/email-otp/validate", headers={"referer": "https://auth.openai.com/email-verification", "accept": "application/json", "content-type": "application/json"}, json={"code": otp2})
        if val.status_code != 200:
            return f"[!] 登录 OTP 验证失败: {val.text}"
        val_data = val.json()
        print("[+] 登录 OTP 验证成功")

        # 9. Consent + Workspace
        consent_url = val_data.get("continue_url", "")
        s2.get(consent_url)

        auth_cookie = s2.cookies.get("oai-client-auth-session", domain=".auth.openai.com")
        if not auth_cookie:
            return "[!] 登录后未能获取 oai-client-auth-session"
        # Cookie 第一段里直接放了 JSON，包含当前用户可访问的 workspace 列表。
        auth_data = base64.b64decode(auth_cookie.split(".")[0])
        auth_json = json.loads(auth_data)

        if "workspaces" not in auth_json or not auth_json["workspaces"]:
            return f"[!] Cookie 中无 workspaces: {list(auth_json.keys())}"
        workspace_id = auth_json["workspaces"][0]["id"]
        print(f"[+] Workspace ID: {workspace_id}")

        select_resp = s2.post("https://auth.openai.com/api/accounts/workspace/select", headers={"referer": consent_url, "accept": "application/json", "content-type": "application/json"}, json={"workspace_id": workspace_id})
        sel_data = select_resp.json()

        # 处理 organization 选择（如需要）
        if sel_data.get("page", {}).get("type", "") == "organization_select":
            orgs = sel_data.get("page", {}).get("payload", {}).get("data", {}).get("orgs", [])
            if orgs:
                org_sel = s2.post("https://auth.openai.com/api/accounts/organization/select", headers={"accept": "application/json", "content-type": "application/json"}, json={"org_id": orgs[0].get("id", ""), "project_id": orgs[0].get("default_project_id", "")})
                sel_data = org_sel.json()

        if "continue_url" not in sel_data:
            return f"[!] 未能获取 continue_url: {json.dumps(sel_data, ensure_ascii=False)[:500]}"

        # 10. 跟踪重定向获取 Callback
        print("[*] 正在跟踪重定向获取 Token...")
        r = s2.get(sel_data["continue_url"], allow_redirects=False)
        cbk = None
        for _ in range(20):
            loc = r.headers.get("Location", "")
            # 回跳到 localhost 时，说明 OAuth 授权码已经准备好了。
            if loc.startswith("http://localhost"):
                cbk = loc
                break
            if r.status_code not in (301, 302, 303) or not loc:
                break
            r = s2.get(loc, allow_redirects=False)

        if not cbk:
            return "[!] 未能获取到 Callback URL"

        # 11. 交换 Token
        print("[+] 流程完成，正在交换 Token...")
        return submit_callback_url(callback_url=cbk, code_verifier=oauth2.code_verifier, redirect_uri=oauth2.redirect_uri, expected_state=oauth2.state, session=s2)

      except Exception as e:
        if login_attempt == 2:
            return f"[!] 登录重试 3 次均失败: {e}"
        print(f"[!] 登录失败，重试 ({login_attempt+1}/3): {e}")
        time.sleep(2)

# ====================== 并发注册 ======================
CONCURRENT_WORKERS = 3  # 并发线程数

if __name__ == "__main__":
    PROXY_URL = "http://127.0.0.1:7890"   # ← 改成你的 US/JP 住宅代理
    OUTPUT_FILE = "accounts.json"

    print("\n[*] 开始自动化并发注册 OpenAI Codex 账号...")
    print(f"[*] 并发数: {CONCURRENT_WORKERS}")
    print("[*] 停止方法: Ctrl+C\n")

    # IP 检测只做一次
    check_ip(PROXY_URL)

    counter = [0]  # 用列表包装以便在闭包中修改
    file_lock = threading.Lock()
    stop_event = threading.Event()

    def run_and_save():
        """线程工作函数：循环注册账号并把结果落盘。"""
        while not stop_event.is_set():
            try:
                config = run(PROXY_URL)
                if config and config.startswith("{"):
                    with file_lock:
                        counter[0] += 1
                        n = counter[0]
                        print(f"[+] 第 {n} 个账号注册成功！")
                        with open(OUTPUT_FILE, "a", encoding="utf-8") as f:
                            f.write(config + "\n")
                else:
                    print(f"[-] 注册未成功: {(config or '')[:200]}")
            except Exception as e:
                print(f"[-] 本次失败: {e}，3秒后重试...")
                time.sleep(3)
            # 控制提交速率，避免邮箱 API 429
            time.sleep(2)

    try:
        with ThreadPoolExecutor(max_workers=CONCURRENT_WORKERS) as pool:
            futures = [pool.submit(run_and_save) for _ in range(CONCURRENT_WORKERS)]
            # 阻塞等待，Ctrl+C 触发 KeyboardInterrupt
            for f in futures:
                f.result()
    except KeyboardInterrupt:
        print("\n[*] 收到 Ctrl+C，正在优雅退出...")
        stop_event.set()
