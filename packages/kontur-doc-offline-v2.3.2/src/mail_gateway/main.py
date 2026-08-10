from __future__ import annotations

import asyncio
import json
import os
import queue
import smtplib
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parseaddr
from pathlib import Path
from typing import Any


DATA_DIR = Path(
    os.getenv("OCR_DATA_DIR", str(Path(__file__).resolve().parents[3] / "data"))
)
MAIL_DIR = DATA_DIR / "mail"
CONFIG_PATH = MAIL_DIR / "mail-settings.json"
STATUS_PATH = MAIL_DIR / "status.json"
INBOX_DIR = MAIL_DIR / "inbox"
OUTBOX_DIR = MAIL_DIR / "outbox"
API_URL = os.getenv("DOCUMENTUM_API_URL", "http://127.0.0.1:8080").rstrip("/")
SUPPORTED = {
    ".pdf", ".docx", ".xlsx", ".pptx", ".odt", ".rtf", ".txt", ".md",
    ".csv", ".tsv", ".json", ".xml", ".html", ".htm", ".log", ".eml",
}


@dataclass
class Settings:
    enabled: bool = True
    listen_host: str = "0.0.0.0"
    listen_port: int = 2525
    recipient: str = "documents@documentum.local"
    sender: str = "documentum@documentum.local"
    relay_host: str = ""
    relay_port: int = 25
    relay_starttls: bool = False
    relay_username: str = ""
    relay_password: str = ""
    max_message_mb: int = 200
    poll_seconds: int = 2
    job_timeout_minutes: int = 180


def load_settings() -> Settings:
    MAIL_DIR.mkdir(parents=True, exist_ok=True)
    defaults = asdict(Settings())
    if CONFIG_PATH.is_file():
        try:
            supplied = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            defaults.update({key: value for key, value in supplied.items() if key in defaults})
        except (OSError, ValueError, TypeError):
            pass
    else:
        CONFIG_PATH.write_text(
            json.dumps(defaults, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return Settings(**defaults)


def write_status(**values: Any) -> None:
    MAIL_DIR.mkdir(parents=True, exist_ok=True)
    current: dict[str, Any] = {}
    if STATUS_PATH.is_file():
        try:
            current = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    current.update(values)
    current["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    temporary = STATUS_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(STATUS_PATH)


def request_json(method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> dict:
    request = urllib.request.Request(
        API_URL + path, data=body, method=method, headers=headers or {"Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.loads(response.read().decode("utf-8"))


def upload(path: Path, endpoint: str, fields: dict[str, str] | None = None) -> dict:
    boundary = "----Documentum" + uuid.uuid4().hex
    parts: list[bytes] = []
    for key, value in (fields or {}).items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode()
        )
    media = "application/pdf" if path.suffix.lower() == ".pdf" else "application/octet-stream"
    parts.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"{path.name}\"\r\nContent-Type: {media}\r\n\r\n"
        ).encode("utf-8") + path.read_bytes() + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return request_json(
        "POST", endpoint, b"".join(parts),
        {"Accept": "application/json", "Content-Type": f"multipart/form-data; boundary={boundary}"},
    )


def wait_job(path: str, timeout_minutes: int, poll_seconds: int) -> dict:
    deadline = time.monotonic() + timeout_minutes * 60
    while time.monotonic() < deadline:
        job = request_json("GET", path)
        if job.get("status") in {"done", "failed", "cancelled", "interrupted"}:
            if job.get("status") != "done":
                raise RuntimeError(job.get("error") or job.get("stage") or "Обработка завершилась ошибкой")
            return job
        time.sleep(max(1, poll_seconds))
    raise TimeoutError("Превышено время ожидания обработки документа")


def download(path: str, destination: Path) -> Path:
    with urllib.request.urlopen(API_URL + path, timeout=300) as response:
        destination.write_bytes(response.read())
    return destination


def safe_stem(filename: str) -> str:
    return "".join(char if char.isalnum() or char in "-_. " else "_" for char in Path(filename).stem)[:80] or "document"


def process_attachment(path: Path, settings: Settings, result_dir: Path) -> list[Path]:
    stem = safe_stem(path.name)
    if path.suffix.lower() == ".pdf":
        job = upload(path, "/api/jobs", {"dpi": "144", "orientation": "false", "unwarping": "false", "summary": "true"})
        job_id = job["id"]
        job = wait_job(f"/api/jobs/{job_id}", settings.job_timeout_minutes, settings.poll_seconds)
        outputs = [
            download(job["output"]["pdf"], result_dir / f"OCR-{stem}.pdf"),
            download(job["output"].get("docx", f"/api/jobs/{job_id}/download/docx"), result_dir / f"OCR-{stem}.docx"),
        ]
        try:
            request_json("POST", f"/api/jobs/{job_id}/summary")
        except urllib.error.HTTPError as exc:
            if exc.code != 409:
                raise
        summary = wait_job(f"/api/jobs/{job_id}/summary", settings.job_timeout_minutes, settings.poll_seconds)
        outputs.extend([
            download(summary["output"]["pdf"], result_dir / f"ОБЗОР-{stem}.pdf"),
            download(summary["output"]["docx"], result_dir / f"ОБЗОР-{stem}.docx"),
        ])
        return outputs

    summary = upload(path, "/api/document-summaries")
    summary = wait_job(
        f"/api/document-summaries/{summary['ocr_job_id']}",
        settings.job_timeout_minutes,
        settings.poll_seconds,
    )
    return [
        download(summary["output"]["pdf"], result_dir / f"ОБЗОР-{stem}.pdf"),
        download(summary["output"]["docx"], result_dir / f"ОБЗОР-{stem}.docx"),
    ]


def build_reply(original: EmailMessage, settings: Settings, files: list[Path], errors: list[str]) -> tuple[EmailMessage, str]:
    reply_to = parseaddr(original.get("Reply-To") or original.get("From") or "")[1]
    if not reply_to:
        raise ValueError("В письме отсутствует обратный адрес")
    reply = EmailMessage()
    reply["From"] = settings.sender
    reply["To"] = reply_to
    reply["Subject"] = f"[Контур.DOC] Результат: {original.get('Subject') or 'документ'}"
    lines = ["Документы обработаны сервисом Контур.DOC внутри закрытого контура.", ""]
    if files:
        lines.append("Во вложении находятся OCR-версия и/или аналитический обзор документа.")
    if errors:
        lines.extend(["", "Ошибки:", *[f"- {item}" for item in errors]])
    lines.extend(["", "Это автоматическое сообщение."])
    reply.set_content("\n".join(lines))
    for path in files:
        subtype = "pdf" if path.suffix.lower() == ".pdf" else "vnd.openxmlformats-officedocument.wordprocessingml.document"
        maintype = "application"
        reply.add_attachment(path.read_bytes(), maintype=maintype, subtype=subtype, filename=path.name)
    return reply, reply_to


def deliver_or_queue(message: EmailMessage, recipient: str, settings: Settings) -> str:
    OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
    if settings.relay_host:
        try:
            with smtplib.SMTP(settings.relay_host, settings.relay_port, timeout=60) as client:
                client.ehlo()
                if settings.relay_starttls:
                    client.starttls()
                    client.ehlo()
                if settings.relay_username:
                    client.login(settings.relay_username, settings.relay_password)
                client.send_message(message, from_addr=settings.sender, to_addrs=[recipient])
            return "sent"
        except (OSError, smtplib.SMTPException):
            pass
    queued = OUTBOX_DIR / f"{int(time.time())}-{uuid.uuid4().hex}.eml"
    queued.write_bytes(message.as_bytes(policy=policy.SMTP))
    return "queued"


def flush_outbox(settings: Settings) -> None:
    if not settings.relay_host:
        return
    for path in sorted(OUTBOX_DIR.glob("*.eml")):
        try:
            message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
            recipient = parseaddr(message.get("To") or "")[1]
            if not recipient:
                continue
            with smtplib.SMTP(settings.relay_host, settings.relay_port, timeout=60) as client:
                client.ehlo()
                if settings.relay_starttls:
                    client.starttls()
                    client.ehlo()
                if settings.relay_username:
                    client.login(settings.relay_username, settings.relay_password)
                client.send_message(message, from_addr=settings.sender, to_addrs=[recipient])
            path.unlink(missing_ok=True)
        except Exception:
            continue


def process_message(message_id: str, raw: bytes) -> None:
    settings = load_settings()
    job_dir = INBOX_DIR / message_id
    source_dir = job_dir / "attachments"
    result_dir = job_dir / "results"
    source_dir.mkdir(parents=True, exist_ok=True)
    result_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "message.eml").write_bytes(raw)
    message = BytesParser(policy=policy.default).parsebytes(raw)
    files: list[Path] = []
    errors: list[str] = []
    for part in message.iter_attachments():
        filename = Path(part.get_filename() or "").name
        if not filename or Path(filename).suffix.lower() not in SUPPORTED:
            continue
        destination = source_dir / filename
        destination.write_bytes(part.get_payload(decode=True) or b"")
        try:
            files.extend(process_attachment(destination, settings, result_dir))
        except Exception as exc:
            errors.append(f"{filename}: {type(exc).__name__}: {exc}")
    if not files and not errors:
        errors.append("Поддерживаемые вложения не найдены. Отправьте PDF, DOCX или другой документ.")
    reply, recipient = build_reply(message, settings, files, errors)
    disposition = deliver_or_queue(reply, recipient, settings)
    write_status(
        state="ready", last_message_id=message_id, last_result=disposition,
        last_recipient=recipient, last_errors=errors, pending_outbox=len(list(OUTBOX_DIR.glob("*.eml"))),
    )


class Processor:
    def __init__(self) -> None:
        self.items: queue.Queue[tuple[str, bytes]] = queue.Queue()

    def start(self) -> None:
        threading.Thread(target=self.run, name="mail-processor", daemon=True).start()

    def submit(self, raw: bytes) -> str:
        message_id = uuid.uuid4().hex
        self.items.put((message_id, raw))
        write_status(state="queued", queue=self.items.qsize(), last_message_id=message_id)
        return message_id

    def run(self) -> None:
        while True:
            settings = load_settings()
            flush_outbox(settings)
            try:
                message_id, raw = self.items.get(timeout=30)
            except queue.Empty:
                continue
            try:
                write_status(state="processing", queue=self.items.qsize(), last_message_id=message_id)
                process_message(message_id, raw)
            except Exception as exc:
                write_status(state="error", last_message_id=message_id, error=f"{type(exc).__name__}: {exc}")
            finally:
                self.items.task_done()


async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, processor: Processor, settings: Settings) -> None:
    sender = ""
    recipients: list[str] = []
    max_bytes = settings.max_message_mb * 1024 * 1024

    async def send(line: str) -> None:
        writer.write((line + "\r\n").encode("ascii", errors="replace"))
        await writer.drain()

    await send("220 documentum.local ESMTP Documentum Offline Gateway")
    try:
        while not reader.at_eof():
            raw_line = await reader.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            command, _, argument = line.partition(" ")
            upper = command.upper()
            if upper in {"EHLO", "HELO"}:
                await send("250-documentum.local")
                await send(f"250 SIZE {max_bytes}")
            elif upper == "MAIL":
                sender = argument
                recipients.clear()
                await send("250 OK")
            elif upper == "RCPT":
                address = argument.split(":", 1)[-1].strip().strip("<>").casefold()
                if address != settings.recipient.casefold():
                    await send("550 Unknown recipient")
                else:
                    recipients.append(address)
                    await send("250 Accepted")
            elif upper == "DATA":
                if not sender or not recipients:
                    await send("503 MAIL FROM and RCPT TO required")
                    continue
                await send("354 End data with <CR><LF>.<CR><LF>")
                data = bytearray()
                too_large = False
                while True:
                    chunk = await reader.readline()
                    if chunk in {b".\r\n", b".\n"} or not chunk:
                        break
                    if chunk.startswith(b".."):
                        chunk = chunk[1:]
                    if len(data) + len(chunk) > max_bytes:
                        too_large = True
                    elif not too_large:
                        data.extend(chunk)
                if too_large:
                    await send("552 Message exceeds fixed maximum size")
                else:
                    message_id = processor.submit(bytes(data))
                    await send(f"250 Queued as {message_id}")
                sender = ""
                recipients.clear()
            elif upper == "RSET":
                sender = ""
                recipients.clear()
                await send("250 OK")
            elif upper == "NOOP":
                await send("250 OK")
            elif upper == "QUIT":
                await send("221 Bye")
                break
            else:
                await send("502 Command not implemented")
    finally:
        writer.close()
        await writer.wait_closed()


async def serve() -> None:
    settings = load_settings()
    if not settings.enabled:
        write_status(state="disabled", enabled=False)
        while True:
            await asyncio.sleep(3600)
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
    processor = Processor()
    processor.start()
    server = await asyncio.start_server(
        lambda reader, writer: handle_client(reader, writer, processor, settings),
        settings.listen_host,
        settings.listen_port,
        limit=settings.max_message_mb * 1024 * 1024 + 65536,
    )
    write_status(
        state="ready", enabled=True, recipient=settings.recipient,
        listen_host=settings.listen_host, listen_port=settings.listen_port,
        relay_configured=bool(settings.relay_host), pending_outbox=len(list(OUTBOX_DIR.glob("*.eml"))),
    )
    async with server:
        await server.serve_forever()


def main() -> int:
    asyncio.run(serve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
