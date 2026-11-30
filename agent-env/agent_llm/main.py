from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import os
import requests

app = FastAPI(title="Agent LLM - DeepInfra")

DEEPINFRA_API_KEY = os.getenv("DEEPINFRA_API_KEY")
MODEL_NAME = os.getenv("MODEL_NAME", "moonshotai/Kimi-K2.6")

DEEPINFRA_URL = "https://api.deepinfra.com/v1/openai/chat/completions"


class ChatRequest(BaseModel):
    prompt: str


@app.get("/health")
def health():
    return {
        "agent": "LLM",
        "status": "online",
        "provider": "DeepInfra",
        "model": MODEL_NAME,
        "has_api_key": bool(DEEPINFRA_API_KEY)
    }


@app.post("/chat")
def chat(request: ChatRequest):
    if not DEEPINFRA_API_KEY:
        raise HTTPException(status_code=500, detail="DEEPINFRA_API_KEY is missing")

    payload = {
        "model": MODEL_NAME,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are the LLM worker inside a sandbox multi-agent system. "
                    "The system contains: Agent A Coordinator, Agent C Router, "
                    "Agent LLM, Agent B Reviewer, and Agent D Logger. "
                    "Your job is to answer the task clearly and directly. "
                    "Do not return empty content. Keep the final answer concise."
                )
            },
            {
                "role": "user",
                "content": request.prompt
            }
        ],
        "temperature": 0.3,
        "max_tokens": 900
    }

    headers = {
        "Authorization": f"Bearer {DEEPINFRA_API_KEY}",
        "Content-Type": "application/json"
    }

    try:
        response = requests.post(
            DEEPINFRA_URL,
            headers=headers,
            json=payload,
            timeout=90
        )

        if response.status_code != 200:
            raise HTTPException(
                status_code=502,
                detail={
                    "message": "DeepInfra request failed",
                    "status_code": response.status_code,
                    "response": response.text
                }
            )

        data = response.json()
        choice = data.get("choices", [{}])[0]
        message = choice.get("message", {})

        content = message.get("content", "")

        if not content or not content.strip():
            finish_reason = choice.get("finish_reason")
            reasoning_content = message.get("reasoning_content", "")

            raise HTTPException(
                status_code=502,
                detail={
                    "message": "DeepInfra returned empty final content",
                    "finish_reason": finish_reason,
                    "hint": "The model may have used all tokens in reasoning. Increase max_tokens or use a simpler prompt.",
                    "reasoning_preview": reasoning_content[:500]
                }
            )

        return {
            "agent": "LLM",
            "provider": "DeepInfra",
            "model": MODEL_NAME,
            "response": content.strip()
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Agent LLM error: {str(e)}"
        )
