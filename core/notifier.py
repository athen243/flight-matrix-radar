"""消息推送：支持 Server酱（sct.ftqq.com）与 PushPlus（pushplus.plus，免费每日200条微信推送）。"""
import json
import logging
import os
import urllib.parse
import urllib.request
from typing import List, Optional


class ServerChanNotifier:
    """Server 酱·Turbo 版：https://sct.ftqq.com/（免费每日 5 条）"""

    ENDPOINT_TPL = "https://sctapi.ftqq.com/{key}.send"

    def __init__(self, send_key: str, logger: logging.Logger, channel: Optional[str] = None):
        self.send_key = send_key.strip()
        self.logger = logger
        self.channel = channel

    def send(self, title: str, desp: str = "") -> bool:
        if not self.send_key:
            return False
        url = self.ENDPOINT_TPL.format(key=self.send_key)
        payload = {"title": title[:60], "desp": desp[:32000]}
        if self.channel:
            payload["channel"] = self.channel
        data = urllib.parse.urlencode(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = resp.read().decode("utf-8", "ignore")
                obj = json.loads(body)
                if obj.get("code", -1) == 0:
                    self.logger.info("Server酱 推送成功: %s", title)
                    return True
                self.logger.warning("Server酱 推送失败: %s", body[:200])
                return False
        except Exception as e:
            self.logger.warning("Server酱 推送异常: %s", e)
            return False


class PushPlusNotifier:
    """PushPlus 微信推送：https://www.pushplus.plus/（公众号扫码领 Token，免费每日 200 条）"""

    ENDPOINT = "https://www.pushplus.plus/send"

    def __init__(self, token: str, logger: logging.Logger):
        self.token = token.strip()
        self.logger = logger

    def send(self, title: str, desp: str = "") -> bool:
        if not self.token:
            return False
        payload = json.dumps({
            "token": self.token,
            "title": title[:80],
            "content": desp[:32000],
            "template": "markdown",
        }).encode("utf-8")
        req = urllib.request.Request(
            self.ENDPOINT, data=payload, method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = resp.read().decode("utf-8", "ignore")
                obj = json.loads(body)
                if obj.get("code") == 200:
                    self.logger.info("PushPlus 推送成功: %s", title)
                    return True
                self.logger.warning("PushPlus 推送失败: %s", body[:200])
                return False
        except Exception as e:
            self.logger.warning("PushPlus 推送异常: %s", e)
            return False


class MultiNotifier:
    def __init__(self, notifiers: List):
        self.notifiers = notifiers

    def send(self, title: str, desp: str = "") -> bool:
        results = [n.send(title, desp) for n in self.notifiers]
        return any(results)


def build_notifier(cfg: Optional[dict], logger: logging.Logger):
    cfg = cfg or {}
    notifiers = []

    # 兼容环境变量（GitHub Actions Secrets）与 config.yaml
    sc_cfg = cfg.get("serverchan") or {}
    sc_key = (
        os.environ.get("SERVERCHAN_SEND_KEY")
        or os.environ.get("SERVERCHAN_KEY")
        or sc_cfg.get("send_key")
        or ""
    ).strip()
    if sc_key and sc_cfg.get("enabled", True):
        notifiers.append(ServerChanNotifier(sc_key, logger, sc_cfg.get("channel")))

    pp_cfg = cfg.get("pushplus") or {}
    pp_token = (
        os.environ.get("PUSHPLUS_TOKEN")
        or pp_cfg.get("token")
        or ""
    ).strip()
    if pp_token and pp_cfg.get("enabled", True):
        notifiers.append(PushPlusNotifier(pp_token, logger))

    if not notifiers:
        return None
    return notifiers[0] if len(notifiers) == 1 else MultiNotifier(notifiers)
