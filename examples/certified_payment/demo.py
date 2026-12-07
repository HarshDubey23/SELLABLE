"""One simulated certified payment. No real provider or credentials."""

import hashlib
import json
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

NOW = "2026-12-08T00:00:00Z"
EXPIRY = "2027-01-07T00:00:00Z"
POLICY = "policy-v1"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


CATALOG = {"merchant": "merchant-demo", "sku": "BOOK-1", "price_minor": 149900, "currency": "INR"}
ACTION = {"mission": "mission-001", "merchant": "merchant-demo", "sku": "BOOK-1", "quantity": 1,
          "amount_minor": 149900, "currency": "INR", "nonce": "checkout-001"}
MISSION = {"id": "mission-001", "user": "user-001", "budget_minor": 300000, "currency": "INR",
           "expires_at": EXPIRY}


def signed_mandate(user_key, action):
    body = {"mission": MISSION, "action": action, "catalog_hash": digest(CATALOG)}
    return {"body": body, "signature": user_key.sign(canonical(body)).hex()}


@dataclass
class Certifier:
    user_public_key: object
    signing_key: object
    reserved_minor: int = 0
    sequence: int = 0

    def __post_init__(self):
        self.used_nonces = set()
        self.audit_events = []

    def issue(self, action, mandate):
        body = mandate["body"]
        try:
            self.user_public_key.verify(bytes.fromhex(mandate["signature"]), canonical(body))
        except (InvalidSignature, ValueError) as exc:
            raise ValueError("invalid user signature") from exc
        if body != {"mission": MISSION, "action": action, "catalog_hash": digest(CATALOG)}:
            raise ValueError("mandate does not bind this action")
        if NOW >= MISSION["expires_at"]:
            raise ValueError("mandate expired")
        if action["mission"] != MISSION["id"] or action["currency"] != MISSION["currency"]:
            raise ValueError("mission mismatch")
        if (action["merchant"], action["sku"], action["quantity"], action["amount_minor"], action["currency"]) != (
                CATALOG["merchant"], CATALOG["sku"], 1, CATALOG["price_minor"], CATALOG["currency"]):
            raise ValueError("catalog or price mismatch")
        if action["nonce"] in self.used_nonces:
            raise ValueError("nonce already used")
        if self.reserved_minor + action["amount_minor"] > MISSION["budget_minor"]:
            raise ValueError("mission budget exceeded")
        self.used_nonces.add(action["nonce"])
        self.reserved_minor += action["amount_minor"]
        self.sequence += 1
        statement = {"action": action, "mandate_hash": digest(body), "catalog_hash": digest(CATALOG),
                     "policy": POLICY, "sequence": self.sequence, "reserved_minor": self.reserved_minor}
        cert = {"statement": statement, "signature": self.signing_key.sign(canonical(statement)).hex()}
        self.audit_events.append({"nonce": action["nonce"], "action_hash": digest(action), "certificate_hash": digest(cert)})
        return cert


class MockProvider:
    def __init__(self):
        self.orders = {}

    def pay(self, action):
        nonce = action["nonce"]
        if nonce not in self.orders:
            self.orders[nonce] = {"nonce": nonce, "action_hash": digest(action), "amount_minor": action["amount_minor"]}
        return self.orders[nonce]


def gateway_pay(action, cert, certifier_public_key, provider):
    statement = cert["statement"]
    try:
        certifier_public_key.verify(bytes.fromhex(cert["signature"]), canonical(statement))
    except (InvalidSignature, ValueError) as exc:
        raise ValueError("invalid certificate") from exc
    if statement["action"] != action or statement["policy"] != POLICY:
        raise ValueError("certificate does not authorize this action")
    return provider.pay(action)


def reconcile(provider, audit_events):
    certified = {(e["nonce"], e["action_hash"]) for e in audit_events}
    return [order for order in provider.orders.values()
            if (order["nonce"], order["action_hash"]) not in certified]


def run():
    user_key, cert_key = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    certifier = Certifier(user_key.public_key(), cert_key)
    provider = MockProvider()
    mandate = signed_mandate(user_key, ACTION)
    cert = certifier.issue(ACTION, mandate)
    order = gateway_pay(ACTION, cert, cert_key.public_key(), provider)
    results = {"valid_order": order, "reserved_minor": certifier.reserved_minor}
    for name, action, approval in [
        ("replay", ACTION, mandate),
        ("changed_amount", {**ACTION, "amount_minor": 199900}, mandate),
    ]:
        try:
            certifier.issue(action, approval)
            results[name] = "unexpected acceptance"
        except ValueError as exc:
            results[name] = str(exc)
    provider.pay({**ACTION, "nonce": "checkout-bypass"})  # compromised executor's direct call
    results["uncertified_orders"] = reconcile(provider, certifier.audit_events)
    print(json.dumps(results, indent=2, sort_keys=True))
    return results


if __name__ == "__main__":
    run()
