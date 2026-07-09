# Rate Limiter / API Gateway Simulator

A FastAPI service that protects an endpoint using a **token bucket rate
limiter**, with per-API-key configurable limits and built-in request
analytics. Deployed live on Render.

**Live demo:** https://rate-limiter-hsd7.onrender.com/docs

## What this project does

1. **Token bucket rate limiting** — each API key gets its own "bucket" of
   tokens. Every request costs 1 token, and tokens refill steadily over
   time. This allows short bursts of traffic while still enforcing an
   average rate limit, which is smarter than a simple fixed request counter.
2. **Per-API-key tiers** — different API keys can have different limits
   (e.g. a "premium" key gets a bigger bucket and faster refill than a
   "free" key), configured through a simple lookup table.
3. **Request logging / analytics** — every request (allowed or rejected)
   is logged with a timestamp, so you can see usage patterns and how often
   each key is hitting its limit.
4. **Status endpoint** — lets you check how many tokens a key has left
   without making an actual request against it (so checking status doesn't
   cost you anything).

## Why token bucket, and why it matters

A lot of naive rate limiters just count requests in a fixed time window
(e.g. "max 5 requests per minute") and reset the counter every minute. This
has a flaw: someone could send 5 requests in the last second of one window
and 5 more in the first second of the next, giving them 10 requests in
2 seconds even though the limit was "5 per minute."

The token bucket algorithm avoids this by refilling gradually and
continuously rather than resetting all at once, so it enforces a
smoother, more accurate average rate. This is the same approach used by
real-world systems (AWS API Gateway, Stripe's API, etc.).

## Project structure

```
rate_limiter/
├── token_bucket.py   # Core token bucket algorithm (standalone, testable)
├── main.py           # FastAPI app: routes, per-key config, logging
├── requirements.txt  # Python dependencies
└── README.md
```

## API Endpoints

| Endpoint | Method | Description |
|---|---|---|
| `/protected` | GET | Protected endpoint; requires `x-api-key` header. Returns `200` if allowed, `429` if rate-limited. |
| `/status/{api_key}` | GET | Check remaining tokens for a key without consuming one. |
| `/logs` | GET | View all logged requests (timestamp, api_key, allowed/rejected). |

## How to run it locally

1. Clone this repo and move into the folder:
   ```bash
   git clone https://github.com/stutimahajan234/rate-limiter.git
   cd rate-limiter
   ```

2. Set up a virtual environment and install dependencies:
   ```bash
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   ```

3. Run the server:
   ```bash
   uvicorn main:app --reload
   ```

4. Open the interactive docs at `http://127.0.0.1:8000/docs` and try the
   endpoints directly, or use `curl`:
   ```bash
   curl -H "x-api-key: free_user" http://127.0.0.1:8000/protected
   ```

## Testing the rate limit

Fire several requests quickly with the same API key to see the limiter
kick in:
```bash
for i in {1..10}; do curl -s -H "x-api-key: free_user" http://127.0.0.1:8000/protected; echo; done
```

The first few should succeed; once tokens run out, you'll start getting
`{"detail":"Rate limit exceeded"}`.

## Concepts used

- Token bucket algorithm for rate limiting
- FastAPI routing, headers, and path parameters
- In-memory state management (per-key buckets, request logs)
- HTTP status codes (200, 429) used correctly per REST conventions
- Deployment of a Python web service (Render, Uvicorn, environment ports)

## Possible extensions

- Move bucket/log storage from in-memory to Redis, so state survives
  server restarts and can be shared across multiple server instances.
- Add authentication so API keys must be registered/validated, rather
  than accepted as any arbitrary string.
- Add a simple dashboard (chart of requests over time) built on top of
  the `/logs` data.