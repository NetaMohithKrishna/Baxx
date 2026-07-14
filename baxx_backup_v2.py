from core.llm import LLM, start_server
from core.planner import Planner
from core.tool_manager import ToolManager

with open("system_prompt.txt", "r") as f:
    prompt = f.read()


print("🚀 Starting llama server...")
start_server()

print("🧠 Loading AI...")
llm = LLM(prompt)

print("🧩 Loading planner...")
planner = Planner(llm)

print("🛠️ Loading tools...")
tools = ToolManager()


print("\n🤖 Baxx Online")
print("Type 'exit' to quit.\n")


while True:

    user = input("You > ")

    if user.lower().strip() in ["exit", "quit"]:
        print("\n👋 Goodbye!")
        break


    try:

        # Ask planner what to do
        plan = planner.plan(user)


        # Direct response
        if plan["action"] == "respond":

            print("\nBaxx >", plan["response"])
            print()


        # Tool execution
        elif plan["action"] == "tool":

            result = tools.run(
                plan["tool"],
                **plan.get("arguments", {})
            )


            print("\nTool result:", result)
            print()


    except Exception as e:

        print("\nError:", e)
