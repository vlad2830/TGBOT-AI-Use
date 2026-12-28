"""Persistent, isolated conversation history and approximate context accounting."""
import math
import sqlite3

import tiktoken

ENCODING = tiktoken.get_encoding("cl100k_base")


def tokens(text: str) -> int:
    # DeepSeek's tokenizer may differ. Leave a conservative 30% margin.
    return math.ceil(len(ENCODING.encode(text, disallowed_special=())) * 1.3) + 8


def build_context(prompt, history, text, limit, reserve):
    base = tokens(prompt) + tokens(text) + reserve + 64
    if base > limit:
        raise ValueError("Промпт и сообщение не помещаются в лимит контекста. Сократи текст или увеличь CONTEXT_TOKENS.")
    chosen = []
    for user, assistant in reversed(history):
        cost = tokens(user) + tokens(assistant)
        if base + cost > limit:
            break
        chosen.append((user, assistant))
        base += cost
    messages = [{"role": "system", "content": prompt}]
    for user, assistant in reversed(chosen):
        messages.extend([{"role": "user", "content": user}, {"role": "assistant", "content": assistant}])
    messages.append({"role": "user", "content": text})
    return messages, len(chosen)


class Memory:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS turns (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL)")
        self.db.commit()

    def history(self, user_id):
        return self.db.execute("SELECT question, answer FROM turns WHERE user_id=? ORDER BY id", (user_id,)).fetchall()

    def clear(self, user_id):
        with self.db:
            self.db.execute("DELETE FROM turns WHERE user_id=?", (user_id,))

    def save(self, user_id, question, answer, keep):
        with self.db:
            self.db.execute("INSERT INTO turns(user_id, question, answer) VALUES (?, ?, ?)", (user_id, question, answer))
            self.db.execute("DELETE FROM turns WHERE user_id=? AND id NOT IN (SELECT id FROM turns WHERE user_id=? ORDER BY id DESC LIMIT ?)", (user_id, user_id, keep + 1))

    def close(self):
        self.db.close()
