from core.llm import LLM

with open("prompt.txt", "r") as f:
    prompt = f.read()

llm = LLM(prompt)

print("🤖 Baxx Online")
print("Type 'exit' to quit.\n")

while True:

    user = input("You > ")

    if user.lower() == "exit":
        break

    try:
        answer = llm.ask(user)
        print("\nBaxx >", answer)
        print()

    except Exception as e:
        print("\nError:", e)
