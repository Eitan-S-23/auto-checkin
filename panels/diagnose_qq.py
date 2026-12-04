"""Read-only, credential-free output for the 2026-12-04 live acceptance run."""
import datetime
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
import json
import os
import re
import sys

from glados_auth import ImapInbox, MailSettings, _MailText, verification_code


def template(value):
    value = re.sub(r'https?://[^\s<>"\x27]+', '[url]', value)
    value = re.sub(r'[A-Za-z0-9_.+%-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', '[email]', value)
    value = re.sub(r'\d+', '[number]', value)
    return re.sub(r'\s+', ' ', value)


def structure(raw):
    message = BytesParser(policy=policy.default).parsebytes(raw)
    text = [str(message.get("Subject", ""))]
    print("DIAG unmatched subject template:", template(text[0])[:160], flush=True)
    for part in message.walk():
        if part.is_multipart() or part.get_content_disposition() == "attachment":
            continue
        if part.get_content_type() == "text/plain":
            text.append(part.get_content())
        elif part.get_content_type() == "text/html":
            parser = _MailText()
            parser.feed(part.get_content())
            text.append("".join(parser.parts))
    content = "\n".join(text)
    matches = list(re.finditer(r"(?<![A-Za-z0-9])([0-9]{6})(?![A-Za-z0-9])", content))
    digit_lengths = sorted(set(len(value) for value in re.findall(r'(?<![A-Za-z0-9])[0-9]+(?![A-Za-z0-9])', content)))
    print("DIAG unmatched structure: MIME parts=", [part.get_content_type() for part in message.walk()],
          "keyword=", bool(re.search(r"code|验证码|访问码", content, re.I)),
          "distinct_six_digit_values=", len({match[1] for match in matches}),
          "number_lengths=", digit_lengths, flush=True)
    for match in matches[:6]:
        print("DIAG unmatched six-digit context:", template(content[max(0, match.start()-80):match.end()+80]), flush=True)
    for match in list(re.finditer(r"code|验证码|访问码", content, re.I))[:6]:
        print("DIAG unmatched keyword context:", template(content[max(0, match.start()-40):match.end()+100]), flush=True)


def main():
    stage = "configuration"
    try:
        settings = MailSettings.from_environment()
        if settings is None or settings.provider != "qq":
            raise ValueError
        accounts = json.loads(os.environ["GLADOS_ACCOUNTS_JSON"])
        targets = [account["email"].strip().lower() for account in accounts]
        requested = datetime.datetime.fromisoformat("2026-12-04T16:22:13+00:00").timestamp()
        counts = [dict(recipient=0, trusted_sender=0, recent=0, code_parsed=0) for _ in targets]
        total_trusted = 0
        stage = "QQ connect/login/select/UID boundary"
        with ImapInbox(settings) as inbox:
            print("DIAG QQ IMAP login, read-only INBOX and UID boundary: OK", flush=True)
            stage = "UID search"
            status, data = inbox.client.uid("search", None, 'SINCE "04-Dec-2026"')
            if status != "OK":
                raise ValueError
            uids = sorted({int(uid) for line in data if isinstance(line, bytes)
                           for uid in line.split() if uid.isdigit()}, reverse=True)
            print("DIAG recent messages:", len(uids), "inspecting at most 100 headers", flush=True)
            for uid in uids[:100]:
                stage = "UID fetch headers"
                status, parts = inbox.client.uid("fetch", str(uid),
                    "(BODY.PEEK[HEADER.FIELDS (TO X-ORIGINAL-TO X-GM-ORIGINAL-TO FROM DATE)])")
                if status != "OK":
                    raise ValueError
                raw = next((item[1] for item in parts if isinstance(item, tuple) and len(item) > 1), b"")
                stage = "parse headers"
                message = BytesParser(policy=policy.default).parsebytes(raw)
                recipients = {address.lower() for _, address in getaddresses([
                    str(value) for name in ("To", "X-Original-To", "X-Gm-Original-To")
                    for value in message.get_all(name, [])])}
                sources = getaddresses([str(value) for value in message.get_all("From", [])])
                sender = sources[0][1].lower() if len(sources) == 1 else ""
                domain = sender.rpartition("@")[2]
                trusted = any(sender == allowed if "@" in allowed else
                              domain == allowed or domain.endswith("." + allowed)
                              for allowed in settings.senders)
                total_trusted += int(trusted)
                try:
                    date = parsedate_to_datetime(str(message.get("Date", "")))
                    recent = date.tzinfo is not None and requested - 30 <= date.timestamp() <= requested + 660
                except (ValueError, TypeError):
                    recent = False
                for index, target in enumerate(targets):
                    if target not in recipients:
                        continue
                    counts[index]["recipient"] += 1
                    counts[index]["trusted_sender"] += int(trusted)
                    counts[index]["recent"] += int(trusted and recent)
                    if not trusted or not recent:
                        continue
                    stage = "UID fetch verification message"
                    status, parts = inbox.client.uid("fetch", str(uid), "(BODY.PEEK[])")
                    if status != "OK":
                        raise ValueError
                    stage = "parse verification message"
                    matched = any(verification_code(item[1], target, requested, settings.senders)
                                  for item in parts if isinstance(item, tuple) and len(item) > 1)
                    counts[index]["code_parsed"] += int(matched)
                    if not matched:
                        for item in parts:
                            if isinstance(item, tuple) and len(item) > 1:
                                structure(item[1])
            print("DIAG trusted GLaDOS messages in inspected headers:", total_trusted, flush=True)
            for index, result in enumerate(counts, 1):
                print("DIAG account", index, json.dumps(result), flush=True)
        print("DIAG complete; no emails requested, login attempted or mailbox messages modified", flush=True)
        return 0
    except Exception as error:
        print("DIAG failed; stage=" + stage + "; exception=" + type(error).__name__, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
