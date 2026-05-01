import re
import time
import json
import unicodedata

# Compiled regex covering all Unicode emoji / symbol blocks
_EMOJI_RE = re.compile(
    "["
    "\U0001F600-\U0001F64F"  # emoticons
    "\U0001F300-\U0001F5FF"  # misc symbols & pictographs
    "\U0001F680-\U0001F6FF"  # transport & map
    "\U0001F700-\U0001F77F"  # alchemical
    "\U0001F780-\U0001F7FF"  # geometric shapes extended
    "\U0001F800-\U0001F8FF"  # supplemental arrows
    "\U0001F900-\U0001F9FF"  # supplemental symbols
    "\U0001FA00-\U0001FA6F"  # chess / symbols
    "\U0001FA70-\U0001FAFF"  # symbols & pictographs extended
    "\U00002702-\U000027B0"  # dingbats
    "\U000024C2-\U0001F251"  # enclosed chars
    "]+",
    flags=re.UNICODE,
)


def _clean_for_tts(text: str) -> str:
    """
    Sanitize model output for TTS:
      1. Remove all emoji / Unicode symbols.
      2. Strip markdown formatting (bullets, headers, bold, italic,
         backticks, numbered lists, quote markers).
      3. Collapse excess whitespace.
    """
    # 1. Strip emoji
    text = _EMOJI_RE.sub("", text)
    # 2. Strip markdown: headers (#), bold/italic (*/_), backticks,
    #    bullet points (- / * at line start), numbered lists, blockquotes (>)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)   # headers
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE) # bullets
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.MULTILINE) # numbered
    text = re.sub(r"^\s*>\s*", "", text, flags=re.MULTILINE)     # blockquote
    text = re.sub(r"[*_]{1,3}([^*_]+)[*_]{1,3}", r"\1", text)   # bold/italic
    text = re.sub(r"`{1,3}([^`]*)`{1,3}", r"\1", text)           # code spans
    # 3. Collapse whitespace
    text = re.sub(r"\s+", " ", text)
    return text.strip()


# ---------------------------------------------------------------------------
# Redis History Helper
# ---------------------------------------------------------------------------

def _get_redis_client(config):
    """Create a synchronous Redis client from config."""
    import redis
    return redis.Redis(
        host=config.REDIS_HOST,
        port=config.REDIS_PORT,
        db=config.REDIS_DB,
        password=config.REDIS_PASSWORD or None,
        decode_responses=True,
    )


def _load_history(r, session_id: str, ttl: int) -> list:
    """Load conversation history from Redis. Returns [] on miss or error."""
    try:
        raw = r.get(f"history:{session_id}")
        if raw:
            r.expire(f"history:{session_id}", ttl)   # refresh TTL on access
            return json.loads(raw)
    except Exception as e:
        print(f"[LLM Worker] Redis read error: {e}")
    return []


def _save_history(r, session_id: str, history: list, ttl: int):
    """Persist conversation history to Redis with TTL."""
    try:
        r.setex(f"history:{session_id}", ttl, json.dumps(history))
    except Exception as e:
        print(f"[LLM Worker] Redis write error: {e}")


def _clear_history(r, session_id: str):
    """Delete a session's history from Redis."""
    try:
        r.delete(f"history:{session_id}")
        print(f"[LLM Worker] Cleared history for session {session_id[:8]}")
    except Exception as e:
        print(f"[LLM Worker] Redis delete error: {e}")


def _sanitize_history(history: list) -> list:
    """
    Ensure the history strictly alternates user/model roles.
    Drops any consecutive duplicate-role entries (keeping the last one)
    so that apply_chat_template never sees an invalid sequence.
    """
    sanitized = []
    for msg in history:
        if sanitized and sanitized[-1]["role"] == msg["role"]:
            # Replace the previous duplicate with the newer message
            sanitized[-1] = msg
        else:
            sanitized.append(msg)
    # History must start with 'user'
    while sanitized and sanitized[0]["role"] != "user":
        sanitized.pop(0)
    return sanitized


def _trim_history(history: list, tokenizer, max_context_tokens: int) -> list:
    """
    Drop the oldest Q&A pairs (2 items at a time) until the full history
    fits within max_context_tokens. Always keeps at least the last turn.
    Guarantees the list starts with a 'user' message before encoding.
    """
    while len(history) > 2:
        # Ensure history starts on a user turn before encoding
        while history and history[0]["role"] != "user":
            history.pop(0)
        encoded = tokenizer.apply_chat_template(history, tokenize=True,
                                                 add_generation_prompt=False)
        if len(encoded) <= max_context_tokens:
            break
        history = history[2:]   # drop oldest user+model pair
    return history


# ---------------------------------------------------------------------------
# LLM Worker Process  – 
# ---------------------------------------------------------------------------

SYSTEM_PRIMER = [
    {
        "role": "user",
        "content": (
            "You are a science voice assistant. "
            "You ONLY answer questions related to science topics such as physics, chemistry, "
            "biology, astronomy, earth science, environmental science "
            "If the user asks about anything that is NOT a science topic, respond with exactly: "
            "'I am not familiar with that. I can only help with science-related questions.' "
            "You must ONLY respond with plain spoken English words and sentences. "
            "NEVER use emojis, emoticons, Unicode symbols, bullet points, numbered lists, "
            "headers, asterisks, dashes, or any markdown formatting whatsoever. "
            "Every response must be readable aloud as natural speech with no special characters. "
            "Keep your answers concise and direct."
        ),
    },
    {
        "role": "model",
        "content": (
            "Understood. I am a science assistant. I will only answer science-related questions "
            "and respond in plain spoken English with no emojis, symbols, or formatting. "
            "For anything outside of science, I will say I am not familiar with that."
        ),
    },
]


def llm_worker(text_stt, text_llm, db_out=None):
    """
    Worker process that performs LLM inference on transcribed text from STT.
    quantization and Redis-backed conversation context memory.

    Pipeline:
        text_stt  →  [LLM]  →  text_llm
        text_stt  →  [LLM]  →  db_out   (Q&A pairs for MongoDB storage)

    Special sentinel on text_stt:
        (session_id, "__CLEAR__", None)  →  clears Redis history for that session

    Each item on text_stt : (session_id, transcribed_text, t_stt_end)
    Each item on text_llm : (session_id, sentence, is_end_marker, t_stt_end)
    Each item on db_out   : (session_id, question, full_answer, duration_ms)
    """
    import config
    import torch
    from transformers import (
        AutoTokenizer,
        AutoModelForCausalLM,
        BitsAndBytesConfig,
        TextStreamer,
    )

    # ------------------------------------------------------------------
    # 1. Device / dtype
    # ------------------------------------------------------------------
    if torch.cuda.is_available():
        device = "cuda"
        print("[LLM Worker] CUDA available — loading model on GPU.")
    else:
        device = "cpu"
        print("[LLM Worker] No CUDA — loading model on CPU (this will be slow).")

    # ------------------------------------------------------------------
    # 2. 4-bit quantization config (BitsAndBytes NF4)
    # ------------------------------------------------------------------
    use_4bit = getattr(config, "LLM_4BIT", True) and device == "cuda"

    bnb_config = None
    if use_4bit:
        bnb_config = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.bfloat16,
        )
        print("[LLM Worker] 4-bit NF4 quantization enabled (BitsAndBytes).")
    else:
        print("[LLM Worker] Running in full precision (4-bit disabled or CPU).")

    # ------------------------------------------------------------------
    # 3. Load tokenizer
    # ------------------------------------------------------------------
    hf_token = getattr(config, "HF_TOKEN", None) or None
    # print(f"[LLM Worker] Loading tokenizer: {config.LLM_MODEL_ID}")
    tokenizer = AutoTokenizer.from_pretrained(config.LLM_MODEL_ID, token=hf_token)

    # ------------------------------------------------------------------
    # 4. Load model
    # ------------------------------------------------------------------
    print("[LLM Worker] Loading model:")
    load_kwargs = dict(
        pretrained_model_name_or_path=config.LLM_MODEL_ID,
        device_map="auto" if device == "cuda" else None,
        token=hf_token,
    )
    
    if bnb_config:
        load_kwargs["quantization_config"] = bnb_config
    else:
        load_kwargs["torch_dtype"] = torch.float32

    model = AutoModelForCausalLM.from_pretrained(**load_kwargs)

    if device == "cpu":
        model = model.to(device)

    model.eval()

    # ------------------------------------------------------------------
    # 5. Connect to Redis
    # ------------------------------------------------------------------
    redis_client = None
    try:
        redis_client = _get_redis_client(config)
        redis_client.ping()
        print("[LLM Worker] Redis connected — context memory enabled.")
    except Exception as e:
        print(f"[LLM Worker] WARNING: Redis not available ({e}). Running without context memory.")
        redis_client = None

    max_history_turns  = getattr(config, "LLM_MAX_HISTORY_TURNS",  6)
    max_context_tokens = getattr(config, "LLM_MAX_CONTEXT_TOKENS", 900)
    history_ttl        = getattr(config, "LLM_HISTORY_TTL_SECS",   7200)

    print("[LLM Worker] Model ready. Waiting for input…")

    # ------------------------------------------------------------------
    # 6. Custom streamer – pushes sentences to TTS queue and buffers DB
    # ------------------------------------------------------------------
    class QueueTextStreamer(TextStreamer):
        def __init__(self, tokenizer, session_id, out_queue,
                     t_stt_end, t_llm_start, question,
                     db_queue, prompt_len, **kwargs):
            super().__init__(tokenizer, **kwargs)
            self.session_id    = session_id
            self.out_queue     = out_queue
            self.t_stt_end     = t_stt_end
            self.t_llm_start   = t_llm_start
            self.question      = question
            self.db_queue      = db_queue
            self.prompt_len    = prompt_len
            self.text_buffer   = ""
            self.full_answer   = ""

        def on_finalized_text(self, text: str, stream_end: bool = False):
            self.text_buffer += text

            # Flush on sentence boundary or end-of-stream
            if stream_end or re.search(r'[.?!]\s*$', self.text_buffer):
                sentence = self.text_buffer.strip()
                sentence = re.sub(r'<[^>]+>', '', sentence).strip()  # strip HTML tags
                sentence = _clean_for_tts(sentence)                   # strip emoji + markdown
                if sentence:
                    latency = time.time() - self.t_llm_start
                    print(f"[LLM]  Sentence ({latency:.3f}s): {sentence}")
                    self.out_queue.put((self.session_id, sentence, False, self.t_stt_end))
                    self.full_answer += (" " if self.full_answer else "") + sentence
                self.text_buffer = ""

            if stream_end:
                # Signal TTS that generation is complete
                self.out_queue.put((self.session_id, "", True, self.t_stt_end))
                # Persist Q&A to MongoDB via db_out queue
                if self.db_queue and self.full_answer:
                    duration_ms = int((time.time() - self.t_stt_end) * 1000)
                    self.db_queue.put((
                        self.session_id,
                        self.question,
                        self.full_answer.strip(),
                        duration_ms,
                    ))

    # ------------------------------------------------------------------
    # 7. Main inference loop
    # ------------------------------------------------------------------
    while True:
        try:
            item = text_stt.get()
            if item is None:
                break

            session_id, text, t_stt_end = item

            # ── Handle clear sentinel (sent on WebSocket disconnect) ──
            if text == "__CLEAR__":
                if redis_client:
                    _clear_history(redis_client, session_id)
                continue

            t_llm_start = time.time()
            print(f"[LLM]  Input: {text}")

            # ── Load history from Redis ───────────────────────────────
            if redis_client:
                history = _load_history(redis_client, session_id, history_ttl)
                history = _sanitize_history(history)   # repair any broken sequences
            else:
                history = []

            # ── Append new user turn ──────────────────────────────────
            history.append({"role": "user", "content": text})

            # ── Rolling window: drop oldest pairs beyond max turns ────
            max_msgs = max_history_turns * 2      # each turn = user + model
            if len(history) > max_msgs:
                history = history[-max_msgs:]

            # ── Token-budget trim (fine-grained fallback) ─────────────
            if len(history) > 2:
                history = _trim_history(history, tokenizer, max_context_tokens)

            # ── Build full message list: system primer + history ──────
            messages = SYSTEM_PRIMER + history

            # ── Apply  chat template ─────────────────────────────
            prompt = tokenizer.apply_chat_template(
                messages,
                tokenize=False,
                add_generation_prompt=True,
            )

            inputs = tokenizer(
                prompt,
                return_tensors="pt",
                truncation=True,
                max_length=1024,
            ).to(device)

            prompt_len = inputs["input_ids"].shape[-1]

            streamer = QueueTextStreamer(
                tokenizer,
                session_id=session_id,
                out_queue=text_llm,
                t_stt_end=t_stt_end,
                t_llm_start=t_llm_start,
                question=text,
                db_queue=db_out,
                prompt_len=prompt_len,
                skip_prompt=True,
                skip_special_tokens=True,
            )

            gen_kwargs = dict(
                **inputs,
                max_new_tokens=config.LLM_MAX_NEW_TOKENS,
                do_sample=config.LLM_DO_SAMPLE,
                temperature=config.LLM_TEMPERATURE if config.LLM_DO_SAMPLE else 1.0,
                top_p=getattr(config, "LLM_TOP_P", 0.9) if config.LLM_DO_SAMPLE else 1.0,
                repetition_penalty=1.1,
                streamer=streamer,
                pad_token_id=tokenizer.eos_token_id,
            )

            with torch.no_grad():
                model.generate(**gen_kwargs)

            # ── Append assistant reply to history and save to Redis ───
            # Strip emoji / non-ASCII so we don't save purely decorative tokens
            import unicodedata
            full_answer_clean = streamer.full_answer.strip()
            full_answer_clean = "".join(
                ch for ch in full_answer_clean
                if unicodedata.category(ch) not in ("So", "Cs")
            ).strip()
            if full_answer_clean and redis_client:
                history.append({"role": "model", "content": full_answer_clean})
                _save_history(redis_client, session_id, history, history_ttl)
                print(f"[LLM]  History saved | session={session_id[:8]} | turns={len(history)//2}")
            elif not full_answer_clean:
                print(f"[LLM]  Skipped saving empty/emoji-only response for session={session_id[:8]}")

        except Exception as e:
            print(f"[LLM Worker]  Error: {e}")
            import traceback
            traceback.print_exc()
