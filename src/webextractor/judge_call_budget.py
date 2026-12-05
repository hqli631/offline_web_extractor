"""Offline accounting for an explicitly approved, sequential Judge pilot.

No provider/key access. Decimal arithmetic uses the approved tariff, not an
invoice. Missing usage is unknown spend, never a free or successful call.
"""
from decimal import Decimal


class JudgeCallBudget:
    def __init__(self, model):
        if not isinstance(model, str) or not model.strip():
            raise ValueError("Confirmed model required")
        self.model = model
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost = Decimal("0")
        self.pending = False
        self.halted = False
        self.reason = None
        self.unknown_spend = False
        self.reserved_input = None

    @staticmethod
    def price(input_tokens, output_tokens):
        return (Decimal(input_tokens) * 3 + Decimal(output_tokens) * 12) / 1000000

    def begin(self, *, input_upper_bound):
        """Reserve a verified upper bound before dispatch; never estimate it here.

        The caller must justify the bound using a deployment tokenizer or a
        documented provider pre-count mechanism. An API usage receipt cannot
        retroactively enforce a request's input cap.
        """
        if self.halted or self.pending:
            raise ValueError("Budget halted or request already pending")
        if type(input_upper_bound) is not int or not 0 < input_upper_bound <= 100000:
            raise ValueError("Verified input upper bound must be within 100000")
        if (self.calls >= 4 or self.input_tokens + input_upper_bound > 400000
                or self.output_tokens + 2200 > 8800
                or self.cost + self.price(input_upper_bound, 2200) > Decimal("1.31")):
            self.halted = True
            self.reason = "reservation_exceeds_budget"
            raise ValueError(self.reason)
        self.calls += 1
        self.pending = True
        self.reserved_input = input_upper_bound

    def _halt(self, reason, unknown=False):
        self.halted = True
        self.reason = reason
        self.unknown_spend = self.unknown_spend or unknown
        self.pending = False
        return False

    def finish(self, response):
        """Consume normalized provider usage, even for an invalid model reply."""
        if not self.pending:
            raise ValueError("No pending request")
        if not isinstance(response, dict):
            return self._halt("provider_error", unknown=True)
        usage = response.get("usage")
        keys = ("input_tokens", "output_tokens", "total_tokens")
        if (not isinstance(usage, dict)
                or any(type(usage.get(k)) is not int or usage[k] < 0 for k in keys)
                or usage["total_tokens"] != usage["input_tokens"] + usage["output_tokens"]):
            return self._halt("missing_or_invalid_usage", unknown=True)
        inp, out = usage["input_tokens"], usage["output_tokens"]
        self.input_tokens += inp
        self.output_tokens += out
        self.cost += self.price(inp, out)
        self.pending = False
        if (inp > self.reserved_input or inp > 100000 or out > 2200
                or self.input_tokens > 400000 or self.output_tokens > 8800
                or self.cost > Decimal("1.31")):
            return self._halt("reported_usage_exceeds_limit")
        if response.get("model") != self.model:
            return self._halt("returned_model_mismatch")
        if response.get("finish_reason") != "stop":
            return self._halt("incomplete_model_response")
        # The last permitted response is countable, then all dispatch stops.
        if (inp >= 100000 or out >= 2200 or self.calls >= 4 or self.input_tokens >= 400000
                or self.output_tokens >= 8800 or self.cost >= Decimal("1.31")):
            self.halted = True
            self.reason = "budget_limit_reached"
        return True

    def abort(self):
        if not self.pending:
            raise ValueError("No pending request")
        return self._halt("request_error_unknown_spend", unknown=True)

    def snapshot(self):
        return {"requested_model": self.model, "attempted_calls": self.calls,
                "reported_input_tokens": self.input_tokens,
                "reported_output_tokens": self.output_tokens,
                "estimated_cost_cny_from_reported_usage": None if self.unknown_spend else str(self.cost),
                "known_cost_cny_from_reported_usage": str(self.cost),
                "unknown_spend": self.unknown_spend, "pending": self.pending,
                "halted": self.halted, "stop_reason": self.reason,
                "tariff_source": "user_confirmed_2026-11-24",
                "invoice_verified": False}

