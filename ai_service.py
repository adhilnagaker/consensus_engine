import logging
import json
import ast
import httpx
import asyncio
from config import OPENROUTER_API_KEY
from models import MODELS, SYSTEM_PROMPTS

logger = logging.getLogger(__name__)

import re

async def query_model(client, model_role, model_id, prompt):
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {"Authorization": f"Bearer {OPENROUTER_API_KEY.strip()}", "Content-Type": "application/json", "HTTP-Referer": "https://render.com", "X-Title": "CasperSMC_Bot"}
    payload = {"model": model_id, "messages": [{"role": "system", "content": SYSTEM_PROMPTS[model_role]}, {"role": "user", "content": prompt}], "temperature": 0.2}
    try:
        response = await client.post(url, headers=headers, json=payload, timeout=120.0)
        if response.status_code != 200: return {"vote": "ABSTAIN", "reason": f"API Error {response.status_code}"}
        res = response.json()
        if 'choices' not in res: return {"vote": "ABSTAIN", "reason": "No Data"}
        content = res['choices'][0]['message']['content']
        
        # Robust JSON Extraction
        match = re.search(r"\{.*\}", content, re.DOTALL)
        if match:
             clean = match.group(0)
             try: return json.loads(clean)
             except: return ast.literal_eval(clean)
        return {"vote": "ABSTAIN", "reason": "Parse Fail"}
    except Exception as e: return {"vote": "ABSTAIN", "reason": f"Fail: {str(e)}"}

async def run_consensus(ctx):
    prompt = f"Ticker: {ctx['ticker']}, Action: {ctx['action']}, Price: {ctx['price']}\nORB Range: {ctx['orb_low']}-{ctx['orb_high']}\nFVG: {ctx['fvg']}\nData:\n{ctx['candles_str']}"
    async with httpx.AsyncClient() as client:
        tasks = [query_model(client, k, v, prompt) for k, v in MODELS.items()]
        results = await asyncio.gather(*tasks)
    votes = {k: v for k, v in zip(MODELS.keys(), results)}
    score = sum(50 if v.get("vote")=="YES" else 0 for k,v in votes.items() if k=="logic")
    score += sum(25 if v.get("vote")=="YES" else 0 for k,v in votes.items() if k!="logic")
    if votes["logic"].get("vote") == "NO" and int(votes["logic"].get("confidence", 0) or 0) > 80: score = 0
    return score, votes