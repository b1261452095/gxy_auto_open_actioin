import base64
import hashlib
import hmac
import os
import socket
import time
import urllib.parse
import requests


def load_dotenv(path=".env"):
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), path)
    if not os.path.isfile(env_path):
        return
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k:
                os.environ.setdefault(k, v)


load_dotenv()

# 从 GitHub Secrets 读取配置
BASE_URL = "https://www.guanxingyun.com"
ACCOUNT = os.environ.get("GXY_ACCOUNT") or ""
API_KEY = os.environ.get("GXY_API_KEY") or ""
# 支持逗号分隔多个主机 ID，例如 "27854,39907"
HOST_ID = os.environ.get("GXY_HOST_ID") or ""
HOST_IDS = [h.strip() for h in HOST_ID.split(",") if h.strip()]

SERVERCHAN_SENDKEY = os.environ.get("SERVERCHAN_SENDKEY") or ""
DINGTALK_WEBHOOK = os.environ.get("DINGTALK_WEBHOOK") or ""
DINGTALK_SECRET = os.environ.get("DINGTALK_SECRET") or ""

# 可选：探活目标映射，逗号分隔，例如 "27854=1.2.3.4:22,39907=http://1.2.3.5:8080/health"
# 设为 "27854=auto" 时自动读取 /v1/hosts/:id 的 dedicatedip 和 port 做 TCP 探测
def get_int_env(name, default, min_value=1):
    raw = os.environ.get(name) or ""
    if not raw.strip():
        return default
    try:
        return max(min_value, int(raw.strip()))
    except ValueError:
        print(f"[WARN] 环境变量 {name}={raw!r} 无效，使用默认值 {default}")
        return default


PROBE_MAP_RAW = (
    os.environ.get("GXY_PROBE_MAP")
    or "27854=http://154.217.234.153:24320/d18e536554"
)
PROBE_RETRIES = get_int_env("GXY_PROBE_RETRIES", 3, 1)
PROBE_INTERVAL = get_int_env("GXY_PROBE_INTERVAL", 60, 0)
PROBE_TIMEOUT = get_int_env("GXY_PROBE_TIMEOUT", 5, 1)


def parse_probe_map(raw):
    result = {}
    for item in raw.split(","):
        item = item.strip()
        if "=" in item:
            k, v = item.split("=", 1)
            if k.strip() and v.strip():
                result[k.strip()] = v.strip()
    return result


PROBE_MAP = parse_probe_map(PROBE_MAP_RAW)


def safe_json(resp):
    try:
        return resp.json()
    except ValueError:
        raise RuntimeError(f"非 JSON 响应 (HTTP {resp.status_code}): {resp.text[:200]}")


def send_serverchan(title, content):
    if not SERVERCHAN_SENDKEY:
        return
    try:
        url = f"https://sctapi.ftqq.com/{SERVERCHAN_SENDKEY}.send"
        resp = requests.post(url, data={"title": title, "desp": content}, timeout=10)
        print(f"[NOTIFY] Server酱推送结果: {resp.text}")
    except Exception as e:
        print(f"[ERROR] Server酱推送失败: {e}")


def send_dingtalk(title, content):
    if not DINGTALK_WEBHOOK:
        return
    try:
        url = DINGTALK_WEBHOOK
        if DINGTALK_SECRET:
            timestamp = str(round(time.time() * 1000))
            string_to_sign = f"{timestamp}\n{DINGTALK_SECRET}"
            hmac_code = hmac.new(
                DINGTALK_SECRET.encode("utf-8"),
                string_to_sign.encode("utf-8"),
                digestmod=hashlib.sha256,
            ).digest()
            sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
            url = f"{url}&timestamp={timestamp}&sign={sign}"

        payload = {
            "msgtype": "markdown",
            "markdown": {"title": title, "text": f"### {title}\n\n{content}"},
        }
        resp = requests.post(url, json=payload, timeout=10)
        print(f"[NOTIFY] 钉钉推送结果: {resp.text}")
    except Exception as e:
        print(f"[ERROR] 钉钉推送失败: {e}")


def notify(title, content):
    send_serverchan(title, content)
    send_dingtalk(title, content)


def get_headers():
    resp = safe_json(
        requests.post(
            f"{BASE_URL}/v1/login_api",
            json={"account": ACCOUNT, "password": API_KEY},
            timeout=10,
        )
    )
    if resp.get("status") == 200 and resp.get("jwt"):
        return {
            "authorization": f"JWT {resp['jwt']}",
            "Content-Type": "application/json",
        }
    raise RuntimeError(f"获取 JWT 失败: {resp}")


def check_power_status(headers, host_id):
    url = f"{BASE_URL}/v1/hosts/{host_id}/module/status"
    return safe_json(
        requests.get(url, params={"type": "host"}, headers=headers, timeout=10)
    )


def call_module_action(headers, host_id, action):
    url = f"{BASE_URL}/v1/hosts/{host_id}/module/{action}"
    return safe_json(requests.put(url, headers=headers, timeout=10))


def power_on(headers, host_id):
    return call_module_action(headers, host_id, "on")


def get_host_detail(headers, host_id):
    url = f"{BASE_URL}/v1/hosts/{host_id}"
    return safe_json(requests.get(url, headers=headers, timeout=10))


def get_supported_actions(headers, host_id):
    url = f"{BASE_URL}/v1/hosts/{host_id}/module"
    res = safe_json(requests.get(url, headers=headers, timeout=10))
    if res.get("status") != 200 or not isinstance(res.get("data"), list):
        return set()
    return {item.get("function") for item in res["data"] if isinstance(item, dict)}


def hard_reboot(headers, host_id):
    actions = get_supported_actions(headers, host_id)
    if not actions or "hard_reboot" in actions:
        return "hard_reboot", call_module_action(headers, host_id, "hard_reboot")
    if "hard_off" in actions:
        off_resp = call_module_action(headers, host_id, "hard_off")
        time.sleep(8)
        on_resp = call_module_action(headers, host_id, "on")
        return "hard_off+on", {"hard_off": off_resp, "on": on_resp}
    if "reboot" in actions:
        return "reboot", call_module_action(headers, host_id, "reboot")
    raise RuntimeError(f"主机不支持重启操作，可用操作: {sorted(actions)}")


def resolve_probe_target(headers, host_id):
    target = PROBE_MAP.get(host_id, "")
    if not target or target.lower() != "auto":
        return target
    detail = get_host_detail(headers, host_id)
    if detail.get("status") != 200 or not isinstance(detail.get("data"), dict):
        raise RuntimeError(f"获取主机详情失败: {detail}")
    data = detail["data"]
    if isinstance(data.get("host"), dict):
        data = data["host"]
    status = data.get("domainstatus")
    if status and status != "Active":
        print(f"[{host_id}] 主机状态为 {status}，跳过探活。")
        return ""
    ip = data.get("dedicatedip")
    port = data.get("port")
    if not ip or not port:
        raise RuntimeError(f"主机详情缺少 dedicatedip/port，请手动配置 GXY_PROBE_MAP")
    return f"{ip}:{port}"


def probe_once(target):
    if target.startswith(("http://", "https://")):
        resp = requests.get(target, timeout=PROBE_TIMEOUT)
        if resp.status_code >= 500:
            raise RuntimeError(f"HTTP {resp.status_code}")
        return
    host, port_str = target.rsplit(":", 1)
    with socket.create_connection((host.strip("[]"), int(port_str)), timeout=PROBE_TIMEOUT):
        return


def is_host_alive(host_id, target):
    last_err = ""
    for attempt in range(1, PROBE_RETRIES + 1):
        try:
            probe_once(target)
            return True, ""
        except Exception as e:
            last_err = str(e)
            print(f"[{host_id}] 探活失败 ({attempt}/{PROBE_RETRIES}) {target}: {last_err}")
            if attempt < PROBE_RETRIES:
                time.sleep(PROBE_INTERVAL)
    return False, last_err


def extract_power_state(status_resp):
    data = status_resp.get("data", "")
    if isinstance(data, dict):
        return str(data.get("status", "")).strip().lower()
    return str(data).strip().lower()


def is_powered_off(status_resp):
    state = extract_power_state(status_resp)
    return state in {"off", "stopped", "shutoff", "shutdown"}


def is_powered_on(status_resp):
    state = extract_power_state(status_resp)
    return state in {"on", "running"}


def check_single_host(headers, host_id):
    print(f"--- 开始检查主机 {host_id} ---")
    res = check_power_status(headers, host_id)
    print(f"[{host_id}] 首次状态查询: {res}")

    if res.get("status") != 200:
        raise RuntimeError(f"状态查询接口异常: {res}")

    if is_powered_off(res):
        print(f"[{host_id}] 检测到关机，等待 15 秒后二次确认...")
        time.sleep(15)
        res_retry = check_power_status(headers, host_id)
        print(f"[{host_id}] 二次状态查询: {res_retry}")

        if res_retry.get("status") != 200:
            raise RuntimeError(f"二次状态查询接口异常: {res_retry}")

        if is_powered_off(res_retry):
            on_resp = power_on(headers, host_id)
            print(f"[{host_id}] 开机指令返回: {on_resp}")
            now_str = time.strftime("%Y-%m-%d %H:%M:%S (UTC)", time.gmtime())
            msg = (
                f"- **触发时间**：{now_str}\n"
                f"- **主机 ID**：`{host_id}`\n"
                f"- **开机接口返回**：`{on_resp}`"
            )
            notify(f"观星云服务器 ({host_id}) 异常关机，已触发自动开机", msg)
    elif is_powered_on(res):
        target = resolve_probe_target(headers, host_id)
        if not target:
            print(f"[{host_id}] 电源正常，未配置探活，无需操作。")
            return
        alive, err = is_host_alive(host_id, target)
        if alive:
            print(f"[{host_id}] 电源正常，探活通过 ({target})。")
            return
        action, rb_resp = hard_reboot(headers, host_id)
        print(f"[{host_id}] 连续探活失败，已执行 {action}，返回: {rb_resp}")
        now_str = time.strftime("%Y-%m-%d %H:%M:%S (UTC)", time.gmtime())
        msg = (
            f"- **触发时间**：{now_str}\n"
            f"- **主机 ID**：`{host_id}`\n"
            f"- **探活目标**：`{target}`\n"
            f"- **失败原因**：`{err}`\n"
            f"- **执行动作**：`{action}`\n"
            f"- **接口返回**：`{rb_resp}`"
        )
        notify(f"观星云服务器 ({host_id}) 疑似卡死，已触发 {action}", msg)
    else:
        print(f"[{host_id}] 当前状态非开机/关机 ({res.get('data')})，跳过探活与操作。")


def main():
    if not ACCOUNT or not API_KEY or not HOST_IDS:
        print("[ERROR] 缺少必要配置：ACCOUNT / API_KEY / HOST_ID")
        return

    try:
        headers = get_headers()
    except Exception as e:
        print(f"[ERROR] 登录认证失败: {e}")
        notify("观星云监控异常", f"登录认证失败：`{e}`")
        return

    for host_id in HOST_IDS:
        try:
            check_single_host(headers, host_id)
        except Exception as e:
            print(f"[ERROR] 主机 {host_id} 检查异常: {e}")
            notify(f"观星云服务器 ({host_id}) 检查异常", f"错误信息：`{e}`")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"[ERROR] 未捕获异常: {e}")