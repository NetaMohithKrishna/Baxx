from tools.date_time import current_date, current_time
from core.memory import Memory
from tools.calculator import evaluate


class ToolManager:

    def __init__(self):
        self.memory = Memory()

    def run(self, tool_name, **kwargs):

        if tool_name == "date":
            return current_date()

        elif tool_name == "time":
            return current_time()

        elif tool_name == "memory.recall":
            key = kwargs.get("key")
            return self.memory.recall(key)

        elif tool_name == "memory.remember":
            key = kwargs.get("key")
            value = kwargs.get("value")

            self.memory.remember(key, value)

            return "OK"

        elif tool_name == "memory.forget":
            key = kwargs.get("key")

            self.memory.forget(key)

            return "OK"

        elif tool_name == "calculator.evaluate":
            expression = kwargs.get("expression")

            return evaluate(expression)

        return None
