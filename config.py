import os

MODEL_URL = os.environ.get("MODEL_URL", "http://localhost:18082/v1")
MODEL_NAME = os.environ.get("MODEL_NAME", "Qwen3.5-35B-A3B-UD-Q4_K_XL.gguf")
MAX_STEPS = int(os.environ.get("MAX_STEPS", "40"))
MAX_TOOL_OUTPUT = int(os.environ.get("MAX_TOOL_OUTPUT", "8000"))
MAX_TOKENS = int(os.environ.get("MAX_TOKENS", "4096"))
TEMPERATURE = float(os.environ.get("TEMPERATURE", "0.6"))
WORKDIR = os.environ.get("WORKDIR", "/tmp/swebench_workdir")
LOG_DIR = os.environ.get("LOG_DIR", "/home/jinxu/vibecoding/myagent/logs")
DATASET_NAME = os.environ.get("DATASET_NAME", "princeton-nlp/SWE-bench_Lite")
CONTEXT_TOKEN_LIMIT = int(os.environ.get("CONTEXT_TOKEN_LIMIT", "28000"))
