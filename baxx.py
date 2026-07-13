from core.llm import LLM
from core.router import Router

with open("system_prompt.txt", "r") as f:
    prompt = f.read()
from core.llm import start_server

start_server()
llm = LLM(prompt)
router = Router()

print("🤖 Baxx Online")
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
