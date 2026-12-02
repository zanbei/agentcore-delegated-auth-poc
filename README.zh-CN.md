# AgentCore 委托授权 PoC

[English](README.md) | 简体中文

在 Amazon Bedrock AgentCore 上,让 agent 代替用户行动的概念验证。谁在操作、用户在不在场,决定了下游需要知道什么:

| 情况 | 用户在不在场 | 下游需要知道什么 | 对应 |
|---|---|---|---|
| 用户本人操作 | 在 | 用户是谁 | 对照组,不需要 PoC |
| agent 代办 | 在 | 用户是谁,以及这是 agent 在代办 | **PoC 1**:经 AgentCore Gateway 做 OBO 令牌交换 |
| agent 在后台自主执行 | 不在 | 这件事替谁做,以及这是后台任务 | **v1**:Scheduler、launcher、AgentCore Runtime、Token Vault、后台网关 |

v1 的**基线**(本仓库早期版本里叫 PoC 2)是第一版、最直接的无人值守做法:调度器角色自己从 Token Vault 取用户的令牌,直接调用下游。它证明了 Vault 能做到"同意一次,稍后运行",硬过期由身份提供商控制;也测出了让调用方自己取令牌的问题。v1 逐一解决了这些问题。基线的代码和资源仍被 v1 使用。

三种情况下,下游都只能靠令牌的 `sub` 和 `azp` 区分:Keycloak 的标准令牌交换不写 `act` 声明。

用户不在场的路径模拟的是工作区类平台里常见的一种模式:每用户一个认证锚点、把会话转发给各个工作区、再由服务端保管一份刷新凭据,让无人值守的自动任务在硬过期之前可以运行。本仓库把这套模式映射到 AgentCore,并测出它哪里成立、哪里有缺口。

状态:实验性质,不是生产代码。许可证:MIT-0(见 `LICENSE`)。所有测试都在同一个账号、同一个区域(us-west-2)里,身份提供商是 Keycloak,多数检查只跑了一次:数字是测量值,不是基准测试。v1 的设计和结果是中文文档:`docs/design.zh-CN.md` 和 `docs/results-v1.md`。设计里有没做的部分,哪些测过见结果文件。

## 用户在场:PoC 1

橙色 = AgentCore 的功能,橙色粗线是 OBO(分组框就是 AgentCore 的服务)。蓝色 = 外部身份提供商。绿色 = 下游。◆ = 对 AgentCore 的 API 调用。

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 18, "rankSpacing": 28, "padding": 8}, "themeVariables": {"fontSize": "13px"}}}%%
flowchart LR
    U["用户"] -->|"登录,aud=agent-app"| C["Agent 客户端<br/>(只转发用户令牌)"]
    C -->|"tools/call + 用户令牌<br/>aud=agent-app"| G
    subgraph AC["Amazon Bedrock AgentCore"]
        G["Gateway<br/>• 入站 CUSTOM_JWT 校验<br/>• OpenAPI 目标,出站 OAuth"]
        O["🔑 OBO 令牌交换(AgentCore Identity)<br/>凭据提供者:grantType TOKEN_EXCHANGE<br/>输入用户令牌 → 输出下游令牌<br/>◆ GetResourceOauth2Token"]
        G ==>|"① 请求出站令牌"| O
    end
    O <==>|"② RFC 8693<br/>subject_token = 用户令牌"| K[("Keycloak<br/>签发新令牌<br/>外部身份提供商,不属于 AgentCore")]
    G ==>|"③ Bearer,aud=itsm-api"| D["模拟 ITSM API<br/>(Lambda)<br/>sub 不变:看到的是真实用户<br/>只返回该用户的数据"]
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

**OBO 在哪里。** 网关出站 OAuth 向 AgentCore Identity 要令牌(①),Identity 到身份提供商用用户令牌做交换(RFC 8693,②),下游收到发给它自己、但仍带用户 `sub` 的令牌(③)。下游看到 `azp=agent-app`,据此知道是 agent 在代办。OBO 需要一张有效的用户令牌作为 `subject_token`,单靠它服务不了不在场的用户。

## 用户不在场:v1

[![v1 架构](docs/v1-architecture.zh-CN.png)](docs/v1-architecture.zh-CN.svg)

蓝色虚线 ①–④ 是授予(用户在场,一次),黄色实线 A–G 是无人值守的运行,红色是 AgentCore 的功能。源文件:`docs/v1-architecture.zh-CN.drawio`(用 draw.io 打开)。

- **授予(用户在场,一次,①–④)。** 授权入口带 `runtimeUserId` 调用 Runtime(① 连接,④ 完成,中间的 ② ③ 是登录和同意),由 Runtime 去调 Identity。原因是调用方不能为 Runtime 的托管工作负载身份取工作负载令牌,而且 Vault 条目按工作负载身份分开。
- **使用(用户不在场,A–G)。** Scheduler、launcher(查登记表)、Runtime(读 Vault)、后台网关(`azp` 规则、用独立客户端做 OBO 交换、Cedar 默认拒绝)、下游。Vault 令牌的受众只有交换客户端,下游不收它,Runtime 对下游也没有权限,所以每次调用都经过网关。没有任何主体持有 `GetWorkloadAccessTokenForUserId`。
- **为什么有一段自建代码。** 只有 launcher 和 Runtime 里一小段固定的 agent。按文档,Harness、Gateway 的 3LO 目标和同意门户都要求入站带 JWT,所以用户不在场时没有托管组件能取用户的令牌。

### 基线:调度器自己取令牌

红色虚线 = 信任关键的调用方和审计缺口。

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 18, "rankSpacing": 28, "padding": 8}, "themeVariables": {"fontSize": "13px"}}}%%
flowchart LR
    APP["应用(用户在场,仅一次)<br/>任务 → 用户 sub"] -->|"◆ ForUserId · ◆ GetResourceOauth2Token<br/>◆ CompleteResourceTokenAuth"| ID
    subgraph AC["Amazon Bedrock AgentCore"]
        ID["Identity<br/>• 3LO 凭据提供者(USER_FEDERATION)<br/>• 工作负载身份<br/>• Token Vault(用户 × agent)<br/><b>这里是 3LO,不是 OBO:没有交换,之后也不需要用户令牌</b>"]
    end
    B["用户浏览器<br/>登录 + 同意"] -->|"同意"| K[("Keycloak agent-bg<br/>外部身份提供商,不属于 AgentCore")]
    K -->|"授权码"| ID
    ID -.->|"刷新,直到会话上限"| K
    S["调度器(IAM 角色)<br/>唯一持有 ForUserId<br/>CloudTrail:不记用户 ID"] -->|"◆ ForUserId(任务中的 sub)<br/>◆ GetResourceOauth2Token"| ID
    ID -->|"访问令牌"| S
    S -->|"lambda:Invoke + Bearer"| D["模拟 ITSM API<br/>仅 IAM 可调用"]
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

基线测出了什么(`docs/results.md` 的 "PoC 2" 一节),以及 v1 改了什么:

| | 基线 | v1 |
|---|---|---|
| 同意一次,稍后运行 | 成立:会话上限内静默刷新,超过上限返回新的授权链接 | 同一机制 |
| 谁能取用户的令牌 | 调度器角色持有 `GetWorkloadAccessTokenForUserId`,它接受未经验证的用户 ID,能取任何已同意用户的令牌 | 没有主体持有它;launcher 只能以用户身份调用一个 Runtime,由 Runtime 在内部读 Vault |
| 审计 | CloudTrail 记录调用,不记录用户 ID | `runtimeSessionId` 里带用户的哈希,登记表里写运行记录 |
| 到下游的路径 | 带 Vault 令牌 `lambda:Invoke`,不经网关 | 始终经后台网关:`azp` 规则、Cedar 策略、OBO 交换 |
| 下游看到的 `azp` | `agent-bg` | `agent-bg-ex`(独立的交换客户端) |

## 对比与 AgentCore 功能

| | PoC 1(agent 代办,用户在场) | v1(后台任务,用户不在场) |
|---|---|---|
| 流程 | 每次调用做 OBO 令牌交换 | 3LO 同意一次,Token Vault 保管,每次调用在后台网关做 OBO |
| 凭据提供者 | `obo-test-keycloak`(OBO) | `obo-test-bg-3lo`(3LO)、`obo-test-v1-bg-ex`(OBO) |
| 调用时的用户令牌 | 用户当前会话的令牌,每次调用都要 | Vault 保管的用户令牌(来自之前的一次同意) |
| 用户身份从哪来 | 用户的 JWT,在网关校验 | `runtimeUserId`,来自用户在场时写进登记表的记录 |
| 下游看到的 `azp` | `agent-app` | `agent-bg-ex` |

用到的 AgentCore 功能:

| 功能 | 服务 | 用在 |
|---|---|---|
| MCP 网关、入站 `CUSTOM_JWT` 校验 | Gateway | PoC 1、v1 |
| OpenAPI 目标,出站 OAuth `TOKEN_EXCHANGE` | Gateway | PoC 1、v1 |
| 带 OBO 配置的 OAuth2 凭据提供者(RFC 8693,`actorTokenContent=NONE`) | Identity | PoC 1、v1 |
| 入站按 `azp` 的自定义声明规则 | Gateway | v1 |
| OAuth2 凭据提供者,3LO(`USER_FEDERATION`) | Identity | 基线、v1 |
| 工作负载身份与允许的回调地址 | Identity | 基线、v1 |
| Token Vault:按用户 x agent 保存令牌,静默刷新 | Identity | 基线、v1 |
| `GetWorkloadAccessTokenForUserId` | Identity | 只有基线 |
| `GetResourceOauth2Token` | Identity | PoC 1(网关服务角色)、基线、v1(Runtime 内部,以及网关角色) |
| `CompleteResourceTokenAuth` | Identity | 基线、v1(Runtime 内部) |
| 用代码包部署的 Runtime、IAM 入站;`runtimeUserId` 加 `InvokeAgentRuntimeForUser`;工作负载令牌通过 `WorkloadAccessToken` 请求头交给 agent | Runtime | v1 |
| 策略引擎加 Cedar 策略(先 LOG_ONLY,再 ENFORCE) | Policy | v1 |

不属于 AgentCore:Keycloak(签发令牌,决定同意页和会话上限)、IAM 角色、launcher、登记表、下游 API、CloudTrail。PoC 1 和基线没有用 Runtime 和 Policy。本仓库都没有用 Memory、Runtime Instances、同意门户和 Harness。

**AWS 部署视图(us-west-2)**

[![AWS 部署架构](docs/architecture-aws.png)](docs/architecture-aws.svg)

全部资源在同一个账号、同一个区域。Keycloak 在一台 EC2 上充当企业身份提供商,前面是 CloudFront(安全组只放行 CloudFront 的回源流量,没有 SSH,运维走 Systems Manager)。模拟下游是一个没有公网入口的 Lambda。PoC 1 的网关目标目前指向一个已删除的端点,所以这套部署里 PoC 1 跑不通,图上已标出。点击图片可打开矢量版。图里是 PoC 1 和基线。v1 在同一个账号和区域里新增了:自动任务 Runtime、launcher Lambda 和它的 EventBridge Scheduler 角色、DynamoDB 登记表、带策略引擎的后台网关、挂在同一个 Lambda 前面的令牌门控 HTTP API,以及记录 Runtime 数据事件的 CloudTrail trail。

**模式 → AgentCore 对照**

| 模式中的组件 | AgentCore 对应 | 本仓库是否实现 |
|---|---|---|
| 每用户认证锚点 | 身份提供商会话 + AgentCore 工作负载身份 | 部分:没有长期运行的每用户 broker |
| 把会话转发给工作区(用户在场) | Gateway 每次请求做 OBO 交换 | 是(PoC 1) |
| 服务端保管的刷新凭据 | Token Vault,3LO 授权码流程 | 是(v1;最早在基线里测过) |
| 硬过期,到期由用户重新同意 | 身份提供商的刷新令牌 / 会话有效期 | 是(v1;最早在基线里测过) |
| 限制谁能使用这份凭据 | 基线:调度器角色持有 `ForUserId`。v1:没有主体持有 `ForUserId`,调用方需要对一个 Runtime 同时有 `InvokeAgentRuntime` 和 `InvokeAgentRuntimeForUser` | 是 |
| 无人值守的自动任务 | EventBridge Scheduler、launcher、自动任务 Runtime | 是(v1) |
| 工作区(每用户计算环境) | AgentCore Runtime 会话或 Runtime Instances | **否** |
| 同意页和授权列表 | 登记表前面的控制台 | **否**(用脚本代替) |

## 目录

```
poc/          kc_check.py   手工做 Keycloak 令牌交换,并直接检查下游
              e2e.py        PoC 1:以 alice 和 bob 的身份经网关做 MCP 调用
              bg3lo.py      v1 的基线:setup / run / later(3LO 同意、调度器取令牌、过期);
                            v1/lib.py 引用了它的辅助函数
              bg_test.py    OBO 网关上"没有用户令牌"的场景(E1–E4)
              cdp_login.mjs 用 Chrome(CDP)完成登录与同意页
downstream/   index.mjs     模拟 ITSM API(Lambda):校验 JWT 的 iss / exp / aud / 签名,只返回调用者自己的数据;
                            GET /incidents、GET /changes、GET /assets、POST /incidents/{id}/approve
scripts/      keycloak-setup.sh、cleanup.sh(PoC 1 和基线;v1 建在同一个 realm 上)
v1/           auto_agent/main.py   自动任务 Runtime 里的 agent 代码(connect、complete、use、gateway、probe)
              launcher/handler.py  launcher Lambda:查登记表,用 runtimeUserId 调用 Runtime
              deploy_*.sh          自动任务 Runtime、launcher 和登记表、后台网关、下游 HTTP API
              setup_roles.sh、setup_trail.sh、keycloak-v1.sh、attach_policy.py
              p0_*.py p1_*.py p2_*.py p3_*.py   对应 docs/results-v1.md 的各项检查
              lib.py rt.py gw_authorizer.py gw_direct.py   辅助脚本
docs/         setup.md、results.md(PoC 1 和基线,英文),design.zh-CN.md 和 results-v1.md(v1,中文),
              architecture-aws.svg / .png(PoC 1 和基线的部署图),
              v1-architecture.en / .zh-CN(.drawio 源文件、.svg、.png)
LICENSE       MIT-0
```

## 运行

前提:开通了 AgentCore 的 AWS 账号、AWS CLI v2、Python 3、Node 22+、`uv` 和 `zip`(v1 会把 boto3 打进 Runtime 和 Lambda 的代码包)、一个可通过 HTTPS 访问的 Keycloak 26.2 及以上版本(不能是 `localhost`,AgentCore 要能访问 discovery 地址)、以及用 `--remote-debugging-port=9222` 启动的 Chrome(用于同意页这一步)。

**PoC 1,以及 v1 依赖的搭建**

```bash
cp .env.example .env && $EDITOR .env && set -a && . ./.env && set +a
# 按 docs/setup.md 创建 Keycloak 客户端、OAuth2 凭据提供者、
# 网关和目标、工作负载身份以及 IAM 角色
python3 poc/e2e.py                 # PoC 1
# 基线(可选,复现 docs/results.md 的 "PoC 2")。要在 v1/keycloak-v1.sh 之前跑:
# 那一步把 agent-bg 从 itsm 范围改成 itsm-bg,之后基线直接调下游会被拒绝。
python3 poc/bg3lo.py setup         # alice 在浏览器里同意
python3 poc/bg3lo.py run           # 调度器取她的令牌,并跑反向测试
python3 poc/bg3lo.py later         # 分别在访问令牌过期后、会话上限之后再运行
```

**v1** 需要按 `docs/setup.md` 第 1、2、4 节搭好的 realm、Keycloak 客户端 `agent-bg`、3LO 凭据提供者 `obo-test-bg-3lo` 和 Lambda `obo-test-itsm`,不需要运行基线。每个脚本开头的注释写明了它需要什么,先读再跑。

```bash
# 在 Keycloak 主机上:交换客户端、受众映射器、120 秒的访问令牌、agent-bg 改用 itsm-bg 范围
BGEX_SECRET=... bash v1/keycloak-v1.sh
bash v1/deploy_downstream_api.sh        # 打印 API 地址:导出 DOWNSTREAM_URL
export BGEX_SECRET=... && bash v1/deploy_bg_gateway.sh    # 打印网关 ID 和地址:导出 BG_GATEWAY_ID、GATEWAY_URL
python3 v1/attach_policy.py LOG_ONLY    # 之后改成 ENFORCE
bash v1/deploy_auto_runtime.sh          # 需要 GATEWAY_URL;打印 agentRuntimeId:导出 AUTO_RUNTIME_ID
aws bedrock-agentcore-control update-workload-identity --name "$AUTO_RUNTIME_ID" \
  --allowed-resource-oauth2-return-urls "$KC_ISSUER/.well-known/openid-configuration"
bash v1/deploy_launcher.sh
python3 v1/p0_v2_runtime_grant.py       # 经 Runtime 授予(有浏览器步骤),再使用
python3 v1/p2_use_via_gateway.py        # use:Vault 令牌 -> 后台网关(OBO)-> 下游
python3 v1/p1_launcher.py               # Scheduler -> launcher -> Runtime -> Vault -> 网关 -> 下游
python3 v1/p2_gateway.py                # gateway 模式:读放行,写被 Cedar 拒绝
python3 v1/p2_per_user.py --grant      # 按用户:alice 可调 listChanges,bob 可调 listAssets,都不能审批
```

其余检查(`p0_v1_identity_paths.py`、先跑 `setup_roles.sh` 的 `p0_v2_iam.py`、`p2_vault_freshness.py`、需要 `KC_ADMIN_CMD` 的 `p3_revoke.py`、用 `setup_trail.sh` 开的 CloudTrail)见 `docs/results-v1.md`。

## 发现

**PoC 1**(详见 `docs/results.md`)

- 用户在场时 OBO 成立:下游看到的 `sub` 不变,`aud` 被改写,每个用户只拿到自己的数据。agent 客户端从不持有下游凭据。
- Keycloak 的标准令牌交换不写 `act` 声明,下游只能通过 `azp` 判断这是 agent 的调用。要写入 `act` 需要 Keycloak 的预览功能"委托",它要求每个会话都由用户同意,不适合无人值守的场景。
- 没有用户令牌时,网关会接受 agent 自己的 client-credentials 令牌,需要在入站做限制(v1 测了按 `azp` 的规则,`allowedClients` 没有测)。

**v1 的基线**(详见 `docs/results.md` 的 "PoC 2" 一节)

- Token Vault 能做到"同意一次,稍后运行":在身份提供商的会话上限之内会静默刷新;超过上限后,Vault 不再返回令牌,而是返回新的授权链接。
- `GetWorkloadAccessTokenForUserId` 接受的是未经验证的用户 ID 字符串。谁持有这个 IAM 权限,谁就能取出任何已经同意过的用户的令牌。基线里调度器持有它,v1 不再需要。
- CloudTrail 会记录 `ForUserId` 的调用,但不记录传入的用户 ID。

**v1**(详见 `docs/results-v1.md`)

- 用户 JWT 路径和用户标识路径写入的是不同的 Token Vault 条目(试了五种用户标识写法,都对不上)。
- 调用方不能为 Runtime 的托管工作负载身份取工作负载令牌,Vault 条目又按工作负载身份分开,所以授予也在 Runtime 里完成。会话绑定会拒绝另一个用户的标识。
- 带 `runtimeUserId` 调用需要同时有 `InvokeAgentRuntime` 和 `InvokeAgentRuntimeForUser`。没有主体需要 `GetWorkloadAccessTokenForUserId`。
- `InvokeAgentRuntime` 的 CloudTrail 数据事件有 `runtimeSessionId`,没有 `runtimeUserId`。launcher 把用户的哈希放进会话 ID,并写一条运行记录。
- Scheduler、launcher、Runtime、Vault、下游整条链路跑通。授权过期、从未授权、已关闭时都不会调用下游。
- 后台网关:`azp` 规则会拒绝另一个客户端的令牌;独立的交换客户端让下游看到不同的 `azp`;Cedar 在 ENFORCE 下只列出并放行被允许的工具。离线场景下可以按用户限定工具:策略匹配 Vault 令牌的 `sub`(令牌里没有 `preferred_username`),除 `listMyIncidents` 外 alice 只能调 `listChanges`,bob 只能调 `listAssets`,两人都不能调 `approveIncident`。
- 网关入站会拒绝剩余有效期不足约一分钟的令牌,所以 60 秒的访问令牌在网关后面用不了,120 秒可以。Vault 在剩余约一分钟时刷新,身份提供商会话的最后一分钟不可用。
- 撤销(结束会话,或删除同意)有效。Vault 一直返回缓存的令牌,直到剩余约一分钟,所以窗口最多约一分钟;已经签发的令牌用到 `exp`。
- 按文档(没有实测):Harness、Gateway 的 3LO 目标和同意门户都要求入站带 JWT,所以用户不在场时没有托管组件能取用户的令牌。
- 没有测:Entra ID 的 OBO、真实的以天计的会话上限和空闲超时、按用户组区分时长、条款确认、Runtime Instances、网关到私有下游的连通、显式 Deny 和 SCP、真正的授权页面。

## 安全说明

- 密钥文件(`secrets.env`、`.env`)已加入 `.gitignore`。测试用户为了方便使用了密码模式,生产环境不要这样做。
- PoC 1 和基线的模拟下游没有公网入口,并自己校验令牌。Keycloak 以 `start-dev` 模式运行,前面有一层屏蔽管理路径的 CDN。这两者都只是测试脚手架。
- v1 代码(`v1/`)是测试脚手架,没有加固。自动任务 Runtime 里的 agent 保留了测试用的模式(`probe`,以及从调用方取工具名和参数的 `gateway` 模式);Runtime 用 PUBLIC 网络模式;它的执行角色对工作负载身份用了名称前缀通配,还能读凭据提供者的客户端密钥;v1 的下游是令牌门控的公网 HTTP API。真正使用前要去掉或收紧这些。
- v1 还没有清理脚本。它的资源名以 `obo-test-v1` 或 `obo_test_v1` 开头,用完请手动删除。
- 每个脚本都会在你自己的 AWS 账号和身份提供商里创建或修改资源。运行前请先阅读,不要对不属于你的账号运行。
- 用完后请阅读并运行 `scripts/cleanup.sh`。测试资源会持续运行并产生费用。
