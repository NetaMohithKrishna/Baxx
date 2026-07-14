import json

class Planner:

    def __init__(self, llm):
        self.llm = llm

        with open("config/planner_prompt.txt", "r") as f:
            self.prompt_template = f.read()


    def plan(self, user_input):

        prompt = self.prompt_template.replace(
            "{user_input}",
            user_input
        )

        result = self.llm.ask(prompt)

        print("PLANNER OUTPUT:", result)

        try:
            result = result.strip()

            if result.startswith("```json"):
                result = result[7:]

            if result.startswith("```"):
                result = result[3:]

            if result.endswith("```"):
                result = result[:-3]

            result = result.strip()
            return json.loads(result)

        except json.JSONDecodeError:
            return {
                "action": "respond",
                "response": result
            }
