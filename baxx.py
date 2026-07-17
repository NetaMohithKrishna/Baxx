import time
from core.calculator_handler import CalculatorHandler
from core.executor import Executor
from core.conversation import ConversationManager
from core.llm import LLM, start_server
from core.router import Router
from core.tool_manager import ToolManager
from core.planner import Planner
from core.classifier import Classifier
from core.memory_handler import MemoryHandler
from core.memory import Memory

# Load system prompt
with open("system_prompt.txt", "r") as f:
    prompt = f.read()

start_server()


print("🧠 Loading AI...")
llm = LLM(prompt)

print("🧩 Loading classifier...")
classifier = Classifier(llm)
calculator_handler = CalculatorHandler(llm)

print("🧠 Loading memory handler...")
memory = Memory()
memory_handler = MemoryHandler(llm, memory)

print("🧩 Loading planner...")
planner = Planner(llm)


print("🛠️ Loading tools...")
tools = ToolManager()
executor = Executor(tools)

conversation = ConversationManager(
    planner=planner,
    executor=executor,
    classifier=classifier,
    calculator_handler=calculator_handler,
    memory_handler=memory_handler,
)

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
    try:

        result = conversation.receive(route["input"])
    except RuntimeError as e:
        result = "I had trouble contacting the AI server. " "Please try again."
        print(
            "\n⚠️ INTERNAL AI ERROR:",
            e,
        )
    except Exception as e:
        result = (
            "Something went wrong while processing " "your request. Please try again."
        )
        print(
            "\n⚠️ UNEXPECTED ERROR:",
            repr(e),
        )

    print("\nBaxx >", result)

    total_time = time.perf_counter() - request_start

    print("\n----- DEBUG -----")
    print(f"Total : {total_time:.3f} s")
    print("-----------------\n")
