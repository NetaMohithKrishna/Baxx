from core.task_manager import TaskManager
from core.permission_manager import PermissionManager
from core.telemetry import telemetry

class ConversationManager:

    def __init__(
        self,
        planner=None,
        executor=None,
        classifier=None,
        calculator_handler=None,
        memory_handler=None,
    ):

        self.planner = planner
        self.executor = executor
        self.classifier = classifier
        self.calculator_handler = calculator_handler
        self.memory_handler = memory_handler

        self.permission_manager = PermissionManager()

        self.task_manager = TaskManager()
        self.current_task = None

        self.history = []

    def receive(self, user_input):
        telemetry.reset()
        self.history.append(
            {
                "role": "user",
                "content": user_input,
            }
        )

        # Handle permission confirmation first
        if self.permission_manager.has_pending_action():

            decision = user_input.strip().lower()

            if decision in {
                "yes",
                "y",
                "confirm",
                "i confirm",
                "go ahead",
                "do it",
            }:

                result = self.permission_manager.confirm()

                return result["message"]

            if decision in {
                "no",
                "n",
                "cancel",
                "stop",
                "don't",
                "do not",
            }:

                return self.permission_manager.deny()

        # Create task
        self.current_task = self.task_manager.create(user_input)

        if not self.task_manager.validate(self.current_task):

            return self.current_task.error

        self.task_manager.planning(self.current_task)

        return self.process_task()
        summary = telemetry.summary()
        print("\n=== REQUEST SUMMARY ===")
        print(f"LLM calls:            {summary['llm_calls']}")
        print(f"Prompt tokens:        {summary['prompt_tokens']}")
        print(f"Completion tokens:    {summary['completion_tokens']}")
        print(f"Total LLM time:       {summary['llm_time_ms']/1000:.2f}s")
        print(f"Total request time:   {summary['request_time_ms']/1000:.2f}s")
        return response
    def process_task(self):

        if not self.classifier:

            return "Classifier not connected"

        classification = self.classifier.classify(self.current_task.title)

        print(
            "CLASSIFICATION:",
            classification,
        )

        category = classification.get("category")

        if category == "conversation":

            return self.direct_response()

        if category == "clarify":

            return self.clarify_response()

        if category == "calculator":

            if not self.executor:

                return "Executor not connected"

            plan = self.calculator_handler.handle(self.current_task.title)

            print(
                "CALCULATOR PLAN:",
                plan,
            )

            self.current_task.set_plan(plan)

            return self.execute_plan(plan)

        if category == "permission":

            return self.permission_response()

        if category == "memory":

            if not self.memory_handler:

                return "Memory handler not connected"

            plan = self.memory_handler.handle(self.current_task.title)

            print(
                "MEMORY PLAN:",
                plan,
            )

            self.current_task.set_plan(plan)

            return self.execute_plan(plan)

        if category == "complex":

            if not self.planner:

                return "Planner not connected"

            plan = self.planner.plan(
                self.current_task.title,
                self.history,
            )

            print(
                "COMPLEX PLAN:",
                plan,
            )

            self.current_task.set_plan(plan)

            return self.execute_plan(plan)

        return "This category is not connected yet."

    def direct_response(self):

        prompt = f"""
You are Baxx, a helpful local AI assistant.

Respond naturally and directly to the user.

User:
{self.current_task.title}

Reply with only the answer to the user.
"""

        response = self.planner.llm.complete(prompt)
        telemetry.record_llm(
              "conversation",
              result["metrics"],
        )
        self.history.append(
            {
                "role": "assistant",
                "content": response,
            }
        )

        return response

    def clarify_response(self):

        return (
            "I need a little more information to understand what you want. "
            "Could you provide more context?"
        )

    def permission_response(self):

        return self.permission_manager.request_permission(self.current_task.title)

    def execute_plan(self, plan):

        if not self.executor:

            return "Executor not connected"

        self.task_manager.executing(self.current_task)

        result = self.executor.execute(plan)

        self.task_manager.completed(
            self.current_task,
            result,
        )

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
