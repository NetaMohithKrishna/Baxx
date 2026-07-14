from core.task import Task


class TaskManager:
    def create(self, title, context=None):
        task = Task(title, context)
        task.add_history("Task created")
        return task

    def validate(self, task):
        if not task.title or not task.title.strip():
            task.set_error("Empty task")
            return False

        task.update_status(Task.VALIDATED)
        return True

    def planning(self, task):
        task.update_status(Task.PLANNING)

    def waiting_permission(self, task):
        task.update_status(Task.WAITING_PERMISSION)

    def executing(self, task):
        task.update_status(Task.EXECUTING)

    def completed(self, task, result=None):
        task.set_result(result)
        task.update_status(Task.COMPLETED)

    def failed(self, task, error):
        task.set_error(error)
