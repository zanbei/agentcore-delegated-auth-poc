"""P2 per user: alice and bob each call every tool through the background gateway (user absent).
With attach_policy.py in ENFORCE: both may list their incidents, only alice may call listChanges,
only bob may call listAssets, nobody may approve.
Usage: python3 p2_per_user.py [--grant]   (--grant runs the consent flow first, needed once per user)
"""
import json
import sys
import rt

CALLS = ["itsm___listMyIncidents", "itsm___listChanges", "itsm___listAssets", "itsm___approveIncident"]
for name in ("alice", "bob"):
    uid = rt.user_id_of(name)
    if "--grant" in sys.argv:
        _, st = rt.grant_via_runtime(name)
        print(f"grant {name}:", st)
    r = rt.invoke({"mode": "gateway", "calls": CALLS, "arguments": {"itsm___approveIncident": {"id": "INC0001"}}}, uid)
    if "calls" not in r:
        print(name, r)
        continue
    print(f"{name} vault token claims:", r.get("token_claims"))
    print(f"{name} tools/list:", r.get("tools_list"))
    for c in r["calls"]:
        print(f"{name} call:", json.dumps(c)[:400])
