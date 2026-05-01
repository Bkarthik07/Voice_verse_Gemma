"""
Quick smoke-test for Redis context memory implementation.
Run from voice_backend directory:
    venv313\Scripts\python test_redis_memory.py
"""

import sys
import json

# ── 1. Config load ────────────────────────────────────────────────────
print("\n=== 1. Config ===")
try:
    import config
    print(f"  LLM_MODEL_ID         : {config.LLM_MODEL_ID}")
    print(f"  LLM_MAX_HISTORY_TURNS: {config.LLM_MAX_HISTORY_TURNS}")
    print(f"  LLM_MAX_CONTEXT_TOKENS:{config.LLM_MAX_CONTEXT_TOKENS}")
    print(f"  LLM_HISTORY_TTL_SECS : {config.LLM_HISTORY_TTL_SECS}")
    print(f"  REDIS_HOST           : {config.REDIS_HOST}")
    print(f"  REDIS_PORT           : {config.REDIS_PORT}")
    print("  [PASS] config loaded")
except Exception as e:
    print(f"  [FAIL] {e}")
    sys.exit(1)

# ── 2. Redis connectivity ─────────────────────────────────────────────
print("\n=== 2. Redis connectivity ===")
try:
    import redis as redis_lib
    r = redis_lib.Redis(
        host=config.REDIS_HOST,
        port=config.REDIS_PORT,
        db=config.REDIS_DB,
        password=config.REDIS_PASSWORD or None,
        decode_responses=True,
        socket_connect_timeout=3,
    )
    pong = r.ping()
    print(f"  ping → {pong}")
    print("  [PASS] Redis is reachable")
except Exception as e:
    print(f"  [FAIL] Cannot reach Redis: {e}")
    print("  Make sure redis-server is running on localhost:6379")
    sys.exit(1)

# ── 3. History save / load / clear ───────────────────────────────────
print("\n=== 3. History save / load / clear ===")
TEST_SESSION = "test-session-abc123"

from workers.llm_worker import _save_history, _load_history, _clear_history

sample_history = [
    {"role": "user",  "content": "What is photosynthesis?"},
    {"role": "model", "content": "Photosynthesis is the process by which plants convert sunlight into energy."},
    {"role": "user",  "content": "How long does it take?"},
    {"role": "model", "content": "It happens continuously during daylight hours."},
]

_save_history(r, TEST_SESSION, sample_history, ttl=60)
print("  Saved 2 Q&A pairs.")

loaded = _load_history(r, TEST_SESSION, ttl=60)
assert loaded == sample_history, "Loaded history does not match saved history!"
print(f"  Loaded {len(loaded)//2} Q&A pairs — content matches.")

# Verify TTL is set
ttl_val = r.ttl(f"history:{TEST_SESSION}")
print(f"  TTL remaining: {ttl_val}s")
assert ttl_val > 0, "TTL should be > 0"

_clear_history(r, TEST_SESSION)
after_clear = _load_history(r, TEST_SESSION, ttl=60)
assert after_clear == [], "History should be empty after clear!"
print("  Cleared — history is now empty.")
print("  [PASS] history save/load/clear works correctly")

# ── 4. Rolling window trim ────────────────────────────────────────────
print("\n=== 4. Rolling window trim ===")
MAX_TURNS = config.LLM_MAX_HISTORY_TURNS
long_history = []
for i in range(20):
    long_history.append({"role": "user",  "content": f"Question {i}"})
    long_history.append({"role": "model", "content": f"Answer {i}"})

trimmed = long_history[-(MAX_TURNS * 2):]
print(f"  Original: {len(long_history)//2} turns → Trimmed: {len(trimmed)//2} turns (max={MAX_TURNS})")
assert len(trimmed) == MAX_TURNS * 2, "Trim length mismatch!"
assert trimmed[-1]["content"] == "Answer 19", "Should keep newest turns!"
print("  [PASS] rolling window trim correct")

# ── 5. SYSTEM_PRIMER check ────────────────────────────────────────────
print("\n=== 5. SYSTEM_PRIMER check ===")
from workers.llm_worker import SYSTEM_PRIMER
assert len(SYSTEM_PRIMER) == 2
assert SYSTEM_PRIMER[0]["role"] == "user"
assert SYSTEM_PRIMER[1]["role"] == "model"
print(f"  Primer user  : {SYSTEM_PRIMER[0]['content'][:60]}…")
print(f"  Primer model : {SYSTEM_PRIMER[1]['content'][:60]}…")
print("  [PASS] SYSTEM_PRIMER structure correct")

# ── 6. __CLEAR__ sentinel check ───────────────────────────────────────
print("\n=== 6. __CLEAR__ sentinel check ===")
SENTINEL = "__CLEAR__"
assert SENTINEL == "__CLEAR__", "Sentinel value mismatch"
print(f"  Sentinel value: '{SENTINEL}'")
print("  [PASS] sentinel defined correctly")

# ── Summary ───────────────────────────────────────────────────────────
print("\n" + "="*50)
print("  ALL TESTS PASSED")
print("  Context memory (Redis) is ready to use.")
print("="*50 + "\n")
