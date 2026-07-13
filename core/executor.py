class Executor:

    def __init__(self, tool_manager, permissions):
        self.tools = tool_manager
        self.permissions = permissions

    def execute(self, plan):

        results = []

        for step in plan:

            permission = step.get("permission")

            if permission:
                ok = self.permissions.ask(
                    permission,
                    step.get("reason", "")
                )

                if not ok:
                    results.append({
                        "success": False,
                        "error": "Permission denied"
                    })
                    continue

            tool = step["tool"]

            result = self.tools.run(tool, **step)

            results.append(result)

        return results
