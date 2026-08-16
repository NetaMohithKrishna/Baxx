from core.prompt_loader import load_planner_prompt
from core.telemetry import telemetry


class Planner:
    def __init__(self, llm):
        self.llm = llm
        self.prompt = load_planner_prompt()

        print(
            f"\nPlanner prompt size: {len(self.prompt)} characters"
        )

    def plan(
        self,
        user_input,
        history=None,
    ):
        prompt = self.prompt.replace(
            "{user_input}",
            user_input,
        )

        result = self.llm.complete(
            prompt,
            max_tokens=256,
            temperature=0.0,
        )

        telemetry.record_llm(
            "planner",
            result["metrics"],
        )

        return result["text"]
