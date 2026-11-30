"""P2b: the unattended `use` mode goes through the background gateway, not straight to the downstream.

Checks:
  1. Grant alice through the runtime (connect -> browser consent -> complete).
  2. `use` as alice: the Vault token is issued for scope itsm-bg, its audience is the exchange client only
     (no itsm-api), so the downstream would reject it. The runtime sends it to the gateway, which exchanges it.
     Expect status ok and a downstream caller of alice with azp=agent-bg-ex (the exchange client).
  3. The downstream's JWT authorizer requires audience itsm-api, printed for comparison.
No token is printed; only claims.
Usage: python3 p2_use_via_gateway.py [--skip-grant]
"""
import json
import sys

import lib
import rt

b = lib.b
alice = rt.user_id_of("alice")

if "--skip-grant" not in sys.argv:
    _, st = rt.grant_via_runtime("alice")
    print("grant alice:", st)

r = rt.invoke({"mode": "use"}, alice)
claims = r.get("token_claims") or {}
aud = claims.get("aud")
aud_list = aud if isinstance(aud, list) else [aud]
print("status:", r.get("status"), "| gateway_status:", r.get("gateway_status"), "| error:", r.get("error"))
print("vault token claims:", json.dumps(claims))
print("vault token audience contains itsm-api:", "itsm-api" in aud_list)
print("downstream saw:", json.dumps(r.get("downstream_saw")), "| incidents:", r.get("incidents"))

api, _ = b.aws(["apigatewayv2", "get-apis", "--query", "Items[?Name=='obo-test-v1-itsm-api'].ApiId | [0]"])
if api:
    auths, _ = b.aws(["apigatewayv2", "get-authorizers", "--api-id", api, "--query", "Items[].JwtConfiguration"])
    print("downstream JWT authorizer:", json.dumps(auths))
