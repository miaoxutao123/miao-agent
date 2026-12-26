"""Serial per-case inference limits. The real service still owns test and edit permissions."""
from miao.quality import meter
from miao.store import Conflict


class Budget:
    def __init__(self, *, max_calls, max_tokens):
        self.max_calls = max_calls
        self.max_tokens = max_tokens
        self.calls = self.tokens = 0
        self.blocked = None
        self.refused_reservation = None

    def attach(self, gateway):
        """Use the last tokenizer result for the exact request about to enter the gateway."""
        measure, generate = gateway.measure, gateway.generate
        estimates = {}

        async def count(request, *args, **kwargs):
            result = await measure(request, *args, **kwargs)
            if result.get("count_method") == "strata":
                estimates[request] = result["input_tokens"] + result["max_output_tokens"]
            return result

        async def dispatch(request, *args, **kwargs):
            reservation = estimates.pop(request, None)
            if self.blocked:
                raise Conflict(self.blocked)
            if self.calls >= self.max_calls:
                self.blocked = "call_budget"
            elif self.max_tokens is not None:
                if reservation is None:
                    self.blocked = "unmetered"
                elif self.tokens + reservation > self.max_tokens:
                    self.refused_reservation = reservation
                    self.blocked = "token_budget"
            if self.blocked:
                raise Conflict(self.blocked)
            self.calls += 1
            # After dispatch a timeout can still consume tokens. Only a receipt clears the hold.
            if self.max_tokens is not None:
                self.blocked = "unmetered"
            message, model, usage = await generate(request, *args, **kwargs)
            actual = meter([{"usage": usage}])["total_tokens"]
            if actual is not None:
                self.tokens += actual
                self.blocked = None
            return message, model, usage

        gateway.measure = count
        gateway.generate = dispatch
