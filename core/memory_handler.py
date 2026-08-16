import json
from core.telemetry import telemetry


class MemoryHandler:
    def __init__(self, llm, memory):
        self.llm = llm
        self.memory = memory

    def handle(self, user_input):
        prompt = f"""
You are a memory extraction and recall assistant.

If the user wants to save information, return:
{{"action":"tool","tool":"memory.remember","arguments":{{"key":"...","value":"..."}}}}

If the user wants to recall information, return:
{{"action":"tool","tool":"memory.recall","arguments":{{"key":"..."}}}}

Return ONLY valid JSON.

User:
{user_input}
"""

        result = self.llm.complete(
            prompt,
            max_tokens=128,
            temperature=0.0,
        )

        telemetry.record_llm(
            "memory",
            result["metrics"],
        )

        text = result["text"].strip()

        try:
            return json.loads(text)
        except Exception:
            return {
                "action": "respond",
                "text": text,
            }
