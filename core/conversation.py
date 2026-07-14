from core.task import Task


class ConversationManager:

    def __init__(self, planner=None, executor=None):
        self.planner = planner
        self.executor = executor

        self.current_task = None

        # Short-term conversation memory
        self.history = []

    def receive(self, user_input):

        # Save user message
        self.history.append({"role": "user", "content": user_input})

        # Create task
        self.current_task = Task(title=user_input)

        self.current_task.update_status("planning")

        return self.process_task()

    def process_task(self):

        if not self.planner:
            return "Planner not connected"

        recent_history = self.history[-10:]

        conversation = "\n".join(
            f"{msg['role']}: {msg['content']}" for msg in recent_history
        )

        plan = self.planner.plan(
            self.current_task.title,
            conversation,
        )

        self.current_task.add_history({"plan": plan})

        return self.execute_plan(plan)

    def execute_plan(self, plan):

        if not self.executor:
            return "Executor not connected"

        self.current_task.update_status("executing")

        result = self.executor.execute(plan)

        self.current_task.update_status("completed")

        self.current_task.add_history({"result": result})

        response = self.clean_response(result)

        self.history.append(
            {
                "role": "assistant",
                "content": response,
            }
        )
        return response

    def clean_response(self, result):

        if isinstance(result, list) and len(result) > 0:

            item = result[0]

            if "response" in item:
                return item["response"]

            if "result" in item:
                return item["result"]

            if "error" in item:
                return item["error"]

        return result

    def get_history(self):
        return self.history

    def clear_history(self):
        self.history.clear()  
