import json
import time
from pathlib import Path

from semantic_router import Route
from semantic_router.routers import SemanticRouter
from semantic_router.encoders import FastEmbedEncoder


BASE = Path(__file__).resolve().parent.parent
CASES_FILE = Path(
    __import__("os").environ.get(
        "BAXX_INTENT_CASES",
        str(BASE / "intent" / "cases.jsonl"),
    )
)


ROUTE_SEEDS = {'greeting': ['hi',
              'hello',
              'hey Baxx',
              'good morning',
              'are you there',
              'hello assistant'],
 'thanks': ['thanks',
            'thank you',
            'thanks for helping',
            'I appreciate that',
            'that was helpful',
            'much appreciated'],
 'factual_question': ['what is UART',
                      'what is an ESP32',
                      'what does UART mean',
                      'what does GPIO stand for',
                      'define a microcontroller',
                      'what is PWM',
                      'what is LoRa',
                      'what does SPI mean',
                      'what is a timer peripheral',
                      'how many GPIO pins does this microcontroller have'],
 'explanation': ['explain UART',
                 'explain how UART works',
                 'teach me UART',
                 'walk me through PWM',
                 'help me understand interrupts',
                 'explain this concept step by step',
                 'how does UART work',
                 'how does PWM work',
                 'can you explain how PWM works',
                 'why does this circuit work this way'],
 'comparison': ['compare ESP32 and STM32',
                'compare LoRa and Wi-Fi',
                'what is the difference between ESP32 and STM32',
                'ESP32 versus STM32',
                'LoRa vs Wi-Fi',
                'which is better ESP32 or STM32',
                'how are these two technologies different'],
 'calculation': ['calculate 25 times 37',
                 'solve 125 divided by 5',
                 'what is 84 plus 19',
                 'calculate this arithmetic expression',
                 'do this math problem',
                 'work out the numerical answer'],
 'date_time': ['what time is it',
               "what is today's date",
               'tell me the current time',
               'what day is today',
               'show me the current date',
               'what is the current time'],
 'memory_recall': ['what do you remember about my project',
                   'what did I tell you about my robot',
                   'what did I tell you about my robot before',
                   'do you remember what microcontroller I use',
                   'what hardware did I say I use',
                   'what hardware does my swarm robot use',
                   'what hardware does my robot use',
                   'which components did I tell you about',
                   'recall the information I gave you',
                   'what do you know about my setup',
                   'what did I previously tell you about my hardware',
                   'tell me what you remember about my robot'],
 'memory_write': ['remember that my robot uses ESP32',
                  'remember this information',
                  'save this to memory',
                  'store this information',
                  'keep a note of this',
                  'save this fact for later',
                  'remember that my project uses LoRa',
                  'save this: my robot uses four motors',
                  'store that my robot uses four motors',
                  'remember that my project budget is 1500 rupees'],
 'memory_delete': ['forget what I told you about my robot',
                   'forget that my robot uses LoRa',
                   'forget that my project uses ESP32',
                   'forget this saved information',
                   'forget this memory',
                   'forget what you stored',
                   'delete this memory',
                   'delete the stored information',
                   'erase the saved memory',
                   'remove this from memory',
                   'remove the memory about my robot',
                   'delete what you remembered about my project'],
 'follow_up': ['tell me more about that',
               'tell me more about it',
               'continue your previous answer',
               'go into more detail about that',
               'expand on your last answer',
               'continue from there',
               'what about the second one',
               'what about that part',
               'can you explain that part further',
               'please explain that part further',
               'expand on what you just explained'],
 'coding': ['write C code for UART',
            'write Python code for this',
            'show me the code',
            'implement this in C',
            'generate Verilog for a mux',
            'write code to initialize UART',
            'how do I implement this in C'],
 'device_action': ['turn on the LED',
                   'turn off the motor',
                   'set the motor speed',
                   'read the temperature sensor',
                   'control the connected device',
                   'change the hardware setting'],
 'search_request': ['search the web for ESP32 power consumption',
                    'look this up online',
                    'find recent papers about LoRa',
                    'search for documentation',
                    'find information online',
                    'look up the STM32 UART documentation',
                    'find recent research on this topic'],
 'general_chat': ["I'm bored",
                  "let's talk",
                  'talk with me',
                  'say something interesting',
                  'tell me something interesting',
                  'I just want to chat',
                  "let's have a conversation",
                  'tell me something fun',
                  "let's talk about something interesting"],
 'clarification': ['what do you mean by that',
                   'what exactly did you mean',
                   'can you clarify that',
                   'clarify your last answer',
                   'which part are you referring to',
                   'can you rephrase that'],
 'unknown': ['do the thing I mentioned',
             'make it like before',
             'handle that somehow',
             'change it the way I want',
             'do what I said earlier',
             'fix it somehow']}


def load_cases():
    if not CASES_FILE.exists():
        raise FileNotFoundError(
            f"Missing benchmark cases: {CASES_FILE}"
        )

    cases = []

    with CASES_FILE.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                cases.append(json.loads(line))

    return cases


def build_router():
    routes = [
        Route(
            name=name,
            utterances=utterances,
        )
        for name, utterances in ROUTE_SEEDS.items()
    ]

    print("Loading FastEmbed encoder...")
    start = time.perf_counter()

    encoder = FastEmbedEncoder()

    router = SemanticRouter(
        encoder=encoder,
        routes=routes,
        auto_sync="local",
    )

    elapsed = (time.perf_counter() - start) * 1000
    print(f"Router ready in {elapsed:.2f} ms")

    return router


def main():
    cases = load_cases()
    router = build_router()

    correct = 0
    wrong = 0
    unmatched = 0
    total_latency = 0.0

    wrong_cases = []
    unmatched_cases = []

    print()
    print("================================")
    print("Semantic Router Benchmark")
    print("================================")

    for case in cases:
        text = case["text"]
        expected = case["intent"]

        start = time.perf_counter()
        result = router(text)
        elapsed = (time.perf_counter() - start) * 1000
        total_latency += elapsed

        predicted = result.name if result is not None else None

        if predicted == expected:
            status = "OK"
            correct += 1

        elif predicted is None:
            status = "UNMATCHED"
            unmatched += 1
            wrong += 1
            unmatched_cases.append(case)

        else:
            status = "WRONG"
            wrong += 1
            wrong_cases.append((case, predicted))

        print(
            f"[{status:9}] "
            f"{case['id']:>2} "
            f"expected={expected:18} "
            f"got={str(predicted):18} "
            f"{elapsed:7.2f} ms "
            f"| {text}"
        )

    total = len(cases)
    accuracy = (correct / total * 100) if total else 0.0
    avg_latency = total_latency / total if total else 0.0

    print()
    print("================================")
    print("RESULT")
    print("================================")
    print(f"Total           : {total}")
    print(f"Correct         : {correct}")
    print(f"Wrong           : {wrong}")
    print(f"Unmatched       : {unmatched}")
    print(f"Accuracy        : {accuracy:.2f}%")
    print(f"Average latency : {avg_latency:.2f} ms")
    print("================================")

    if wrong_cases:
        print()
        print("WRONG CASES")
        print("================================")

        for case, predicted in wrong_cases:
            print(
                f"{case['id']:>2}: "
                f"{case['text']!r} "
                f"expected={case['intent']} "
                f"got={predicted}"
            )

    if unmatched_cases:
        print()
        print("UNMATCHED CASES")
        print("================================")

        for case in unmatched_cases:
            print(
                f"{case['id']:>2}: "
                f"{case['text']!r} "
                f"expected={case['intent']}"
            )


if __name__ == "__main__":
    main()
