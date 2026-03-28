import json
import os
import re
import urllib.parse
from pathlib import Path

from curl_cffi import requests


# ====================== 这里填你自己的 CPA 信息 ======================
API_BASE_URL = os.getenv("CPA_BASE_URL", "").strip()
MANAGEMENT_KEY = os.getenv("CPA_MANAGEMENT_KEY", "").strip()

# ====================== 本地文件配置 ======================
ACCOUNTS_FILE = "accounts.json"
EXPORT_DIR = "cliproxyapi_auths"
TIMEOUT = 30
SKIP_IF_EXISTS = True
VERIFY_TLS = True


def parse_accounts(filepath: Path) -> list[dict]:
    """解析串接式 accounts.json。"""
    raw = filepath.read_text(encoding="utf-8")
    accounts: list[dict] = []
    decoder = json.JSONDecoder()
    idx = 0

    while idx < len(raw):
        match = re.match(r"\s*", raw[idx:])
        if match:
            idx += match.end()
        if idx >= len(raw):
            break
        try:
            obj, end = decoder.raw_decode(raw, idx)
            accounts.append(obj)
            idx += end - idx if end > idx else 1
        except json.JSONDecodeError:
            idx += 1

    return accounts


def sanitize_filename(value: str) -> str:
    """把邮箱或账号 ID 转成安全文件名。"""
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "-", value.strip())
    cleaned = cleaned.strip(".-")
    return cleaned or "account"


def export_accounts_for_upload(input_file: Path, output_dir: Path) -> list[Path]:
    """把 accounts.json 拆成一个账号一个 JSON 文件，便于上传。"""
    accounts = parse_accounts(input_file)
    output_dir.mkdir(parents=True, exist_ok=True)

    exported_files: list[Path] = []
    for index, account in enumerate(accounts, start=1):
        email = str(account.get("email", "")).strip()
        account_id = str(account.get("account_id", "")).strip()
        stem = sanitize_filename(email or account_id or f"account-{index:03d}")
        filename = f"codex-{index:03d}-{stem}.json"
        target = output_dir / filename
        target.write_text(
            json.dumps(account, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        exported_files.append(target)

    return exported_files


def make_headers() -> dict[str, str]:
    """构造管理 API 请求头。"""
    if not API_BASE_URL:
        raise ValueError("请先设置 CPA_BASE_URL 环境变量")
    if not MANAGEMENT_KEY or MANAGEMENT_KEY == "YOUR_MANAGEMENT_KEY":
        raise ValueError("请先设置 CPA_MANAGEMENT_KEY 环境变量")

    return {
        "Authorization": f"Bearer {MANAGEMENT_KEY}",
        "Accept": "application/json",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Referer": f"{API_BASE_URL.rstrip('/')}/management.html",
    }


def make_session() -> requests.Session:
    """创建一个带浏览器指纹的会话，尽量避免被 Cloudflare 拦截。"""
    session = requests.Session(impersonate="chrome")
    session.headers.update(make_headers())
    return session


def get_existing_auth_file_names(session: requests.Session) -> set[str]:
    """读取 CLIProxyAPI 里当前已有的认证文件名。"""
    url = f"{API_BASE_URL.rstrip('/')}/v0/management/auth-files"
    try:
        resp = session.get(url, timeout=TIMEOUT, verify=VERIFY_TLS)
    except Exception as exc:
        raise RuntimeError(f"连接 CLIProxyAPI 失败: {exc}") from exc

    if resp.status_code != 200:
        raise RuntimeError(f"获取 auth-files 失败: {resp.status_code}: {resp.text}")

    try:
        payload = resp.json()
    except Exception as exc:
        raise RuntimeError(f"auth-files 返回的不是 JSON: {resp.text[:500]}") from exc

    files = payload.get("files", [])
    return {str(item.get("name", "")).strip() for item in files if item.get("name")}


def upload_auth_file(session: requests.Session, file_path: Path) -> None:
    """把单个认证文件上传到 CLIProxyAPI。"""
    file_name = file_path.name
    url = (
        f"{API_BASE_URL.rstrip('/')}/v0/management/auth-files?"
        f"name={urllib.parse.quote(file_name)}"
    )
    payload = file_path.read_bytes()

    try:
        # 先按“直接提交 JSON 内容”的方式上传。
        resp = session.post(
            url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Origin": API_BASE_URL.rstrip("/"),
            },
            timeout=TIMEOUT,
            verify=VERIFY_TLS,
        )
    except Exception as exc:
        raise RuntimeError(f"上传 {file_name} 时连接失败: {exc}") from exc

    if resp.status_code == 200:
        return

    # 部分部署可能要求 multipart/form-data，这里自动回退再试一次。
    try:
        resp2 = session.post(
            url,
            files={"file": (file_name, payload, "application/json")},
            headers={"Origin": API_BASE_URL.rstrip("/")},
            timeout=TIMEOUT,
            verify=VERIFY_TLS,
        )
    except Exception as exc:
        raise RuntimeError(
            f"上传 {file_name} 失败，raw JSON 已失败，multipart 重试也连接异常: {exc}"
        ) from exc

    if resp2.status_code != 200:
        raise RuntimeError(
            f"上传 {file_name} 失败: raw={resp.status_code} {resp.text[:300]} | "
            f"multipart={resp2.status_code} {resp2.text[:300]}"
        )


def upload_local_accounts_to_cpa() -> None:
    """
    把本地注册好的账号上传到 CLIProxyAPI。

    使用方式：
    1. 先设置环境变量 CPA_BASE_URL
    2. 再设置环境变量 CPA_MANAGEMENT_KEY
    3. 运行：python3 upload_to_cliproxyapi.py
    """
    input_file = Path(ACCOUNTS_FILE).expanduser().resolve()
    output_dir = Path(EXPORT_DIR).expanduser().resolve()

    if not input_file.exists():
        raise FileNotFoundError(f"找不到账号文件: {input_file}")

    print(f"[*] 正在从 {input_file} 导出单账号认证文件...")
    exported_files = export_accounts_for_upload(input_file, output_dir)
    print(f"[+] 已准备 {len(exported_files)} 个认证文件，目录: {output_dir}")

    session = make_session()
    existing_names: set[str] = set()
    if SKIP_IF_EXISTS:
        print("[*] 正在读取 CLIProxyAPI 现有认证文件列表...")
        existing_names = get_existing_auth_file_names(session)
        print(f"[+] 远端当前已有 {len(existing_names)} 个认证文件")

    uploaded = 0
    skipped = 0
    failed = 0

    for index, file_path in enumerate(exported_files, start=1):
        file_name = file_path.name

        if SKIP_IF_EXISTS and file_name in existing_names:
            skipped += 1
            print(f"[=] 跳过已存在文件 ({index}/{len(exported_files)}): {file_name}")
            continue

        try:
            upload_auth_file(session, file_path)
            uploaded += 1
            print(f"[+] 上传成功 ({index}/{len(exported_files)}): {file_name}")
        except Exception as exc:
            failed += 1
            print(f"[-] 上传失败 ({index}/{len(exported_files)}): {file_name} -> {exc}")

    print("\n[*] 上传完成")
    print(f"[+] 成功上传: {uploaded}")
    print(f"[=] 跳过已存在: {skipped}")
    print(f"[-] 上传失败: {failed}")


if __name__ == "__main__":
    upload_local_accounts_to_cpa()
