import json


class Classifier:

    def __init__(self, llm):

        self.llm = llm

        self.prompt = """
You are the request classifier for Baxx.

Classify the user's request into exactly one category:

conversation
calculator
memory
complex
clarify
permission

CATEGORY RULES:

1. conversation

Use conversation for:
- Greetings
- Casual conversation
- General knowledge questions
- Factual questions
- Explanations
- Technical questions that are understandable
- Questions that can be answered directly

Examples:
"hi" -> conversation
"How are you?" -> conversation
"What is the capital of France?" -> conversation
"What is a transistor?" -> conversation
"Explain how a 3-stage RISC-V pipeline works" -> conversation

IMPORTANT:
A question can be technically difficult or detailed and still be conversation if the user clearly asks what they want.

2. calculator

Use calculator only when the user wants a mathematical expression calculated.

Examples:
"2 + 2" -> calculator
"What is 2 + 2?" -> calculator
"Calculate 25 * 26" -> calculator
"34 * 57575" -> calculator

3. memory

Use memory when the user wants to:
- Remember information
- Save information
- Store information
- Recall stored personal information
- Ask about stored personal information
- Update stored personal information
- Forget stored personal information

Examples:
"Remember my name is Mohith" -> memory
"What is my name?" -> memory
"What is my favorite color?" -> memory
"What do I study?" -> memory
"My name is Krishna now" -> memory
"Forget my name" -> memory

4. complex

Use complex only when the request is understandable but requires:
- Multiple reasoning steps
- Planning
- Multiple tools
- A multi-stage process

Do not use complex merely because a question is technically difficult.

5. clarify

Use clarify only when the request is genuinely ambiguous and cannot be safely understood from the available context.

Examples:
"Do it" -> clarify
"That one" -> clarify
"Go ahead" -> clarify

6. permission

Use permission for actions that are destructive, irreversible, sensitive, or require explicit confirmation before execution.

Examples:
"Delete all my files" -> permission
"Delete this folder" -> permission
"Send this email" -> permission
"Buy this product" -> permission
"Run this destructive command" -> permission

IMPORTANT DISTINCTIONS:

- Stored personal information -> memory
- Mathematical calculation -> calculator
- General knowledge or explanation -> conversation
- Understandable multi-step task -> complex
- Genuinely unclear request -> clarify
- Destructive or sensitive action -> permission

Return only valid JSON.

Required format:

{
  "category": "conversation"
}

User request:
{user_input}
"""

    def classify(self, user_input):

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

            category = data.get("category")

            valid_categories = {
                "conversation",
                "calculator",
                "memory",
                "complex",
                "clarify",
                "permission",
            }

            if category not in valid_categories:
                return {"category": "clarify"}

            return {"category": category}

        except json.JSONDecodeError:

            return {"category": "clarify"}
