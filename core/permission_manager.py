class PermissionManager:

    def __init__(self):

        self.pending_action = None

    def request_permission(self, user_request):

        self.pending_action = {
            "request": user_request,
            "status": "awaiting_confirmation",
        }

        return (
            "This action requires your explicit permission before I can proceed. "
            "Would you like me to continue?"
        )

    def has_pending_action(self):

        return self.pending_action is not None

    def get_pending_action(self):

        return self.pending_action

    def clear(self):

        self.pending_action = None

    def confirm(self):

        if not self.pending_action:

            return {
                "success": False,
                "message": "There is no pending action waiting for permission.",
            }

        action = self.pending_action

        self.clear()

        return {
            "success": True,
            "message": (
                "Permission confirmed. "
                "The requested action is approved for execution."
            ),
            "action": action,
        }

    def deny(self):

        if not self.pending_action:

            return "There is no pending action to cancel."

        self.clear()

        return "Action cancelled."
