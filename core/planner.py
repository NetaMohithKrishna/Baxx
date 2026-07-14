import json


class Planner:

    def __init__(self, llm):
        self.llm = llm

        with open("config/planner_prompt.txt", "r") as f:
            self.prompt_template = f.read()

    def plan(self, task, history=None):

        # Support Task object or normal string
        if hasattr(task, "__dict__") and "title" in task.__dict__:
            user_input = task.title
        else:
            user_input = task
        conversation = ""

        if history:
            conversation = "\n".join(
                        f'{m["role"]}: {m["content"]}'
                                for m in history[-10:]
                                    )'
            )
        prompt = self.prompt_template

        prompt = prompt.replace(
                "{conversation}",
                    conversation
                    )

                    prompt = prompt.replace(
                            "{user_input}",
                                user_input
                                )
                    )
        )
        result = self.llm.complete(prompt)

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

            return {"action": "respond", "response": result}
