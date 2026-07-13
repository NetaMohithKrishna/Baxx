from core.llm import LLM, start_server
from core.router import Router
from core.memory import Memory

with open("system_prompt.txt", "r") as f:
    prompt = f.read()

print("🚀 Starting llama server...")
start_server()

print("🧠 Loading AI...")
llm = LLM(prompt)

print("💾 Loading memory...")
memory = Memory()

print("🛠️ Loading tools...")
router = Router()

print("\n🤖 Baxx Online")
print("Type 'exit' to quit.\n")

while True:
    user = input("You > ")

    action, data = router.handle(user)

    if action == "exit":
        print("\n👋 Goodbye!")
        break

    elif action == "python":
        print("\nBaxx >", data)
        print()

    elif action == "llm":
        try:
            answer = llm.ask(data)
            print("\nBaxx >", answer)
            print()

        except Exception as e:
            print("\nError:", e)
