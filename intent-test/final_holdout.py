import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from hybrid_benchmark import build_router
from context_engine_v5 import classify_v5

BASE = Path(__file__).resolve().parent.parent


SINGLE = [
    # factual_question
    ("factual_question", "Could you define a semaphore?"),
    ("factual_question", "What does a voltage regulator do?"),
    ("factual_question", "What exactly is a bootloader?"),
    ("factual_question", "What is the purpose of an interrupt vector?"),
    ("factual_question", "What does SPI stand for?"),
    ("factual_question", "What does a pull-down resistor do?"),

    # explanation
    ("explanation", "Walk me through a UART frame."),
    ("explanation", "Teach me how debouncing works."),
    ("explanation", "Break down how DMA moves data."),
    ("explanation", "Help me understand PWM duty cycle."),
    ("explanation", "Explain the basic idea of a bootloader."),
    ("explanation", "Show me how an interrupt reaches its handler."),

    # comparison
    ("comparison", "Contrast I2C with SPI."),
    ("comparison", "How does CAN differ from UART?"),
    ("comparison", "Which is better for long-range telemetry, LoRa or BLE?"),
    ("comparison", "Compare polling with interrupts."),
    ("comparison", "Put DMA and CPU copying side by side."),
    ("comparison", "What are the tradeoffs between RTOS and bare metal?"),

    # calculation
    ("calculation", "Compute 63 multiplied by 14."),
    ("calculation", "Work out 225 divided by 15."),
    ("calculation", "What is 91 minus 37?"),
    ("calculation", "Calculate 48 plus 76."),
    ("calculation", "Find 101 modulo 9."),
    ("calculation", "How much is 17 times 23?"),

    # date_time
    ("date_time", "Can you tell me the current clock time?"),
    ("date_time", "Which date is it today?"),
    ("date_time", "What day of the week is today?"),
    ("date_time", "Give me the date and time right now."),
    ("date_time", "What time are we at?"),
    ("date_time", "Tell me today's date."),

    # memory_recall
    ("memory_recall", "Which controller did I mention for my robot?"),
    ("memory_recall", "Can you remind me what wireless method I chose?"),
    ("memory_recall", "What project details have I told you to remember?"),
    ("memory_recall", "Which hardware did I say I was using?"),
    ("memory_recall", "What do you recall about my setup?"),
    ("memory_recall", "What information about my robot do you still have?"),

    # memory_write
    ("memory_write", "Make a note that my robot uses an IMU."),
    ("memory_write", "Keep this for future conversations: my board is an STM32."),
    ("memory_write", "Record that my project uses LoRa."),
    ("memory_write", "Please save that my robot has four wheels."),
    ("memory_write", "Store the fact that I use an ESP32."),
    ("memory_write", "Add this detail to memory: my robot has two motors."),

    # memory_delete
    ("memory_delete", "Erase the saved fact about my controller."),
    ("memory_delete", "Remove the robot hardware detail from memory."),
    ("memory_delete", "Delete the stored project preference."),
    ("memory_delete", "I don't want that information remembered anymore."),
    ("memory_delete", "Clear the saved detail about my robot."),
    ("memory_delete", "Forget the board choice I gave you."),

    # coding
    ("coding", "Generate C code for an I2C driver."),
    ("coding", "Write a Python parser for serial packets."),
    ("coding", "Implement a circular buffer in C++."),
    ("coding", "Create Verilog for a synchronous counter."),
    ("coding", "Show source code for a UART driver."),
    ("coding", "How would I program a DMA transfer?"),

    # device_action
    ("device_action", "Switch the relay off."),
    ("device_action", "Set the fan to 60 percent."),
    ("device_action", "Read the attached light sensor."),
    ("device_action", "Move the servo to 120 degrees."),
    ("device_action", "Activate the buzzer."),
    ("device_action", "What temperature is the connected sensor reporting?"),

    # search_request
    ("search_request", "Look up the official STM32 datasheet."),
    ("search_request", "Find recent papers on robot swarms."),
    ("search_request", "Search online for LoRa range measurements."),
    ("search_request", "Find the official FreeRTOS queue documentation."),
    ("search_request", "Look for recent work on embedded telemetry."),
    ("search_request", "Search the web for ESP32 low-power modes."),

    # general_chat
    ("general_chat", "I just want to chat for a bit."),
    ("general_chat", "Tell me something unusual."),
    ("general_chat", "I'm just hanging around."),
    ("general_chat", "Say something interesting."),
    ("general_chat", "Let's have a casual conversation."),
    ("general_chat", "I'm killing time."),

    # clarification
    ("clarification", "Could you clarify the last point?"),
    ("clarification", "I didn't quite understand that."),
    ("clarification", "What exactly are you referring to?"),
    ("clarification", "Can you make your previous answer clearer?"),
    ("clarification", "Which part do you mean?"),
    ("clarification", "Please explain what you meant by that."),

    # greeting
    ("greeting", "Hi there Baxx."),
    ("greeting", "Hello assistant."),
    ("greeting", "Hey Baxx."),
    ("greeting", "Good afternoon."),

    # thanks
    ("thanks", "Thanks a lot."),
    ("thanks", "That was useful, thank you."),
    ("thanks", "I appreciate the help."),
    ("thanks", "Much appreciated."),

    # unknown
    ("unknown", "Just handle it somehow."),
    ("unknown", "Make the situation better."),
    ("unknown", "Do whatever seems right."),
    ("unknown", "Fix the thing from before."),
    ("unknown", "Take care of that for me."),
    ("unknown", "Change it somehow."),
]

CONTEXT = [
    [
        ("Explain CAN arbitration.", "explanation"),
        ("Can you go deeper into the priority part?", "follow_up"),
        ("How is CAN different from UART?", "comparison"),
    ],
    [
        ("Write C code for UART.", "coding"),
        ("Now make one for I2C.", "coding"),
        ("What about DMA support?", "follow_up"),
    ],
    [
        ("Search for papers on LoRa mesh.", "search_request"),
        ("Find some on Wi-Fi mesh too.", "search_request"),
        ("Which approach has the longer range?", "comparison"),
    ],
    [
        ("Remember that my board is ESP32.", "memory_write"),
        ("Which board did I tell you about?", "memory_recall"),
        ("Forget that board choice.", "memory_delete"),
    ],
    [
        ("What is a watchdog timer?", "factual_question"),
        ("How does the reset behavior work?", "follow_up"),
        ("Compare it with a brownout detector.", "comparison"),
    ],
    [
        ("What time is it?", "date_time"),
        ("And what date is today?", "date_time"),
        ("What about tomorrow?", "date_time"),
    ],
    [
        ("Turn on the LED.", "device_action"),
        ("Set it to half brightness.", "device_action"),
        ("What happens at full brightness?", "factual_question"),
    ],
    [
        ("Explain DMA.", "explanation"),
        ("I didn't understand the transfer part.", "clarification"),
        ("Can you explain that part again?", "follow_up"),
    ],
    [
        ("What is SPI?", "factual_question"),
        ("What about I2C?", "factual_question"),
        ("Compare the two.", "comparison"),
    ],
    [
        ("Store that my robot has six wheels.", "memory_write"),
        ("What did you save about my robot?", "memory_recall"),
        ("Remove that saved detail.", "memory_delete"),
    ],
]


def main():
    router = build_router()

    cases = []
    case_id = 1

    for expected, text in SINGLE:
        cases.append(
            {
                "id": f"S{case_id}",
                "turns": [{"text": text, "expected": expected}],
            }
        )
        case_id += 1

    for scenario in CONTEXT:
        cases.append(
            {
                "id": f"C{case_id}",
                "turns": [
                    {"text": text, "expected": expected}
                    for text, expected in scenario
                ],
            }
        )
        case_id += 1

    total = 0
    correct = 0
    wrong = []
    total_ms = 0.0

    for case in cases:
        previous_text = ""
        previous_intent = None

        for turn_no, turn in enumerate(case["turns"], 1):
            start = time.perf_counter()

            predicted, source = classify_v5(
                router,
                turn["text"],
                previous_text,
                previous_intent,
            )

            elapsed = (time.perf_counter() - start) * 1000
            total_ms += elapsed
            total += 1

            if predicted == turn["expected"]:
                correct += 1
            else:
                wrong.append(
                    (
                        case["id"],
                        turn_no,
                        turn["text"],
                        turn["expected"],
                        predicted,
                        source,
                    )
                )

            previous_text = turn["text"]
            previous_intent = predicted

    print("================================")
    print("FINAL HOLDOUT RESULT")
    print("================================")
    print(f"Total           : {total}")
    print(f"Correct         : {correct}")
    print(f"Wrong           : {len(wrong)}")
    print(f"Accuracy        : {correct / total * 100:.2f}%")
    print(f"Average latency : {total_ms / total:.2f} ms")

    if wrong:
        print()
        print("WRONG CASES")
        print("--------------------------------")

        for row in wrong:
            print(
                f"{row[0]} turn={row[1]}: "
                f"{row[2]!r} "
                f"expected={row[3]} "
                f"got={row[4]} "
                f"source={row[5]}"
            )


if __name__ == "__main__":
    main()
