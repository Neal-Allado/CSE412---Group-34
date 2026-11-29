import sys
from pathlib import Path
from google import genai
from google.genai import types
from google.genai.errors import APIError

# Define series of fallback models
models = ["gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]

# Define model context
context = Path("AGENT_CONTEXT.md").read_text(encoding="utf-8")
config = types.GenerateContentConfig(system_instruction=context)

# Initialize client
client = genai.Client()

# Get user prompt
prompt = input("Enter AI Prompt: ")

# Generate response
for model_name in models:
    try:
        response = client.models.generate_content(model=model_name, contents=prompt, config=config)
        print(f"{response.text}")
        break
    except APIError as e:
        if e.code == 503:
            print(f"{model_name} unavailable, trying next model...")
        continue
    except Exception as e:
        print(f"{e}")
        continue