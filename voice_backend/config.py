import os
from dotenv import load_dotenv

load_dotenv()

# ── Hugging Face Auth ─────────────────────────────────────────────────
HF_TOKEN = os.getenv("HUGGINGFACE_TOKEN", None)

# ── General ──────────────────────────────────────────────────────────
SAMPLE_RATE = 16000
CHUNK_SIZE  = 1024

# ── Whisper (STT) ────────────────────────────────────────────────────
WHISPER_MODEL   = "tiny.en"
WHISPER_THREADS = max(1, os.cpu_count() // 2)

# ── LLM ─────────────────────────────────────────────────
LLM_MODEL_ID       = "google/gemma-2-2b-it"
LLM_MAX_NEW_TOKENS = 80           # voice replies need at most 2-3 short sentences
LLM_DO_SAMPLE      = False        # greedy decoding — faster & more deterministic
LLM_TEMPERATURE    = 1.0          # unused when DO_SAMPLE=False
LLM_TOP_P          = 1.0          # unused when DO_SAMPLE=False
LLM_4BIT           = True          # Enable BitsAndBytes 4-bit quantization
ADAPTER_PATH               = None  # No LoRA adapter for Gemma base
ADAPTER_GDRIVE_FOLDER_ID   = None

# ── LLM Context Memory ───────────────────────────────────────
LLM_MAX_HISTORY_TURNS  = 4     # 4 turns reduces prefill token cost vs 6
LLM_MAX_CONTEXT_TOKENS = 700   # tighter budget keeps prompts shorter
LLM_HISTORY_TTL_SECS   = 7200  # Redis TTL: 2 hours of inactivity drops history

# ── Redis (context memory store) ──────────────────────────────
REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_DB   = int(os.getenv("REDIS_DB",   "0"))
REDIS_PASSWORD = os.getenv("REDIS_PASSWORD", None)

# ── Piper TTS ────────────────────────────────────────────────────────
TTS_MODEL_PATH  = "en_US-amy-medium.onnx"
TTS_CONFIG_PATH = "en_US-amy-medium.onnx.json"
TTS_MODEL_URL   = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/amy/medium/en_US-amy-medium.onnx"
TTS_CONFIG_URL  = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/amy/medium/en_US-amy-medium.onnx.json"

# ── Queue sizes ──────────────────────────────────────────────────────
QUEUE_MAXSIZE = 50

# ── TiDB Cloud ───────────────────────────────────────────────────────
_raw_tidb = os.getenv("TIDB_URL", "")
# Ensure the correct async driver prefix
if _raw_tidb.startswith("mysql://"):
    TIDB_URL = _raw_tidb.replace("mysql://", "mysql+aiomysql://", 1)
elif _raw_tidb.startswith("mysql+asyncmy://"):
    TIDB_URL = _raw_tidb.replace("mysql+asyncmy://", "mysql+aiomysql://", 1)
else:
    TIDB_URL = _raw_tidb

TIDB_CA_PATH = os.getenv("TIDB_CA_PATH", "./ca.pem")

# ── MongoDB Atlas ────────────────────────────────────────────────────
MONGO_URL = os.getenv("MONGO_URL", "")

# ── JWT Auth ─────────────────────────────────────────────────────────
JWT_SECRET                   = os.getenv("JWT_SECRET", "change-me-in-production")
JWT_ALGORITHM                = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES  = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30"))
REFRESH_TOKEN_EXPIRE_DAYS    = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "30"))