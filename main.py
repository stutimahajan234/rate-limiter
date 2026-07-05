from fastapi import FastAPI, HTTPException, Header
from token_bucket import TokenBucket
from datetime import datetime

app = FastAPI()
buckets = {} # maps api_key -> TokenBucket instance
request_log = []

API_KEY_LIMITS = {
    "premium_user": {"capacity": 20, "refill_rate": 5},
    "free_user": {"capacity": 5, "refill_rate": 1},
}

DEFAULT_LIMITS = {"capacity": 5, "refill_rate": 1}

def get_bucket(api_key: str) -> TokenBucket:
    if api_key not in buckets:
        limits = API_KEY_LIMITS.get(api_key, DEFAULT_LIMITS)
        buckets[api_key] = TokenBucket(capacity=limits["capacity"], refill_rate=limits["refill_rate"])
    return buckets[api_key]

@app.get("/protected")
def protected_endpoint(x_api_key: str = Header(...)):
    bucket = get_bucket(x_api_key)
    if bucket.allow_request():
        request_log.append({
            "timestamp": datetime.now().isoformat(),
            "api_key": x_api_key,
            "status": "allowed"
        })
        return {"message": "Request successful", "tokens_remaining": round(bucket.tokens, 2)}
    else:
        request_log.append({
            "timestamp": datetime.now().isoformat(),
            "api_key": x_api_key,
            "status": "rejected"
        })
        raise HTTPException(status_code=429, detail="Rate limit exceeded")
    
@app.get("/logs")
def get_logs():
    return {"total_requests": len(request_log), "logs": request_log}

@app.get("/status/{api_key}")
def get_status(api_key: str):
    bucket = get_bucket(api_key)
    bucket._refill()
    return {
        "api_key" : api_key,
        "tokens_remaining" : round(bucket.tokens, 2),
        "capacity" : bucket.capacity,
        "refill_rate" : bucket.refill_rate

    }

