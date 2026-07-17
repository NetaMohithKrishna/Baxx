import time
import uuid


class Task:
    # Standard task statuses
    CREATED = "created"
    VALIDATED = "validated"
    PLANNING = "planning"
    WAITING_PERMISSION = "waiting_permission"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"

    def __init__(self, title, context=None):
        self.id = "T-" + str(uuid.uuid4())[:8]
        self.title = title
        self.context = context or {}

        self.status = Task.CREATED
        self.created = time.time()

        # Planner output
        self.plan = None

        # Executor output
        self.result = None

        # Error information
        self.error = None

        # Permission state
        self.permission_required = False
        self.permission_granted = False

        # Event history
        self.history = []

    def update_status(self, status):
        self.status = status
        self.add_history(f"Status -> {status}")

    def set_plan(self, plan):
        self.plan = plan
        self.add_history("Planner created execution plan")

    def set_result(self, result):
        self.result = result
        self.add_history("Execution completed")

    def set_error(self, error):
        self.error = error
        self.status = Task.FAILED
        self.add_history(f"Error: {error}")

    def add_history(self, event):
        self.history.append(
            {
                "time": time.time(),
                "event": event,
            }
        )

    def summary(self):
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "created": self.created,
        }
