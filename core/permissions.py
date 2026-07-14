import json
import os


class PermissionManager:
    def __init__(self):
        self.file = "permissions.json"

        if not os.path.exists(self.file):
            with open(self.file, "w") as f:
                json.dump({}, f)

        with open(self.file, "r") as f:
            self.permissions = json.load(f)

    def ask(self, permission, reason):
        if self.permissions.get(permission) == "always":
            return True

        print(f"\n🔒 Permission Required")
        print(f"Action : {permission}")
        print(f"Reason : {reason}")

        choice = input("\nAllow? (y = once / a = always / n = no): ").lower()

        if choice == "a":
            self.permissions[permission] = "always"

            with open(self.file, "w") as f:
                json.dump(self.permissions, f, indent=4)

            return True

        return choice == "y"
