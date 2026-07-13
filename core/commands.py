class Commands:

    def run(self, command):

        cmd = command.lower().strip()

        if cmd == "/help":
            return """
Available Commands

/help          Show help
/status        Show Baxx status
/tools         List installed tools
/version       Show version
/about         About Baxx
/exit          Exit Baxx
"""

        elif cmd == "/version":
            return "Baxx v1.0"

        elif cmd == "/about":
            return (
                "Baxx is an offline-first AI assistant.\n"
                "Runs locally using llama.cpp.\n"
                "Designed for productivity, programming, "
                "engineering, and authorized cybersecurity."
            )

        elif cmd == "/tools":
            return """
Installed Tools

✓ Calculator
✓ Date & Time

Coming Soon

• Internet
• Files
• Shell
• Android
"""

        elif cmd == "/status":
            return """
🤖 Baxx Status

Model : model.gguf
Mode  : Offline

Router         ✓
Tool Manager   ✓
Logger         ✓

Internet       ✗
Android        ✗
Voice          ✗
"""

        return None
