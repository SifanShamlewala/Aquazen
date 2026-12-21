"""MockGateway - SIMULATION ONLY. Never contacts any network, never receives card details (PDF §18.2)."""
import uuid

SCENARIOS = (("success", "Successful payment"), ("failed", "Failed payment"), ("pending", "Pending payment (needs verification)"))
_RESPONSES = {
    "success": {"code": "00", "message": "Simulated payment approved"},
    "failed": {"code": "51", "message": "Simulated payment declined (insufficient funds)"},
    "pending": {"code": "09", "message": "Simulated payment awaiting bank confirmation"},
}


def process(amount, scenario):
    if scenario not in _RESPONSES:
        raise ValueError("Unknown MockGateway scenario")
    ref = "MG-" + uuid.uuid4().hex[:14].upper()
    return {"status": scenario, "reference": ref, "response": {"gateway": "MockGateway", "simulation": True, "amount": str(amount), **_RESPONSES[scenario]}}
