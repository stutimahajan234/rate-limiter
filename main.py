from fastapi import FastAPI, HTTPException, Header
from token_bucket import TokenBucket

app = FastAPI()
buckets = {} # maps api_key -> TokenBucket instance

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
        return {"message": "Request successful", "tokens_remaining": round(bucket.tokens, 2)}
    else:
        raise HTTPException(status_code=429, detail="Rate limit exceeded")
    

