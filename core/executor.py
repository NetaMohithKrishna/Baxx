class Executor:

    def __init__(self, tool_manager):
        self.tools = tool_manager

    def execute(self, plan):

        results = []

        if isinstance(plan, dict):
            plan = [plan]

        for step in plan:

            action = step.get("action")

            if action == "respond":

                results.append({"success": True, "response": step.get("response", "")})

                continue

            if action == "clarify":

                results.append({"success": True, "response": step.get("question", "")})

                continue

            if action == "permission":

                results.append(
                    {
                        "success": False,
                        "response": "Permission required: " + step.get("reason", ""),
                    }
                )

                continue

            if action == "tool":

                tool = step.get("tool")

                arguments = step.get("arguments", {})

                result = self.tools.run(tool, **arguments)

                results.append({"success": True, "result": result})

                continue

            results.append({"success": False, "error": "Unknown action"})

        return results
