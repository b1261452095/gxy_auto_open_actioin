import base64
import hashlib
import hmac
import os
import time
import urllib.parse
import requests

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


def power_on(headers, host_id):
    url = f"{BASE_URL}/v1/hosts/{host_id}/module/on"
    return safe_json(requests.put(url, headers=headers, timeout=10))


def is_powered_off(status_resp):
    raw_text = str(status_resp.get("data", "")).lower()
    return any(flag in raw_text for flag in ["off", "stopped", "shutoff", "shutdown"])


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
    else:
        print(f"[{host_id}] 运行正常，无需操作。")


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