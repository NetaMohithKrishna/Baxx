import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.llm import LLM, start_server
from core.planner import Planner
from core.tool_manager import ToolManager
from core.executor import Executor
from core.conversation import ConversationManager

# Load prompt
with open("system_prompt.txt", "r") as f:
    prompt = f.read()

print("Starting AI...")
start_server()

llm = LLM(prompt)
planner = Planner(llm)

tools = ToolManager()
executor = Executor(tools)

conversation = ConversationManager(
    planner=planner,
    executor=executor,
)

tests = [
    "hi",
    "who are you?",
    "25*26",
    "Remember my name is Mohith",
    "What is my name?",
    "Explain CPU scheduling",
    "Write a Python function to add two numbers",
    "Write a poem about space",
]

for test in tests:
    print("=" * 60)
    print("USER :", test)

    try:
        response = conversation.receive(test)
        print("BAXX :", response)
    except Exception as e:
        print("ERROR:", e)
