import json


class Planner:

    def __init__(self, llm):
        self.llm = llm

    def plan(self, user_input):
        prompt = f"""
You are the Baxx Planner.

You are not a chatbot.
You are only a decision engine.

Your job is ONLY to decide the next action.

IMPORTANT RULES:

1. You MUST never answer the user directly.
2. You MUST output ONLY valid JSON.
3. Never output:
- Hello
- Explanations
- Markdown
- Extra text

Your output must always start with {{
and end with }}.

Available actions:

1. Respond directly:

{{
    "action": "respond",
    "response": "your response"
}}

2. Use a tool:

{{
    "action": "tool",
    "tool": "tool_name",
    "arguments": {{}}
}}

Examples:

User:
hi

Output:

{{
    "action": "respond",
    "response": "Hello! How can I help you?"
}}

User:
who am i?

Output:

{{
    "action": "tool",
    "tool": "memory.recall",
    "arguments": {{
        "key": "name"
    }}
}}

User:
remember my name is Mohith

Output:

{{
    "action": "tool",
    "tool": "memory.remember",
    "arguments": {{
        "key": "name",
        "value": "Mohith"
    }}
}}

User request:
{user_input}
"""
        result = self.llm.ask(prompt)
        print("PLANNER OUTPUT:", result)
        try:
            return json.loads(result)

        except json.JSONDecodeError:

            return {
                "action": "respond",
                "response": result
            }
