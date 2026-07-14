import importlib
import os


class PluginManager:
    def __init__(self):
        self.plugins = {}

    def load_plugins(self):
        plugin_dir = "plugins"

        if not os.path.exists(plugin_dir):
            return

        for file in os.listdir(plugin_dir):
            if file.endswith(".py") and not file.startswith("_"):
                name = file[:-3]
                module = importlib.import_module(f"plugins.{name}")
                self.plugins[name] = module

    def get(self, name):
        return self.plugins.get(name)

    def list_plugins(self):
        return list(self.plugins.keys())
