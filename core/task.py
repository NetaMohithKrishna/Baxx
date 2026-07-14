import time
import uuid


class Task:

    def __init__(self, title, context=None):
        self.id = "T-" + str(uuid.uuid4())[:8]
        self.title = title
        self.context = context or {}
        self.status = "created"
        self.created = time.time()
        self.history = []

    def update_status(self, status):
        self.status = status

    def add_history(self, event):
        self.history.append({"time": time.time(), "event": event})

    def summary(self):
        return {"id": self.id, "title": self.title, "status": self.status}
