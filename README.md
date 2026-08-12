# Baxx

**Baxx** is a local AI assistant that runs completely on your machine using **llama.cpp** and a **GGUF language model**. It supports conversation, memory, calculator tools, and a modular architecture designed for future expansion.

Baxx is designed to work on:

* **WSL / Ubuntu (Windows)**
* **Linux**
* **Termux (Android)**

---

# Installation Flow

**Every new user should install Baxx v1 first using `setup.sh`, and then upgrade to the latest available version using `upgrade.sh`.**

The repository is organized so that:

* **master** → Stable Baxx v1 installer
* **Latest version branch** → Newest Baxx release

---

# Step 1 — Clone the Repository

```bash
git clone https://github.com/NetaMohithKrishna/Baxx.git
cd Baxx
```

---

# Step 2 — Run the One-Click Installer

Make the installer executable:

```bash
chmod +x setup.sh
```

Run it:

```bash
./setup.sh
```

The installer automatically:

* Installs Python and required system packages
* Creates a Python virtual environment
* Installs Python dependencies
* Clones a stable version of **llama.cpp**
* Builds **llama-server**
* Configures your PATH
* Creates the `models/` directory

At the end of the installation you should see:

```text
llama-server installed successfully.
```
## Verify the Installation

Before downloading a model, verify that `llama-server` is available:

```bash
which llama-server
llama-server --version
```

Expected output:

```text
/usr/local/bin/llama-server
```

or another valid path.

If `which llama-server` returns nothing, run:

```bash
source ~/.bashrc
```

or restart the terminal before continuing.

---

# Step 3 — Download a GGUF Model

Baxx **does not force a specific model**. You can use **any GGUF model supported by llama.cpp**.

## Recommended Model

For most users, I recommend:

**Qwen2.5-3B-Instruct-Q4_K_M.gguf**

It provides an excellent balance of:

* Strong prompt following
* Good conversational quality
* Low hallucination rate
* Fast performance
* Compatibility with both **WSL** and **Termux**

Approximate size: **~2 GB**

---

## Download the Recommended Model

Create the models directory (if it does not already exist):

```bash
mkdir -p models
```

Download the model:

```bash
wget -O models/model.gguf \
https://huggingface.co/bartowski/Qwen2.5-3B-Instruct-GGUF/resolve/main/Qwen2.5-3B-Instruct-Q4_K_M.gguf
```

Copy it to the location expected by Baxx:

```bash
cp models/model.gguf model.gguf
```

Verify:

```bash
ls -lh model.gguf
```

You should see a file around **2 GB**.

---

# Expected Folder Structure

```text
Baxx/
├── baxx.py
├── model.gguf
├── setup.sh
├── upgrade.sh
├── system_prompt.txt
├── memory.json
├── permissions.json
├── core/
└── tools/
```

---

# Step 4 — Run Baxx v1

Activate the virtual environment:

```bash
source .venv/bin/activate
```

Start Baxx:

```bash
python3 baxx.py
```

You are now running the stable **Baxx v1**.

---

# Upgrade to the Latest Baxx Version

After successfully running v1, upgrade to the newest available version.

Make the upgrade script executable:

```bash
chmod +x upgrade.sh
```

Run it:

```bash
./upgrade.sh
```

The upgrade script automatically:

* Fetches the latest repository changes
* Switches to the repository's latest version branch
* Pulls the newest available commit

This means you will always upgrade to the **latest Baxx version**, whether it is **v2, v3, v4, or any future release**.

---

# Run the Latest Version

After the upgrade:

```bash
source .venv/bin/activate
python3 baxx.py
```

---

# Typical User Workflow

## First-Time Installation

```bash
git clone https://github.com/NetaMohithKrishna/Baxx.git
cd Baxx

chmod +x setup.sh
./setup.sh

mkdir -p models
wget -O models/model.gguf \
https://huggingface.co/bartowski/Qwen2.5-3B-Instruct-GGUF/resolve/main/Qwen2.5-3B-Instruct-Q4_K_M.gguf

cp models/model.gguf model.gguf

source .venv/bin/activate
python3 baxx.py
```

## Upgrade Later

```bash
./upgrade.sh
source .venv/bin/activate
python3 baxx.py
```

This guarantees that every installation starts from the stable **Baxx v1** environment before upgrading to the **latest available Baxx release**.

---

# Alternative Models

You can replace `model.gguf` with any compatible GGUF model.

Some good alternatives:

| Model                            | Best For                             |
| -------------------------------- | ------------------------------------ |
| **Qwen2.5-3B-Instruct-Q4_K_M**   | Best overall balance                 |
| **Qwen2.5-1.5B-Instruct-Q4_K_M** | Faster on low-memory phones          |
| **Llama 3.2 3B Instruct**        | Strong conversation quality          |
| **Mistral 7B Instruct**          | Better reasoning (requires more RAM) |

Simply place your chosen model in the Baxx directory as:

```text
model.gguf
```

---

# Troubleshooting

## `llama-server: command not found`

Run:

```bash
source ~/.bashrc
```

or restart your terminal.

---

## Missing `model.gguf`

Place a GGUF model in the root Baxx directory:

```text
Baxx/model.gguf
```

---

## Virtual Environment Not Active

Activate it:

```bash
source .venv/bin/activate
```

---

## Verify `llama-server`

Run:

```bash
llama-server --help
```

If it prints help information, `llama-server` is installed correctly.

---

# Author

**Neta Mohith Krishna**

Baxx is a personal local AI assistant project focused on privacy, modularity, and local-first intelligence.
