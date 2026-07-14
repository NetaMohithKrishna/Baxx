from core.executor import Executor
from core.conversation import ConversationManager
from core.llm import LLM, start_server
from core.router import Router
from core.tool_manager import ToolManager
from core.planner import Planner
import time

# Load system prompt
with open("system_prompt.txt", "r") as f:
    prompt = f.read()

start_server()


print("🧠 Loading AI...")
llm = LLM(prompt)


print("🧩 Loading planner...")
planner = Planner(llm)


print("🛠️ Loading tools...")
tools = ToolManager()
executor = Executor(tools)

conversation = ConversationManager(planner=planner, executor=executor)

router = Router()


print("\n🤖 Baxx Online")
print("Type 'exit' to quit.\n")


while True:

    user = input("You > ")
    request_start = time.perf_counter()
    # Handle local commands without LLM
    route = router.handle(user)

    if route["action"] == "exit":
        print("\n👋 Goodbye!")
        break

    elif route["action"] == "clear":
        print("\n" * 60)
        continue

    elif route["action"] == "settings":
        print("\nBaxx > Settings are not implemented yet.\n")
        continue

    elif route["action"] == "reset_memory":
        print("\nBaxx > Reset memory is not implemented yet.\n")
        continue
    result = conversation.receive(route["input"])

    print("\nBaxx >", result)

    total_time = time.perf_counter() - request_start

    print("\n----- DEBUG -----")
    print(f"Total : {total_time:.3f} s")
    print("-----------------\n")
