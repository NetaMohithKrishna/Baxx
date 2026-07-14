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

    planner_start = time.perf_counter()

    plan = planner.plan(route["input"])

    planner_time = time.perf_counter() - planner_start

    if plan["action"] == "respond":

        print("\nBaxx >", plan["response"])
        print()


    elif plan["action"] == "tool":

        tool_start = time.perf_counter()

        result = tools.run(
           plan["tool"],
           **plan.get("arguments", {})
        )

        tool_time = time.perf_counter() - tool_start

        final_prompt = f"""
You are Baxx, a helpful local AI assistant.

The user asked:
{user}

A trusted tool already calculated the answer.

Tool result:
{result}

Rules:
- Use the tool result exactly.
- Do NOT recalculate.
- Do NOT modify numbers.
- Do NOT add extra values.
- Give only the final answer to the user.

Answer naturally.
"""
        llm_start = time.perf_counter()

        print("\nBaxx >", result)

        llm_time = time.perf_counter() - llm_start
        total_time = time.perf_counter() - request_start

        print("\n----- DEBUG -----")
        print(f"Planner : {planner_time:.3f} s")
        print(f"Tool    : {tool_time:.3f} s")
        print(f"LLM     : {llm_time:.3f} s")
        print(f"Total   : {total_time:.3f} s")
        print("-----------------\n")
        print("\nBaxx >", answer)
        print()
