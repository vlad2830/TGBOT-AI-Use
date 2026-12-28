"""Decide which group messages address this bot."""
import re


def addressed_text(message, bot_id, username):
    text = message.text or ""
    if message.chat.type == "private":
        return text
    command = re.match(r"^/ask(?:@([A-Za-z0-9_]+))?(?:\s|$)", text, re.IGNORECASE)
    if command:
        if command[1] and command[1].lower() != username.lower():
            return None
        return text[command.end():].strip()
    if text.startswith("/"):
        return None
    mentioned = False
    for entity in message.entities or []:
        if entity.type == "mention" and entity.extract_from(text).lower() == f"@{username}".lower():
            mentioned = True
        elif entity.type == "text_mention" and entity.user and entity.user.id == bot_id:
            mentioned = True
    reply = message.reply_to_message
    if mentioned or (reply and reply.from_user and reply.from_user.id == bot_id):
        return text
    return None


def conversation_id(message):
    # Private chat IDs match the existing user IDs; group IDs are negative.
    return message.chat.id
