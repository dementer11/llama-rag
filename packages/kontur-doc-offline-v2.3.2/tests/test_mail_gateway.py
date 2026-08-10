from email.message import EmailMessage
from pathlib import Path

from mail_gateway import main


def test_mail_reply_contains_results(tmp_path: Path):
    original = EmailMessage()
    original["From"] = "user@example.local"
    original["To"] = "documents@documentum.local"
    original["Subject"] = "Положение"
    original.set_content("Обработайте документ")
    result = tmp_path / "SUMMARY-document.docx"
    result.write_bytes(b"PK-test")

    reply, recipient = main.build_reply(original, main.Settings(), [result], [])

    assert recipient == "user@example.local"
    assert "Контур.DOC" in str(reply["Subject"])
    attachments = list(reply.iter_attachments())
    assert attachments[0].get_filename() == result.name
    assert attachments[0].get_payload(decode=True) == b"PK-test"


def test_reply_is_queued_without_relay(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(main, "OUTBOX_DIR", tmp_path)
    message = EmailMessage()
    message["From"] = "documentum@documentum.local"
    message["To"] = "user@example.local"
    message.set_content("Готово")

    disposition = main.deliver_or_queue(message, "user@example.local", main.Settings())

    assert disposition == "queued"
    queued = list(tmp_path.glob("*.eml"))
    assert len(queued) == 1
    assert b"user@example.local" in queued[0].read_bytes()
