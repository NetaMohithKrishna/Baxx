import json
from core.telemetry import telemetry


class Classifier:
    def __init__(self, llm):
        self.llm = llm

    def classify(self, user_input):
        prompt = f"""
Classify the user's request into exactly one category.

Categories:
- conversation
- calculator
- memory
- permission
- task
- clarify

Return ONLY valid JSON in this format:
{{"category":"conversation"}}

User:
{user_input}
"""

        result = self.llm.complete(
            prompt,
            max_tokens=32,
            temperature=0.0,
        )

        telemetry.record_llm(
            "classifier",
            result["metrics"],
        )

        text = result["text"].strip()

        try:
            data = json.loads(text)
            if "category" in data:
                return data
        except Exception:
            pass

        # Safe fallback
        return {"category": "conversation"}
