import json


class MemoryHandler:

    VALID_TOOLS = {
        "memory.recall",
        "memory.remember",
        "memory.forget",
    }

    def __init__(self, llm, memory):

        self.llm = llm
        self.memory = memory

        self.prompt = """

You are Baxx's memory operation planner.

Your job is to understand the user's request and choose the correct memory operation.

Available operations:

1. memory.recall

Use when the user asks about information that may already be stored.

Arguments:
{
"key": "string"
}

2. memory.remember

Use only when the user explicitly asks Baxx to remember, save, store, keep, or update information.

Arguments:
{
"key": "string",
"value": "string"
}

3. memory.forget

Use when the user explicitly asks Baxx to forget, remove, delete, or stop remembering stored information.

Arguments:
{
"key": "string"
}

IMPORTANT KEY RULES:

- You are responsible for understanding the meaning of the user's request.
- Create concise, lowercase, descriptive keys.
- Use underscores between words.
- Reuse an existing key whenever it represents the same information.
- Do not create a new key for an existing concept.
- Do not invent information.
- The value must come directly from the user's request.
- For recall and forget operations, select the most semantically appropriate key from the existing memory keys.
- If no existing key matches a recall or forget request, return:
  {
  "action": "respond",
  "response": "I could not find that information in memory."
  }

Examples:

User:
Remember my name is Mohith.

Existing memory keys:
[]

Output:
{
"action": "tool",
"tool": "memory.remember",
"arguments": {
"key": "name",
"value": "Mohith"
}
}

User:
What is my name?

Existing memory keys:
["name", "favorite_color"]

Output:
{
"action": "tool",
"tool": "memory.recall",
"arguments": {
"key": "name"
}
}

User:
What color do I like?

Existing memory keys:
["name", "favorite_color"]

Output:
{
"action": "tool",
"tool": "memory.recall",
"arguments": {
"key": "favorite_color"
}
}

User:
Forget my name.

Existing memory keys:
["name", "favorite_color"]

Output:
{
"action": "tool",
"tool": "memory.forget",
"arguments": {
"key": "name"
}
}

User:
Forget my university.

Existing memory keys:
["name", "university", "field_of_study"]

Output:
{
"action": "tool",
"tool": "memory.forget",
"arguments": {
"key": "university"
}
}

User:
What is my favorite food?

Existing memory keys:
["name", "university", "field_of_study"]

Output:
{
"action": "respond",
"response": "I could not find that information in memory."
}

Return exactly one valid JSON object.

Do not use:

- query
- content
- fact
- memory_id

Existing memory keys:
{existing_keys}

User request:
{user_input}
"""

    def handle(self, user_input):

        # Get current memory keys dynamically.
        # The LLM can use these to select existing concepts.
        existing_keys = list(self.memory.all().keys())

        prompt = self.prompt.replace(
            "{user_input}",
            user_input,
        )

        prompt = prompt.replace(
            "{existing_keys}",
            json.dumps(existing_keys),
        )

        result = self.llm.complete(prompt)

        result = result.strip()

        # Remove Markdown code fences if the model adds them.
        if result.startswith("```json"):
            result = result[7:]

        elif result.startswith("```"):
            result = result[3:]

        if result.endswith("```"):
            result = result[:-3]

        result = result.strip()

        # Parse JSON.
        try:
            data = json.loads(result)

        except json.JSONDecodeError:

            return {
                "action": "respond",
                "response": "I could not safely understand the memory request.",
            }

        # Validate response type.
        if not isinstance(data, dict):

            return {
                "action": "respond",
                "response": "I could not safely understand the memory request.",
            }

        # Direct response from the memory planner.
        if data.get("action") == "respond":

            response = data.get("response")

            if not isinstance(response, str):

                return {
                    "action": "respond",
                    "response": "I could not safely understand the memory request.",
                }

            return {
                "action": "respond",
                "response": response,
            }

        # All memory operations must be tools.
        if data.get("action") != "tool":

            return {
                "action": "respond",
                "response": "I could not safely understand the memory request.",
            }

        # Validate tool name.
        tool = data.get("tool")

        if tool not in self.VALID_TOOLS:

            return {
                "action": "respond",
                "response": "Invalid memory operation.",
            }

        # Validate arguments.
        arguments = data.get("arguments")

        if not isinstance(arguments, dict):

            return {
                "action": "respond",
                "response": "Invalid memory arguments.",
            }

        # Key is required for every memory operation.
        key = arguments.get("key")

        if not isinstance(key, str) or not key.strip():

            return {
                "action": "respond",
                "response": "Memory key is missing.",
            }

        key = key.strip().lower()

        # Enforce basic key format.
        if len(key) > 80:

            return {
                "action": "respond",
                "response": "Memory key is too long.",
            }

        # Prevent invalid argument names.
        allowed_arguments = {"key"}

        if tool == "memory.remember":

            allowed_arguments.add("value")

            value = arguments.get("value")

            if not isinstance(value, str) or not value.strip():

                return {
                    "action": "respond",
                    "response": "Memory value is missing.",
                }

        # Reject unexpected arguments.
        if any(argument not in allowed_arguments for argument in arguments):

            return {
                "action": "respond",
                "response": "Invalid memory arguments.",
            }

        # Rebuild a clean validated response.
        if tool == "memory.recall":

            return {
                "action": "tool",
                "tool": "memory.recall",
                "arguments": {
                    "key": key,
                },
            }

        if tool == "memory.forget":

            return {
                "action": "tool",
                "tool": "memory.forget",
                "arguments": {
                    "key": key,
                },
            }

        if tool == "memory.remember":

            return {
                "action": "tool",
                "tool": "memory.remember",
                "arguments": {
                    "key": key,
                    "value": value.strip(),
                },
            }

        return {
            "action": "respond",
            "response": "Invalid memory operation.",
        }
