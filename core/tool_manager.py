from tools.date_time import current_date, current_time

class ToolManager:

    def run(self, tool_name, **kwargs):

        if tool_name == "date":
            return current_date()

        elif tool_name == "time":
            return current_time()

        return None

