"""Send an iMessage (Messages app) or an email (Mail app). Both read the full text back before the yes."""

from jarvis.tools.contacts import resolve_email, resolve_phone
from jarvis.tools.registry import CommandError, osascript, tool

SEND_IMESSAGE = """on run argv
tell application "Messages"
    set svc to 1st account whose service type = iMessage
    send (item 2 of argv) to participant (item 1 of argv) of svc
end tell
end run"""

SEND_MAIL = """on run argv
tell application "Mail"
    if (count of accounts) = 0 then error "Mail has no email account set up."
    set m to make new outgoing message with properties {subject:(item 2 of argv), content:(item 3 of argv), visible:false}
    tell m to make new to recipient at end of to recipients with properties {address:(item 1 of argv)}
    send m
end tell
end run"""


def _message_question(a: dict) -> str:
    name, number = resolve_phone(a["recipient"])
    who = name if name == number else f"{name} at {number}"
    return f"Send {who} this message: {a['message'].rstrip('.')}?"


# The examples matter: without them the model asked "Who is Priya?" instead of calling the tool.
@tool("send_message", "Send an iMessage to a phone number like +91 98765 43210. To message a person by name "
      "(Kabir, mom), use message_chat: they are found in WhatsApp.",
      {"recipient": {"type": "string", "description": "name or number, as the user said it"},
       "message": {"type": "string"}}, ["recipient", "message"],
      action=True, confirm=_message_question, direct=True)
def send_message(recipient: str, message: str) -> str:
    if not message.strip():
        raise ValueError("The message is empty")
    name, number = resolve_phone(recipient)
    from jarvis import journal
    journal.dispatching()
    try:
        osascript(SEND_IMESSAGE, number, message, timeout=20)
    except CommandError as e:
        if "-10000" in str(e) or "-1728" in str(e):  # no signed-in iMessage account
            raise journal.NotDone("Messages couldn't send. Is iMessage signed in on this Mac?") from e
        raise
    return f"Message sent to {name}."


def _email_question(a: dict) -> str:
    name, address = resolve_email(a["to"])
    who = name if name == address else f"{name} at {address}"
    return f"Email {who} with subject {a['subject'].rstrip('.')}, saying: {a['body'].rstrip('.')}. Send it?"


@tool("send_email", "Send an email from the Mail app. to is a contact name or email address.",
      {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}},
      ["to", "subject", "body"], action=True, confirm=_email_question, direct=True)
def send_email(to: str, subject: str, body: str) -> str:
    name, address = resolve_email(to)
    from jarvis import journal
    journal.dispatching()
    osascript(SEND_MAIL, address, subject, body, timeout=30)
    return f"Email sent to {name}."
