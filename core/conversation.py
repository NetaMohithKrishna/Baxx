from core.output import emit
from dataclasses import dataclass
from typing import List


@dataclass
class Message:
    role: str
    content: str


class Conversation:

    def __init__(
        self,
        max_turns: int = 6,
        max_chars: int = 6000,
        system_prompt: str = "",
    ):
        self.max_turns = max_turns
        self.max_chars = max_chars
        self.system_prompt = system_prompt.strip()

        self.messages: List[Message] = []

    # --------------------------------------------------
    # MESSAGE MANAGEMENT
    # --------------------------------------------------

    def add_user(self, content: str):
        self._add("user", content)

    def add_assistant(self, content: str):
        self._add("assistant", content)

    def _add(self, role: str, content: str):

        content = str(content).strip()

        if not content:
            return

        self.messages.append(
            Message(
                role=role,
                content=content,
            )
        )

        self._trim()

    # --------------------------------------------------
    # KEEP CONTEXT SMALL
    # --------------------------------------------------

    def _trim(self):

        # Keep only complete user/assistant turns.
        max_messages = self.max_turns * 2

        if len(self.messages) > max_messages:
            self.messages = self.messages[
                -max_messages:
            ]

        # Also enforce a character limit.
        while (
            self._message_chars() > self.max_chars
            and len(self.messages) > 2
        ):
            self.messages.pop(0)

    def _message_chars(self):

        total = 0

        for message in self.messages:
            total += len(message.content)

        return total

    # --------------------------------------------------
    # CONTEXT
    # --------------------------------------------------

    def build_prompt(self):

        parts = []

        if self.system_prompt:
            parts.append(
                "System:\n"
                + self.system_prompt
            )

        for message in self.messages:

            if message.role == "user":
                label = "User"

            elif message.role == "assistant":
                label = "Assistant"

            else:
                label = message.role.capitalize()

            parts.append(
                f"{label}:\n"
                f"{message.content}"
            )

        # Leave the model positioned for the answer.
        parts.append("Assistant:")

        return "\n\n".join(parts)

    # --------------------------------------------------
    # INSPECTION
    # --------------------------------------------------

    def get_messages(self):

        return [
            {
                "role": message.role,
                "content": message.content,
            }
            for message in self.messages
        ]

    def get_turns(self):

        turns = []

        i = 0

        while i < len(self.messages):

            if (
                i + 1 < len(self.messages)
                and self.messages[i].role == "user"
                and self.messages[i + 1].role == "assistant"
            ):

                turns.append({
                    "user": self.messages[i].content,
                    "assistant": self.messages[i + 1].content,
                })

                i += 2

            else:
                i += 1

        return turns

    def last_user_message(self):

        for message in reversed(self.messages):

            if message.role == "user":
                return message.content

        return ""

    def last_assistant_message(self):

        for message in reversed(self.messages):

            if message.role == "assistant":
                return message.content

        return ""

    def replace_last_assistant(self, content: str) -> bool:
        """Update the most recent assistant message in place (used by continuation)."""
        text = str(content).strip()
        if not text:
            return False
        for message in reversed(self.messages):
            if message.role == "assistant":
                message.content = text
                return True
        return False

    def clear(self):

        self.messages.clear()

    def __len__(self):

        return len(self.messages)


def test_conversation():

    conversation = Conversation(
        max_turns=2,
        max_chars=500,
        system_prompt=(
            "You are Baxx, a concise local assistant."
        ),
    )

    conversation.add_user(
        "What is an ESP32?"
    )

    conversation.add_assistant(
        "The ESP32 is a low-cost microcontroller "
        "with Wi-Fi and Bluetooth."
    )

    conversation.add_user(
        "Does it support Bluetooth?"
    )

    conversation.add_assistant(
        "Yes."
    )

    emit("===== MESSAGES =====")

    for message in conversation.get_messages():
        emit(message)

    emit("\n===== PROMPT =====")
    emit(conversation.build_prompt())

    emit("\n===== LAST USER =====")
    emit(conversation.last_user_message())

    emit("\n===== LENGTH =====")
    emit(len(conversation))


if __name__ == "__main__":
    test_conversation()
