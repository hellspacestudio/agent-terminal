"""Example judge command. Shows the protocol; swap the scoring for an LLM call.

stdin : {"task": "...", "keywords": ["..."], "output": ["line", ...]}
stdout: one number from 0 (unrelated) to 1 (fully on-task)
"""
import json
import sys

data = json.load(sys.stdin)

# --- replace this block with a call to your LLM of choice -------------------
# e.g. send: f"Task: {data['task']}\nOutput:\n{lines}\nReply with a 0-1 score."
words = [w.lower() for w in data["keywords"]]
lines = data["output"]
hits = sum(any(w in line.lower() for w in words) for line in lines)
score = hits / len(lines) if lines else 1.0
# -----------------------------------------------------------------------------

print(f"{score:.2f}")
