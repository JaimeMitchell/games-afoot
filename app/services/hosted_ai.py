"""Free hosted inference or an explicitly configured loopback Ollama model."""
import os, json, time, logging, threading
from urllib.request import Request, urlopen
from .providers import AGENT
LOG=logging.getLogger(__name__)
_lock=threading.Lock()
_until={}

def local_model():
    return os.environ.get("GAMES_AFOOT_OLLAMA_MODEL", "").strip()


def providers():
    if model := local_model():
        return [("ollama", "http://127.0.0.1:11434/v1/chat/completions", "ollama", model)]
    rows=[]
    key=os.getenv("MISTRAL_API_KEY")
    if key and os.getenv("MISTRAL_INCLUDED_API") == "1":
        rows.append(("mistral", "https://api.mistral.ai/v1/chat/completions", key, "mistral-small-latest"))
    key=os.getenv("OPENROUTER_API_KEY")
    model=os.getenv("OPENROUTER_FREE_MODEL", "openrouter/free")
    if key and (model=="openrouter/free" or model.endswith(":free")):
        rows.append(("openrouter", "https://openrouter.ai/api/v1/chat/completions", key, model))
    key=os.getenv("GEMINI_API_KEY")
    if key and os.getenv("GEMINI_FREE_TIER") == "1":
        rows.append(("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", key, os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite")))
    key=os.getenv("GROQ_API_KEY")
    if key:
        rows.append(("groq", "https://api.groq.com/openai/v1/chat/completions", key, os.getenv("GROQ_FALLBACK_MODEL", "openai/gpt-oss-120b")))
    return rows

def configured():
    return bool(local_model() or (os.getenv("MISTRAL_API_KEY") and os.getenv("MISTRAL_INCLUDED_API")=="1") or os.getenv("OPENROUTER_API_KEY") or (os.getenv("GEMINI_API_KEY") and os.getenv("GEMINI_FREE_TIER")=="1"))

def complete(prompt, timeout=8, response_key="clues"):
    end=time.monotonic()+max(0,timeout)
    for name,url,key,model in providers():
        remaining=end-time.monotonic()
        if remaining<0.3: break
        with _lock:
            if _until.get((name, model),0)>time.monotonic(): continue
        body={"model":model,"messages":[{"role":"system","content":"Return only valid JSON. Use only supplied evidence; never invent facts."},{"role":"user","content":prompt}],"temperature":0.2,"max_tokens":4096}
        body["response_format"]={"type":"json_object"}
        local_riddle = name == "ollama" and response_key == "clues"
        if local_riddle:
            keys = ["first", "second", "third"]
            body["max_tokens"] = 300
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "riddles", "schema": {
                    "type": "object", "properties": {k: {"type": "string"} for k in keys},
                    "required": keys, "additionalProperties": False
                }
            }}
        if name == "openrouter":
            body["reasoning"]={"effort":"none"}
            body["provider"]={"require_parameters":True}
        try:
            started = time.monotonic()
            req=Request(url,data=json.dumps(body).encode(),headers={"Authorization":"Bearer "+key,"Content-Type":"application/json","User-Agent":AGENT})
            with urlopen(req,timeout=remaining if name == "ollama" else min(15,remaining)) as response:
                raw=json.loads(response.read(1000000))
            choice=raw["choices"][0]
            message=choice["message"]
            if choice.get("finish_reason") == "length":
                raise ValueError("Provider exhausted output budget")
            content=message.get("content")
            if isinstance(content,list):
                content="".join(
                    item.get("text","")
                    for item in content
                    if isinstance(item,dict)
                    and isinstance(item.get("text"),str)
                )
            if not isinstance(content,str) or not content.strip():
                raise ValueError("Provider returned empty or unsupported content")
            content=content.strip()
            if content.startswith("``` "): content=content[4:]
            if content.startswith("```json"): content=content[7:]
            elif content.startswith("```"): content=content[3:]
            if content.endswith("```"): content=content[:-3]
            result=json.loads(content)
            if local_riddle:
                result = {"clues": [result[k] for k in keys]}
            if not isinstance(result,dict) or not isinstance(result.get(response_key),list) or not result[response_key]: raise ValueError("Invalid clue response")
            LOG.info("AI response: provider=%s model=%s input_chars=%d output_chars=%d seconds=%.2f",
                     name, raw.get("model", model), len(prompt), len(content), time.monotonic()-started)
            return result
        except Exception as exc:
            status=getattr(exc,"code",None)
            if status in (401,402,403,429):
                with _lock: _until[(name, model)]=time.monotonic()+60
            LOG.warning("AI unavailable: provider=%s model=%s reason=%s seconds=%.2f",
                        name, model, status or type(exc).__name__, time.monotonic()-started)
    return {}
