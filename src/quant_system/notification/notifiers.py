from __future__ import annotations

import json
import logging
import smtplib
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import requests

from quant_system.clock import iso_now


@dataclass(frozen=True)
class Notification:
    event: str
    level: str
    message: str
    details: dict[str, Any]
    created_at: str


class Notifier(ABC):
    @abstractmethod
    def send(self, notification: Notification) -> None:
        raise NotImplementedError


class ConsoleNotifier(Notifier):
    def send(self, notification: Notification) -> None:
        print(f"[{notification.level}] {notification.event}: {notification.message}")


class FileNotifier(Notifier):
    def __init__(self, path: Path) -> None:
        self.path = path

    def send(self, notification: Notification) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(asdict(notification), ensure_ascii=False) + "\n")


class WebhookNotifier(Notifier):
    def __init__(self, url: str, timeout: int = 5) -> None:
        self.url, self.timeout = url, timeout

    def send(self, notification: Notification) -> None:
        response = requests.post(self.url, json=asdict(notification), timeout=self.timeout)
        response.raise_for_status()


class EmailNotifier(Notifier):
    def __init__(self, host: str, port: int, username: str, password: str, recipient: str) -> None:
        self.host, self.port, self.username, self.password, self.recipient = (
            host,
            port,
            username,
            password,
            recipient,
        )

    def send(self, notification: Notification) -> None:
        message = EmailMessage()
        message["Subject"] = f"[quant_system] {notification.event}"
        message["From"], message["To"] = self.username, self.recipient
        message.set_content(
            notification.message
            + "\n"
            + json.dumps(notification.details, ensure_ascii=False, indent=2)
        )
        with smtplib.SMTP_SSL(self.host, self.port, timeout=10) as client:
            client.login(self.username, self.password)
            client.send_message(message)


class NotificationManager:
    def __init__(self, notifiers: list[Notifier]) -> None:
        self.notifiers = notifiers
        self.logger = logging.getLogger("error")

    def notify(self, event: str, message: str, level: str = "INFO", **details: Any) -> None:
        notification = Notification(event, level, message, details, iso_now())
        for notifier in self.notifiers:
            try:
                notifier.send(notification)
            except Exception as exc:
                self.logger.error(
                    "notifier failed notifier=%s error=%r", type(notifier).__name__, exc
                )
