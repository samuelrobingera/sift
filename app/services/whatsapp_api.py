"""
WhatsApp Cloud API Client
--------------------------
Thin wrapper around Meta's WhatsApp Business Cloud API v19.
Handles text messages, interactive button messages, and media replies.

Docs: https://developers.facebook.com/docs/whatsapp/cloud-api
"""

import logging
from typing import Optional

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

WA_BASE = f"https://graph.facebook.com/{settings.whatsapp_api_version}"


class WhatsAppClient:
    def __init__(
        self,
        phone_number_id: Optional[str] = None,
        access_token: Optional[str] = None,
    ):
        self.phone_number_id = phone_number_id or settings.whatsapp_demo_phone_number_id
        self.access_token    = access_token    or settings.whatsapp_demo_access_token

    # ── Public methods ────────────────────────────────────────────────────────

    async def send_text(self, to: str, body: str) -> dict:
        """Send a plain text message."""
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "text",
            "text": {"preview_url": False, "body": body},
        }
        return await self._post(payload)

    async def send_buttons(
        self,
        to: str,
        body: str,
        buttons: list[dict],
        header: Optional[str] = None,
        footer: Optional[str] = None,
    ) -> dict:
        """
        Send an interactive message with reply buttons (max 3).

        buttons format: [{"id": "btn_id", "title": "Button label"}, ...]
        """
        interactive: dict = {
            "type": "button",
            "body": {"text": body},
            "action": {
                "buttons": [
                    {"type": "reply", "reply": {"id": b["id"], "title": b["title"]}}
                    for b in buttons[:3]
                ]
            },
        }
        if header:
            interactive["header"] = {"type": "text", "text": header}
        if footer:
            interactive["footer"] = {"text": footer}

        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "interactive",
            "interactive": interactive,
        }
        return await self._post(payload)

    async def send_template(
        self,
        to: str,
        template_name: str,
        language_code: str = "en_US",
        components: Optional[list] = None,
    ) -> dict:
        """Send an approved WhatsApp template message (e.g. for first outreach)."""
        payload = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": language_code},
                "components": components or [],
            },
        }
        return await self._post(payload)

    async def mark_as_read(self, message_id: str) -> dict:
        """Mark a message as read (shows double blue tick)."""
        payload = {
            "messaging_product": "whatsapp",
            "status": "read",
            "message_id": message_id,
        }
        return await self._post(payload)

    async def get_media_url(self, media_id: str) -> Optional[str]:
        """Resolve a WhatsApp media ID to a download URL."""
        url = f"{WA_BASE}/{media_id}"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=self._headers())
            if resp.status_code == 200:
                return resp.json().get("url")
        return None

    # ── Internal ──────────────────────────────────────────────────────────────

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }

    async def _post(self, payload: dict) -> dict:
        url = f"{WA_BASE}/{self.phone_number_id}/messages"
        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                resp = await client.post(url, json=payload, headers=self._headers())
                data = resp.json()
                if resp.status_code not in (200, 201):
                    logger.error("WhatsApp API error %s: %s", resp.status_code, data)
                else:
                    logger.debug("WhatsApp message sent: %s", data)
                return data
            except httpx.RequestError as exc:
                logger.exception("WhatsApp HTTP error: %s", exc)
                return {"error": str(exc)}


# ── Webhook payload parsers ───────────────────────────────────────────────────

def extract_inbound(payload: dict) -> Optional[dict]:
    """
    Parse a Meta webhook POST body and return a normalised message dict, or None.

    Returns:
        {
            "from":       "+447700900123",
            "message_id": "wamid.xxx",
            "type":       "text" | "document" | "image" | "interactive",
            "text":       "...",
            "media_id":   "...",    # if document/image
            "button_id":  "...",    # if interactive reply
            "phone_number_id": "...",  # recipient (your number)
        }
    """
    try:
        entry   = payload["entry"][0]
        changes = entry["changes"][0]
        value   = changes["value"]

        phone_number_id = value.get("metadata", {}).get("phone_number_id", "")
        messages        = value.get("messages", [])

        if not messages:
            return None

        msg  = messages[0]
        from_number  = msg["from"]
        message_id   = msg["id"]
        msg_type     = msg["type"]

        result = {
            "from":            from_number,
            "message_id":      message_id,
            "type":            msg_type,
            "text":            "",
            "media_id":        None,
            "button_id":       None,
            "phone_number_id": phone_number_id,
        }

        if msg_type == "text":
            result["text"] = msg.get("text", {}).get("body", "")

        elif msg_type in ("document", "image", "audio", "video"):
            media = msg.get(msg_type, {})
            result["media_id"] = media.get("id")
            result["text"]     = media.get("filename", "")

        elif msg_type == "interactive":
            interactive = msg.get("interactive", {})
            sub_type    = interactive.get("type")
            if sub_type == "button_reply":
                reply = interactive["button_reply"]
                result["button_id"] = reply.get("id")
                result["text"]      = reply.get("title", "")
            elif sub_type == "list_reply":
                reply = interactive["list_reply"]
                result["button_id"] = reply.get("id")
                result["text"]      = reply.get("title", "")

        return result

    except (KeyError, IndexError, TypeError) as exc:
        logger.warning("Failed to parse WhatsApp payload: %s | %s", exc, payload)
        return None