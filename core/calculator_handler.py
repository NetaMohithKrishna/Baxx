import json


class CalculatorHandler:

    def __init__(self, llm):

        self.llm = llm

        self.prompt = """
You are Baxx's calculator operation planner.

Extract only the mathematical expression that should be evaluated.

Return exactly one JSON object:

{
  "action": "tool",
  "tool": "calculator.evaluate",
  "arguments": {
    "expression": "..."
  }
}

Rules:

- Extract the mathematical expression from the user's request.
- Remove natural-language phrases such as:
  "what is"
  "calculate"
  "evaluate"
  "solve"
- Preserve the mathematical meaning.
- Do not answer the calculation yourself.
- Do not include explanations.
- The expression must contain only the mathematical expression.

Examples:

User:
34 * 57575

Output:
{
  "action": "tool",
  "tool": "calculator.evaluate",
  "arguments": {
    "expression": "34 * 57575"
  }
}

User:
What is 2 + 2?

Output:
{
  "action": "tool",
  "tool": "calculator.evaluate",
  "arguments": {
    "expression": "2 + 2"
  }
}

User:
Calculate 15% of 200

Output:
{
  "action": "tool",
  "tool": "calculator.evaluate",
  "arguments": {
    "expression": "15 / 100 * 200"
  }
}

User request:
{user_input}
"""

    def handle(self, user_input):

        prompt = self.prompt.replace(
            "{user_input}",
            user_input,
        )

        result = self.llm.complete(prompt)

        result = result.strip()

        if result.startswith("```json"):
            result = result[7:]

        if result.startswith("```"):
            result = result[3:]

        if result.endswith("```"):
            result = result[:-3]

        result = result.strip()

        try:

            data = json.loads(result)

        except json.JSONDecodeError:

            return {
                "action": "respond",
                "response": "I could not safely understand the calculation.",
            }

        return data
