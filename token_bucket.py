import time

class TokenBucket:
    def __init__(self, capacity, refill_rate):
        """
        capacity: max tokens the bucket can hold
        refill_rate: tokens added per second
        """
        self.capacity = capacity
        self.refill_rate = refill_rate
        self.tokens = capacity  # start full
        self.last_refill_time = time.time()

    def _refill(self):
        now = time.time()
        elapsed = now - self.last_refill_time
        tokens_to_add = elapsed * self.refill_rate
        self.tokens = min(self.capacity, self.tokens + tokens_to_add)
        self.last_refill_time = now

    def allow_request(self):
        self._refill()
        if self.tokens>=1:
            self.tokens -= 1
            return True
        else:
            return False
        
if __name__ == "__main__":
    bucket = TokenBucket(capacity=5, refill_rate=1)  # 5 max tokens, refills 1/sec

    for i in range(7):
        result = bucket.allow_request()
        print(f"Request {i+1}: {'Allowed' if result else 'Rejected'} (tokens left: {bucket.tokens:.2f})")
    