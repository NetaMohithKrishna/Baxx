import json
import os

MEMORY_FILE = "memory.json"


class Memory:

    def __init__(self):
        self.data = self.load()

    def load(self):
        if not os.path.exists(MEMORY_FILE):
            return {}

        try:
            with open(MEMORY_FILE, "r") as f:
                return json.load(f)
        except:
            return {}

    def save(self):
        with open(MEMORY_FILE, "w") as f:
            json.dump(self.data, f, indent=4)

    def remember(self, key, value):
        self.data[key] = value
        self.save()

    def recall(self, key):
        return self.data.get(key)

    def forget(self, key):
        if key in self.data:
            del self.data[key]
            self.save()

    def all(self):
        return self.data
