from datetime import datetime
import os

LOG_FILE = "logs/baxx.log"

os.makedirs("logs", exist_ok=True)


def log(event):
    with open(LOG_FILE, "a") as f:
        f.write(f"[{datetime.now()}] {event}\n")
