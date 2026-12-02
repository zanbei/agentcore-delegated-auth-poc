# AgentCore delegated-auth PoC

English | [简体中文](README.zh-CN.md)

Proofs of concept for letting an agent act for a user on Amazon Bedrock AgentCore. The downstream needs to know different things depending on who acts and whether the user is present:

| Case | User present | The downstream needs to know | Covered by |
|---|---|---|---|
| The user acts | yes | who the user is | reference; no PoC needed |
| An agent acts for the user | yes | who the user is, and that an agent is acting | **PoC 1**: OBO token exchange through AgentCore Gateway |
| An agent runs a background task | no | whom the task is for, and that it is a background task | **v1**: Scheduler, launcher, AgentCore Runtime, Token Vault, background gateway |

The **baseline** for v1 (called PoC 2 in earlier versions of this repo) is the first, naive unattended setup: a scheduler role fetches the user's token from the Token Vault itself and calls the downstream directly. It proved that the Vault can "consent once, run later" under a hard expiry the identity provider controls, and it measured what is wrong with letting a caller fetch tokens. v1 fixes those points. Its code and resources are still used by v1.

In all three cases the downstream tells them apart by the token's `sub` and `azp` only: Keycloak's standard token exchange writes no `act` claim.

The user-absent path simulates a pattern from workspace platforms: a per-user authentication anchor, session forwarding to workspaces, and a server-held refresh credential that lets unattended automations run until a hard expiry. This repo maps that pattern onto AgentCore and measures where it holds and where it leaks.

Status: experimental. Not production code. License: MIT-0 (see `LICENSE`). Everything was run in one account and one region (us-west-2) with Keycloak as the identity provider, and most checks were run once: read the numbers as measurements, not benchmarks. The v1 design and results are written in Chinese: `docs/design.zh-CN.md` and `docs/results-v1.md`. The design contains items that were not built; the results file says what was tested.

## User present: PoC 1

Orange = an AgentCore feature; the thick orange path is OBO (the groups are the AgentCore services). Blue = external identity provider. Green = downstream. ◆ = an AgentCore API call.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 18, "rankSpacing": 28, "padding": 8}, "themeVariables": {"fontSize": "13px"}}}%%
flowchart LR
    U["User"] -->|"login, aud=agent-app"| C["Agent client<br/>(forwards the user token only)"]
    C -->|"tools/call + user token<br/>aud=agent-app"| G
    subgraph AC["Amazon Bedrock AgentCore"]
        G["Gateway<br/>• inbound CUSTOM_JWT check<br/>• OpenAPI target, outbound OAuth"]
        O["🔑 OBO token exchange (AgentCore Identity)<br/>credential provider: grantType TOKEN_EXCHANGE<br/>user token in → downstream token out<br/>◆ GetResourceOauth2Token"]
        G ==>|"① request outbound token"| O
    end
    O <==>|"② RFC 8693<br/>subject_token = user token"| K[("Keycloak<br/>issues the new token<br/>external IdP, not AgentCore")]
    G ==>|"③ Bearer, aud=itsm-api"| D["Mock ITSM API<br/>(Lambda)<br/>same sub: sees the real user<br/>returns only that user's data"]
    linkStyle 2,3,4 stroke:#e65100,stroke-width:4px
    classDef agentcore fill:#fff7eb,stroke:#ff9900,stroke-width:2px,color:#0f1b2d
    classDef obo fill:#ffe0b2,stroke:#e65100,stroke-width:4px,color:#0f1b2d
    classDef idp fill:#eef4ff,stroke:#2563eb,color:#0f1b2d
    classDef app fill:#ffffff,stroke:#94a3b8,color:#0f1b2d
    classDef down fill:#ecfdf3,stroke:#15803d,color:#0f1b2d
    classDef risk fill:#fff1f0,stroke:#b42318,stroke-dasharray:5 4,color:#0f1b2d
    style AC fill:#fff3e0,stroke:#ff9900,stroke-width:2px,color:#7a4a00
    class G agentcore
    class O obo
    class K idp
    class U,C app
    class D down
```

**Where OBO is.** The gateway's outbound OAuth asks AgentCore Identity for a token (①), Identity exchanges the user's token at the IdP (RFC 8693, ②), and the downstream receives a token for itself that still carries the user's `sub` (③). The downstream sees `azp=agent-app`, which tells it an agent is acting. OBO needs a live user token as `subject_token`, so on its own it cannot serve a user who is absent.

## User absent: v1

[![v1 architecture](docs/v1-architecture.en.png)](docs/v1-architecture.en.svg)

Blue dashed ①–④ = grant, user present once. Yellow solid A–G = unattended run. Red = AgentCore features. Source: `docs/v1-architecture.en.drawio` (open in draw.io).

- **Grant (user present, once, ①–④).** The consent entry invokes the Runtime with `runtimeUserId` (① connect, ④ complete; ② and ③ are the login and consent in between). The Runtime calls Identity, because a caller cannot ask for a workload token for a Runtime's managed workload identity, and Vault entries are per workload identity.
- **Use (user absent, A–G).** Scheduler, launcher (checks the registry), Runtime (reads the Vault), background gateway (`azp` rule, OBO exchange with its own client, Cedar default deny), downstream. The Vault token's audience is the exchange client only, so the downstream does not accept it and the Runtime has no permission on the downstream: every call goes through the gateway. No principal holds `GetWorkloadAccessTokenForUserId`.
- **Why some code is self-built.** Only the launcher and a small fixed agent inside the Runtime. By the documentation, Harness and the Gateway 3LO targets and consent portal need a JWT at inbound, so no managed component fetches a user's token while the user is absent.

### Baseline: the scheduler fetches the token itself

Red dashed = the trust-critical caller and the audit gap.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 18, "rankSpacing": 28, "padding": 8}, "themeVariables": {"fontSize": "13px"}}}%%
flowchart LR
    APP["App (user present, once)<br/>task → user sub"] -->|"◆ ForUserId · ◆ GetResourceOauth2Token<br/>◆ CompleteResourceTokenAuth"| ID
    subgraph AC["Amazon Bedrock AgentCore"]
        ID["Identity<br/>• 3LO credential provider (USER_FEDERATION)<br/>• Workload identity<br/>• Token Vault (user × agent)<br/><b>3LO here, no OBO: no exchange, no user token needed later</b>"]
    end
    B["User browser<br/>login + consent"] -->|"consent"| K[("Keycloak agent-bg<br/>external IdP, not AgentCore")]
    K -->|"auth code"| ID
    ID -.->|"refresh, until the session cap"| K
    S["Scheduler (IAM role)<br/>only holder of ForUserId<br/>CloudTrail: no user id"] -->|"◆ ForUserId(sub from task)<br/>◆ GetResourceOauth2Token"| ID
    ID -->|"access token"| S
    S -->|"lambda:Invoke + Bearer"| D["Mock ITSM API<br/>IAM-only"]
    classDef agentcore fill:#fff7eb,stroke:#ff9900,stroke-width:2px,color:#0f1b2d
    classDef obo fill:#ffe0b2,stroke:#e65100,stroke-width:4px,color:#0f1b2d
    classDef idp fill:#eef4ff,stroke:#2563eb,color:#0f1b2d
    classDef app fill:#ffffff,stroke:#94a3b8,color:#0f1b2d
    classDef down fill:#ecfdf3,stroke:#15803d,color:#0f1b2d
    classDef risk fill:#fff1f0,stroke:#b42318,stroke-dasharray:5 4,color:#0f1b2d
    style AC fill:#fff3e0,stroke:#ff9900,stroke-width:2px,color:#7a4a00
    class ID agentcore
    class K idp
    class APP,B app
    class D down
    class S risk
```

What the baseline measured (`docs/results.md`, section "PoC 2"), and what v1 changed:

| | Baseline | v1 |
|---|---|---|
| Consent once, run later | yes: silent refresh inside the IdP session cap, a new authorization URL after it | same mechanism |
| Who can fetch a user's token | the scheduler role holds `GetWorkloadAccessTokenForUserId`, which takes an unverified user id: it can fetch any consented user's token | no principal holds it; the launcher can only invoke one Runtime as a user, and the Runtime reads the Vault inside |
| Audit | CloudTrail records the call, not the user id | the user's hash in `runtimeSessionId` plus a run record in the registry |
| Path to the downstream | `lambda:Invoke` with the Vault token, no gateway | always through the background gateway: `azp` rule, Cedar policy, OBO exchange |
| `azp` the downstream sees | `agent-bg` | `agent-bg-ex` (its own exchange client) |

## Comparison and AgentCore features

| | PoC 1 (agent acts, user present) | v1 (background task, user absent) |
|---|---|---|
| Flow | OBO token exchange per call | 3LO consent once, Token Vault, then OBO at the background gateway per call |
| Credential providers | `obo-test-keycloak` (OBO) | `obo-test-bg-3lo` (3LO), `obo-test-v1-bg-ex` (OBO) |
| User token at call time | the user's live token, on every call | the user token held by the Vault (from the one-time consent) |
| How the user is identified | the user's JWT, verified at the gateway | `runtimeUserId`, from a registry record written while the user was present |
| `azp` the downstream sees | `agent-app` | `agent-bg-ex` |

AgentCore features used:

| Feature | Service | Used in |
|---|---|---|
| MCP gateway, inbound `CUSTOM_JWT` authorizer | Gateway | PoC 1, v1 |
| OpenAPI target with outbound OAuth `TOKEN_EXCHANGE` | Gateway | PoC 1, v1 |
| OAuth2 credential provider with OBO config (RFC 8693, `actorTokenContent=NONE`) | Identity | PoC 1, v1 |
| Inbound custom-claim rule on `azp` | Gateway | v1 |
| OAuth2 credential provider, 3LO (`USER_FEDERATION`) | Identity | baseline, v1 |
| Workload identity with allowed return URLs | Identity | baseline, v1 |
| Token Vault: tokens per user x agent, silent refresh | Identity | baseline, v1 |
| `GetWorkloadAccessTokenForUserId` | Identity | baseline only |
| `GetResourceOauth2Token` | Identity | PoC 1 (gateway service role), baseline, v1 (inside the Runtime, and the gateway role) |
| `CompleteResourceTokenAuth` | Identity | baseline, v1 (inside the Runtime) |
| Runtime from a code zip, IAM inbound; `runtimeUserId` with `InvokeAgentRuntimeForUser`; the workload token arrives in the `WorkloadAccessToken` header | Runtime | v1 |
| Policy engine with a Cedar policy (LOG_ONLY, then ENFORCE) | Policy | v1 |

Not AgentCore: Keycloak (issues the tokens, decides consent and the session cap), the IAM roles, the launcher, the registry, the downstream API, CloudTrail. PoC 1 and the baseline use no Runtime or Policy. Nothing here uses Memory, Runtime Instances, the consent portal or Harness.

**AWS deployment view (us-west-2)**

[![AWS deployment architecture](docs/architecture-aws.png)](docs/architecture-aws.svg)

Everything runs in one account and one region. Keycloak stands in for the enterprise IdP on a single EC2 instance behind CloudFront (its security group admits only CloudFront origin traffic; there is no SSH and administration goes through Systems Manager). The mock downstream is a Lambda with no public endpoint. The gateway target of PoC 1 currently points at an endpoint that was removed, so PoC 1 does not run end to end in this deployment; the picture marks that. Click the image for the vector version. The picture shows PoC 1 and the baseline. v1 adds, in the same account and region: an automation Runtime, a launcher Lambda with its EventBridge Scheduler role, a DynamoDB registry, a background gateway with a policy engine, a token-gated HTTP API in front of the same Lambda, and a CloudTrail trail for Runtime data events.

**Pattern → AgentCore mapping**

| Pattern component | AgentCore mapping | Built here |
|---|---|---|
| Per-user auth anchor | IdP session + AgentCore workload identity | partly: no long-running per-user broker |
| Session forwarding to workspaces (user present) | Gateway OBO exchange per request | yes (PoC 1) |
| Server-held refresh credential | Token Vault, 3LO authorization-code flow | yes (v1; first measured in the baseline) |
| Hard expiry, re-consent by the user | IdP refresh-token / session lifetime | yes (v1; first measured in the baseline) |
| Restrict who can use the credential | Baseline: `ForUserId` on the scheduler role. v1: no principal holds `ForUserId`; callers need `InvokeAgentRuntime` and `InvokeAgentRuntimeForUser` on one Runtime | yes |
| Unattended automations | EventBridge Scheduler, launcher, automation Runtime | yes (v1) |
| Workspaces (per-user compute) | AgentCore Runtime sessions or Runtime Instances | **no** |
| Consent UI and grant list | a console in front of the registry | **no** (a script stands in) |

## Layout

```
poc/          kc_check.py   manual Keycloak token exchange and direct downstream checks
              e2e.py        PoC 1: MCP calls through the gateway as alice and bob
              bg3lo.py      baseline for v1: setup / run / later (3LO consent, scheduler fetch, expiry);
                            v1/lib.py imports its helpers
              bg_test.py    "no user token" scenarios against the OBO gateway (E1-E4)
              cdp_login.mjs drives a Chrome (CDP) through login + consent
downstream/   index.mjs     mock ITSM API (Lambda): verifies JWT iss/exp/aud/signature, returns the caller's data;
                            GET /incidents, GET /changes, GET /assets, POST /incidents/{id}/approve
scripts/      keycloak-setup.sh, cleanup.sh   (PoC 1 and the baseline; v1 builds on the same realm)
v1/           auto_agent/main.py   agent code inside the automation Runtime (connect, complete, use, gateway, probe)
              launcher/handler.py  launcher Lambda: checks the registry, invokes the Runtime with runtimeUserId
              deploy_*.sh          automation Runtime, launcher + registry, background gateway, downstream HTTP API
              setup_roles.sh, setup_trail.sh, keycloak-v1.sh, attach_policy.py
              p0_*.py p1_*.py p2_*.py p3_*.py   the checks behind docs/results-v1.md
              lib.py rt.py gw_authorizer.py gw_direct.py   helpers
docs/         setup.md, results.md (PoC 1 and the baseline, English), design.zh-CN.md and results-v1.md (v1, Chinese),
              architecture-aws.svg / .png (deployment of PoC 1 and the baseline),
              v1-architecture.en / .zh-CN (.drawio source, .svg, .png)
LICENSE       MIT-0
```

## Run

Prerequisites: an AWS account with AgentCore enabled, AWS CLI v2, Python 3, Node 22+, `uv` and `zip` (v1 bundles boto3 into the Runtime and Lambda packages), a Keycloak 26.2+ reachable over HTTPS (not `localhost`; AgentCore must reach the discovery URL), and Chrome started with `--remote-debugging-port=9222` for the consent step.

**PoC 1, and the setup v1 builds on**

```bash
cp .env.example .env && $EDITOR .env && set -a && . ./.env && set +a
# follow docs/setup.md to create Keycloak clients, the OAuth2 credential providers,
# the gateway and target, the workload identity, and the IAM roles
python3 poc/e2e.py                 # PoC 1
# baseline (optional; reproduces docs/results.md "PoC 2"). Run it before v1/keycloak-v1.sh:
# that step moves agent-bg from scope itsm to itsm-bg, after which the baseline's direct call is rejected.
python3 poc/bg3lo.py setup         # alice consents in the browser
python3 poc/bg3lo.py run           # scheduler fetches her token; negative tests
python3 poc/bg3lo.py later         # after the token lifespan, then after the session cap
```

**v1** needs the realm, the Keycloak client `agent-bg`, the 3LO credential provider `obo-test-bg-3lo` and the Lambda `obo-test-itsm` from `docs/setup.md` (sections 1, 2 and 4). Running the baseline is not required. Each script starts with a comment that lists what it needs; read it first.

```bash
# on the Keycloak host: exchange client, audience mapper, 120 s access token, scope itsm-bg for agent-bg
BGEX_SECRET=... bash v1/keycloak-v1.sh
bash v1/deploy_downstream_api.sh        # prints the API URL: export DOWNSTREAM_URL
export BGEX_SECRET=... && bash v1/deploy_bg_gateway.sh    # prints the gateway id and URL: export BG_GATEWAY_ID, GATEWAY_URL
python3 v1/attach_policy.py LOG_ONLY    # later: ENFORCE
bash v1/deploy_auto_runtime.sh          # needs GATEWAY_URL; prints agentRuntimeId: export AUTO_RUNTIME_ID
aws bedrock-agentcore-control update-workload-identity --name "$AUTO_RUNTIME_ID" \
  --allowed-resource-oauth2-return-urls "$KC_ISSUER/.well-known/openid-configuration"
bash v1/deploy_launcher.sh
python3 v1/p0_v2_runtime_grant.py       # grant through the Runtime (browser step), then use
python3 v1/p2_use_via_gateway.py        # use: Vault token -> background gateway (OBO) -> downstream
python3 v1/p1_launcher.py               # Scheduler -> launcher -> Runtime -> Vault -> gateway -> downstream
python3 v1/p2_gateway.py                # gateway mode: read allowed, write denied by Cedar
python3 v1/p2_per_user.py --grant      # per user: alice may call listChanges, bob listAssets, nobody approve
```

The other checks (`p0_v1_identity_paths.py`, `p0_v2_iam.py` after `setup_roles.sh`, `p2_vault_freshness.py`, `p3_revoke.py` with `KC_ADMIN_CMD`, CloudTrail with `setup_trail.sh`) are described in `docs/results-v1.md`.

## Findings

**PoC 1** (`docs/results.md`)

- OBO works for a present user: the downstream sees the same `sub` with `aud` rewritten, and each user gets only their own data. The agent client never holds the downstream credential.
- Keycloak's standard token exchange does not write an `act` claim. The downstream can only tell an agent made the call from `azp`. Writing `act` needs Keycloak's preview delegation feature, which requires per-session user consent and so does not fit unattended runs.
- Without a user token, an agent's own client-credentials token is accepted by the gateway. An inbound restriction has to block it (v1 tested one on `azp`; `allowedClients` was not tested).

**Baseline for v1** (`docs/results.md`, section "PoC 2")

- Token Vault supports "consent once, run later": silent refresh works inside the IdP session limit, and after the limit the Vault returns no token and a new authorization URL.
- `GetWorkloadAccessTokenForUserId` takes an unverified user id string. Whoever holds that IAM permission can fetch the token of any user who has already consented. In the baseline the scheduler holds it; v1 removes the need.
- CloudTrail records the `ForUserId` call but not the user id passed.

**v1** (`docs/results-v1.md`, Chinese)

- The JWT path and the user-id path write different Token Vault entries (five spellings of the id were tried; none matched).
- A caller cannot ask for a workload token for a Runtime's managed workload identity, and Vault entries are per workload identity, so the grant also runs inside the Runtime. The session binding rejects another user's id.
- Invoking with `runtimeUserId` needs both `InvokeAgentRuntime` and `InvokeAgentRuntimeForUser`. No principal needs `GetWorkloadAccessTokenForUserId`.
- CloudTrail data events for `InvokeAgentRuntime` carry `runtimeSessionId` but not `runtimeUserId`. The launcher puts a hash of the user into the session id and writes a run record.
- Scheduler, launcher, Runtime, Vault and downstream work end to end. An expired, never-granted or disabled grant does not reach the downstream.
- Background gateway: the `azp` rule rejects another client's token; a separate exchange client makes the downstream see another `azp`; with Cedar in ENFORCE only the permitted tools are listed and callable. Per-user tool scope works offline: matched on the Vault token's `sub` (it has no `preferred_username`), alice may call only `listChanges` and bob only `listAssets` besides `listMyIncidents`; `approveIncident` is denied for both.
- The gateway rejects inbound tokens with under about a minute of validity left, so a 60 s access token cannot be used behind it and 120 s works. The Vault refreshes at about a minute left, and the last minute of an IdP session is unusable.
- Revocation (ending the session, or deleting the consent) works. The Vault keeps serving its cached token until about a minute is left, so the window is up to about a minute; tokens already issued stay valid until `exp`.
- By the documentation (not tested): Harness and the Gateway 3LO targets and consent portal need a JWT at inbound, so no managed component fetches a user's token while the user is absent.
- Not tested: Entra ID OBO, real multi-day session caps and idle timeouts, per-group lengths, terms confirmation, Runtime Instances, private connectivity from the gateway to the downstream, explicit Deny and SCPs, a real consent UI.

## Security notes

- Secrets (`secrets.env`, `.env`) are git-ignored. Test users use the password grant for convenience; do not do that in production.
- The mock downstream of PoC 1 and the baseline has no public endpoint and verifies tokens itself. Keycloak runs in `start-dev` mode behind a CDN that blocks the admin paths. Treat both as test scaffolding.
- The v1 code (`v1/`) is test scaffolding and is not hardened. The automation Runtime agent keeps test-only modes (`probe`, and a `gateway` mode that takes tool names and arguments from the caller). The Runtime uses the PUBLIC network mode, its execution role uses a name-prefix wildcard on the workload identity and can read the credential provider's client secret, and the v1 downstream is a token-gated public HTTP API. Remove or restrict these before any real use.
- v1 has no cleanup script yet. Its resources are named `obo-test-v1*` or `obo_test_v1*`; delete them by hand when you are done.
- Every script creates or changes resources in your own AWS account and identity provider. Read it before you run it, and do not point it at an account you do not own.
- Run `scripts/cleanup.sh` (after reading it) when you are done; the test resources keep running and cost money.
