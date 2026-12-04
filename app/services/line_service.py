import logging
import time

import requests
from typing import List
from app.config import LINE_CHANNEL_ACCESS_TOKEN, LINE_API_URL
from app.services import line_pause

LINE_REPLY_URL = "https://api.line.me/v2/bot/message/reply"
MAX_REPLY_MESSAGES = 5
REPLY_TIMEOUT_SECONDS = 10
QUOTA_URL = "https://api.line.me/v2/bot/message/quota"
QUOTA_CONSUMPTION_URL = "https://api.line.me/v2/bot/message/quota/consumption"
QUOTA_TIMEOUT_SECONDS = 10
QUOTA_CACHE_SECONDS = 300
LINE_LOADING_URL = "https://api.line.me/v2/bot/chat/loading/start"
LINE_CONTENT_URL = "https://api-data.line.me/v2/bot/message/{message_id}/content"
LOADING_TIMEOUT_SECONDS = 10
CONTENT_TIMEOUT_SECONDS = 30
CONTENT_CHUNK_BYTES = 65536

log = logging.getLogger(__name__)


def verification_success_text(patient_name: str) -> str:
    return (
        f"✅ 驗證成功！\n"
        f"您已被設為 {patient_name} 的家人聯絡人。\n"
        f"當有重要健康提醒時，您將收到通知。"
    )


def missed_dose_alert_text(patient_name: str, medication_name: str, scheduled_time: str, offline: bool = False) -> str:
    text = (
        f"⚠️ 用藥提醒\n"
        f"{patient_name} 錯過了預定用藥\n"
        f"藥物：\n{medication_name}\n"
        f"預定時間：{scheduled_time}\n"
        + ("（這段時間系統離線，沒能及時提醒。）\n" if offline else "")
        + (f"（管理員已暫停 LINE 用藥提醒，{patient_name} 沒有收到 LINE 提醒。）\n"
           if line_pause.state()["paused"] else "") +
        f"請關心確認狀況。"
    )
    return text


def emotion_alert_text(patient_name: str, emotion: str, score: float) -> str:
    text = (
        f"💙 情緒提醒\n"
        f"{patient_name} 今天的情緒較低落\n"
        f"檢測結果: {emotion} ({score:.0%})\n"
        f"請多加關心。"
    )
    return text


def weekly_summary_text(patient_name: str, adherence: float, emotion_summary: str) -> str:
    text = (
        f"📊 每週健康摘要\n"
        f"{patient_name} 本週用藥順從率: {adherence:.0%}\n"
        f"情緒狀態: {emotion_summary}\n"
        f"保持健康！"
    )
    return text


class LineService:
    """LINE Messaging API wrapper for sending notifications to family contacts."""

    _instance: "LineService | None" = None
    _available: bool = False

    def __init__(self):
        if LINE_CHANNEL_ACCESS_TOKEN:
            LineService._available = True
            print("[LINE] Service initialized")
        else:
            LineService._available = False
            print("[LINE] CHANNEL_ACCESS_TOKEN not set — notifications disabled")

    @classmethod
    def get_instance(cls) -> "LineService":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def send_text(self, to: str, message: str, *, kind: str) -> dict:
        """Send a text message to a LINE user by their user ID."""
        if line_pause.blocks(kind):
            return {"sent": False, "paused": True, "error": "reminders_paused"}
        if not LineService._available:
            return {"sent": False, "error": "LINE not configured"}

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {LINE_CHANNEL_ACCESS_TOKEN}",
        }
        payload = {
            "to": to,
            "messages": [{"type": "text", "text": message}],
        }
        try:
            resp = requests.post(LINE_API_URL, json=payload, headers=headers, timeout=30)
            if resp.status_code == 200:
                return {"sent": True, "message_id": resp.headers.get("x-line-request-id", "")}
            return {"sent": False, "error": f"LINE API {resp.status_code}: {resp.text}"}
        except Exception as exc:
            return {"sent": False, "error": str(exc)}

    def reply_messages(self, reply_token: str, messages: list[dict]) -> dict:
        """Answer an event with its reply token (free, not counted in the monthly quota).

        Status is 'accepted' on 2xx, 'invalid_token' on 400 (used up, expired or wrong), else 'failed'.
        Never raises, and never puts the token, the text or a LINE user id into its result.
        """
        if not LineService._available:
            return {"status": "failed", "http_status": None, "request_id": None, "error": "LINE not configured"}
        if not reply_token or not messages or len(messages) > MAX_REPLY_MESSAGES:
            return {"status": "failed", "http_status": None, "request_id": None, "error": "bad_reply_request"}
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {LINE_CHANNEL_ACCESS_TOKEN}",
        }
        try:
            resp = requests.post(LINE_REPLY_URL, json={"replyToken": reply_token, "messages": messages},
                                 headers=headers, timeout=REPLY_TIMEOUT_SECONDS)
        except Exception as exc:
            return {"status": "failed", "http_status": None, "request_id": None, "error": type(exc).__name__}
        request_id = resp.headers.get("x-line-request-id") or None
        if 200 <= resp.status_code < 300:
            return {"status": "accepted", "http_status": resp.status_code, "request_id": request_id, "error": None}
        status = "invalid_token" if resp.status_code == 400 else "failed"
        return {"status": status, "http_status": resp.status_code, "request_id": request_id,
                "error": f"LINE reply {resp.status_code}"}

    def start_loading(self, chat_id: str, seconds: int = 60) -> bool:
        """Show LINE's loading animation in a one-to-one chat (5 to 60 seconds, multiples of 5).

        True when LINE accepted it. Never raises. A failure logs only LINE's HTTP status or the exception's class
        name, never the chat id or the token.
        """
        if not LineService._available or not chat_id:
            return False
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {LINE_CHANNEL_ACCESS_TOKEN}",
        }
        try:
            resp = requests.post(LINE_LOADING_URL, json={"chatId": chat_id, "loadingSeconds": seconds},
                                 headers=headers, timeout=LOADING_TIMEOUT_SECONDS)
        except Exception as exc:
            log.warning("[LINE] loading animation failed: %s", type(exc).__name__)
            return False
        if not 200 <= resp.status_code < 300:
            log.warning("[LINE] loading animation failed: %s", resp.status_code)
            return False
        return True

    def get_content(self, message_id: str, max_bytes: int) -> "tuple[str, bytes | None]":
        """Download a message's content (a photo) as ("ok", bytes), ("too_large", None) or ("failed", None).

        Reads the stream only until max_bytes + 1, so an oversized file is never held whole.
        Never raises. A failure logs only LINE's HTTP status or the exception's class name, never the URL, the
        message id or the token.
        """
        if not LineService._available or not message_id:
            return "failed", None
        headers = {"Authorization": f"Bearer {LINE_CHANNEL_ACCESS_TOKEN}"}
        resp = None
        try:
            resp = requests.get(LINE_CONTENT_URL.format(message_id=message_id), headers=headers,
                                stream=True, timeout=CONTENT_TIMEOUT_SECONDS)
            if resp.status_code != 200:
                log.warning("[LINE] content download failed: %s", resp.status_code)
                return "failed", None
            data = bytearray()
            for chunk in resp.iter_content(chunk_size=CONTENT_CHUNK_BYTES):
                data += chunk
                if len(data) > max_bytes:
                    return "too_large", None
            return "ok", bytes(data)
        except Exception as exc:
            log.warning("[LINE] content download failed: %s", type(exc).__name__)
            return "failed", None
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass

    _quota_cache: "tuple[float, dict] | None" = None

    def quota(self) -> dict:
        """This month's push limit and use: {"limit": int | None, "used": int | None, "error": str | None}.

        limit None with error None means unlimited. A good answer is cached QUOTA_CACHE_SECONDS; a failure is not.
        Never raises, and never puts the token or a response body into its result.
        """
        if not LineService._available:
            return {"limit": None, "used": None, "error": "line_unavailable"}
        cached = LineService._quota_cache
        if cached and time.monotonic() - cached[0] < QUOTA_CACHE_SECONDS:
            return dict(cached[1])
        headers = {"Authorization": f"Bearer {LINE_CHANNEL_ACCESS_TOKEN}"}
        try:
            first = requests.get(QUOTA_URL, headers=headers, timeout=QUOTA_TIMEOUT_SECONDS)
            if not 200 <= first.status_code < 300:
                return {"limit": None, "used": None, "error": f"http_{first.status_code}"}
            second = requests.get(QUOTA_CONSUMPTION_URL, headers=headers, timeout=QUOTA_TIMEOUT_SECONDS)
            if not 200 <= second.status_code < 300:
                return {"limit": None, "used": None, "error": f"http_{second.status_code}"}
        except Exception:
            return {"limit": None, "used": None, "error": "request_failed"}
        try:
            quota, usage = first.json(), second.json()
            used = usage["totalUsage"]
            if quota["type"] == "limited":
                limit = quota["value"]
            elif quota["type"] == "none":
                limit = None
            else:
                raise ValueError(quota["type"])
            if not isinstance(used, int) or isinstance(used, bool) or (
                    limit is not None and (not isinstance(limit, int) or isinstance(limit, bool))):
                raise ValueError("not a number")
        except (ValueError, KeyError, TypeError):
            return {"limit": None, "used": None, "error": "bad_response"}
        result = {"limit": limit, "used": used, "error": None}
        LineService._quota_cache = (time.monotonic(), result)
        return dict(result)

    def reply_text(self, reply_token: str | None, to: str, message: str) -> dict:
        """Reply with the event's token; on anything but 'accepted' (or without a token) push instead."""
        if reply_token:
            result = self.reply_messages(reply_token, [{"type": "text", "text": message}])
            if result.get("status") == "accepted":
                return {"sent": True, "replied": True, "message_id": result.get("request_id") or ""}
        return self.send_text(to, message, kind=line_pause.OTHER)

    def push_messages(self, to: str, messages: list[dict], retry_key: str, *, kind: str) -> dict:
        """Push up to five messages with an idempotency key (used by the outbox dispatcher).

        LINE answers 409 when a request with the same X-Line-Retry-Key was
        already accepted, so a duplicate counts as accepted by the caller.
        """
        if line_pause.blocks(kind):
            return {"status": "paused", "http_status": None, "request_id": None, "error": "reminders_paused"}
        if not LineService._available:
            return {"status": "disabled", "http_status": None, "request_id": None, "error": "LINE not configured"}

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {LINE_CHANNEL_ACCESS_TOKEN}",
            "X-Line-Retry-Key": retry_key,
        }
        try:
            resp = requests.post(LINE_API_URL, json={"to": to, "messages": messages}, headers=headers, timeout=30)
        except Exception as exc:
            return {"status": "failed", "http_status": None, "request_id": None, "error": str(exc)}
        request_id = resp.headers.get("x-line-request-id") or None
        if 200 <= resp.status_code < 300:
            return {"status": "accepted", "http_status": resp.status_code, "request_id": request_id, "error": None}
        if resp.status_code == 409:
            accepted_id = resp.headers.get("x-line-accepted-request-id") or request_id
            return {"status": "duplicate", "http_status": 409, "request_id": accepted_id, "error": None}
        return {"status": "failed", "http_status": resp.status_code, "request_id": request_id,
                "error": f"LINE API {resp.status_code}: {resp.text[:500]}"}

    def send_missed_dose_alert(self, to: str, patient_name: str, medication_name: str, scheduled_time: str,
                               offline: bool = False) -> dict:
        # offline: missed while the system was down, so no reminder went out (missed_dose_job.missed_offline)
        return self.send_text(to, missed_dose_alert_text(patient_name, medication_name, scheduled_time, offline), kind=line_pause.OTHER)

    def send_taken_confirmation(self, to: str, patient_name: str, medication_names: str, slot_time: str) -> dict:
        text = (
            f"✅ 用藥完成通知\n"
            f"{patient_name} 已服用 {slot_time} 的藥物：\n"
            f"{medication_names}\n"
            f"感謝您的關心。"
        )
        return self.send_text(to, text, kind=line_pause.OTHER)

    def send_emotion_alert(self, to: str, patient_name: str, emotion: str, score: float) -> dict:
        return self.send_text(to, emotion_alert_text(patient_name, emotion, score), kind=line_pause.OTHER)

    def send_weekly_summary(self, to: str, patient_name: str, adherence: float, emotion_summary: str) -> dict:
        return self.send_text(to, weekly_summary_text(patient_name, adherence, emotion_summary), kind=line_pause.OTHER)

    def send_test_notification(self, to: str, patient_name: str) -> dict:
        text = (
            f"🔔 測試通知 / Test Notification\n"
            f"如果您看到這則訊息，代表您的 LINE 已成功連結為 {patient_name} 的家人聯絡人。\n"
            f"If you can see this message, your LINE is synced as a family contact of {patient_name}."
        )
        return self.send_text(to, text, kind=line_pause.OTHER)

    def send_verification_success(self, to: str, patient_name: str) -> dict:
        return self.send_text(to, verification_success_text(patient_name), kind=line_pause.OTHER)

    def send_sync_success_to_patient(self, to: str, contact_name: str) -> dict:
        text = (
            f"✅ 成功連結！\n"
            f"{contact_name} 已成功與您同步，\n"
            f"現在可以接收您的健康提醒通知。"
        )
        return self.send_text(to, text, kind=line_pause.OTHER)
