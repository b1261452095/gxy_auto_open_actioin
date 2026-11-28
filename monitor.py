import base64
import hashlib
import hmac
import os
import time
import urllib.parse
import requests

# 从 GitHub Secrets (环境变量) 读取配置
BASE_URL = "https://www.guanxingyun.com"
ACCOUNT = os.environ["GXY_ACCOUNT"]
API_KEY = os.environ["GXY_API_KEY"]
HOST_ID = os.environ["GXY_HOST_ID"]

SERVERCHAN_SENDKEY = os.environ.get("SERVERCHAN_SENDKEY", "")
DINGTALK_WEBHOOK = os.environ.get("DINGTALK_WEBHOOK", "")
DINGTALK_SECRET = os.environ.get("DINGTALK_SECRET", "")


def send_serverchan(title, content):
    if not SERVERCHAN_SENDKEY:
        return
    url = f"https://sctapi.ftqq.com/{SERVERCHAN_SENDKEY}.send"
    resp = requests.post(url, data={"title": title, "desp": content}, timeout=10)
    print(f"[NOTIFY] Server酱推送结果: {resp.text}")


def send_dingtalk(title, content):
    if not DINGTALK_WEBHOOK:
        return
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


def notify(title, content):
    send_serverchan(title, content)
    send_dingtalk(title, content)


def get_headers():
    resp = requests.post(
        f"{BASE_URL}/v1/login_api",
        json={"account": ACCOUNT, "password": API_KEY},
        timeout=10,
    ).json()
    if resp.get("status") == 200 and resp.get("jwt"):
        return {
            "authorization": f"JWT {resp['jwt']}",
            "Content-Type": "application/json",
        }
    raise RuntimeError(f"获取 JWT 失败: {resp}")


def check_power_status(headers):
    url = f"{BASE_URL}/v1/hosts/{HOST_ID}/module/status"
    return requests.get(url, params={"type": "host"}, headers=headers, timeout=10).json()


def power_on(headers):
    url = f"{BASE_URL}/v1/hosts/{HOST_ID}/module/on"
    return requests.put(url, headers=headers, timeout=10).json()


def is_powered_off(status_resp):
    raw_text = str(status_resp.get("data", "")).lower()
    return any(flag in raw_text for flag in ["off", "stopped", "shutoff", "shutdown"])


def main():
    headers = get_headers()
    res = check_power_status(headers)
    print(f"[INFO] 首次状态查询: {res}")

    if res.get("status") == 200 and is_powered_off(res):
        print("[WARN] 检测到关机，等待 15 秒后二次确认...")
        time.sleep(15)
        res_retry = check_power_status(headers)
        print(f"[INFO] 二次状态查询: {res_retry}")

        if res_retry.get("status") == 200 and is_powered_off(res_retry):
            on_resp = power_on(headers)
            print(f"[ACTION] 开机指令返回: {on_resp}")
            now_str = time.strftime("%Y-%m-%d %H:%M:%S (UTC)", time.gmtime())
            msg = (
                f"- **触发时间**：{now_str}\n"
                f"- **主机 ID**：`{HOST_ID}`\n"
                f"- **开机接口返回**：`{on_resp}`"
            )
            notify("观星云服务器异常关机，已触发自动开机", msg)
    else:
        print("[OK] 服务器运行正常，无需操作。")


if __name__ == "__main__":
    main()