"""Tests never use personal credentials, external services or live account history."""

import os

os.environ["PYTHON_DOTENV_DISABLED"] = "1"
os.environ["ENABLE_TFT_DEMO"] = "false"
os.environ["DEMO_USER_ID"] = "100"
for key in (
    "SUPABASE_URL",
    "SUPABASE_PUBLISHABLE_KEY",
    "SUPABASE_ANON_KEY",
    "SUPABASE_SERVICE_KEY",
    "GEMINI_API_KEY",
    "HEALTHAI_TFT_CHECKPOINT",
):
    os.environ.pop(key, None)
