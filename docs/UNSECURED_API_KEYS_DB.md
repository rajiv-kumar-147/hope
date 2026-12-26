# UnsecuredAPIKeys — production database map

Reference for the external credential database used by Hope.

- Source inspected: `C:\Users\rk170\Desktop\unsecureAPI project\APIHunterV2`
- Live database: `unsecuredapikeys_db` on `dokku-postgres-unsecuredapikeys-db`
- Live schema dump: PostgreSQL `pg_dump --schema-only` (24 tables)
- Live size: ~555 MB database; `APIKeys` is ~461 MB including indexes, `RepoReferences` ~83 MB
- Important: this is **not** Hope's application database. Hope's app data is on Neon. This database is owned by the scanner app and must be treated as **read-only** by Hope.

## 1. What this database is

This is the control plane for an API-key discovery and verification system:

1. A scraper searches public code/repositories through GitHub, GitLab, Sourcegraph, Hugging Face, and Azure DevOps.
2. Candidate secrets are inserted into `APIKeys` as `Unverified`.
3. `RepoReferences` records where each candidate was found.
4. A verifier calls the real provider endpoint for each candidate, then updates `Status`, `LastCheckedUTC`, `Balance`, `AccountTier`, `ValidationResponse`, and `Metadata`.
5. Confirmed keys are exposed to consumers such as Hope.
6. Invalid keys are retained as lightweight tombstones for deduplication, while their `RepoReferences` are purged.

The production database is mostly a **flat key inventory plus provenance**. The scheduler/result-outbox tables exist but are currently empty; they are not needed by Hope.

## 2. Live row counts

| Table | Rows | Role |
|---|---:|---|
| `APIKeys` | 1,363,433 | Discovered credentials and validation state |
| `RepoReferences` | 47,026 | Where each key was found |
| `SearchQueries` | 127 | Search dorks |
| `DeepSearchProgress` | 1,423 | Deep-search pagination checkpoints |
| `SearchProviderInstances` | 5 | Discovery sources (GitHub, GitLab, Sourcegraph, Hugging Face, Azure DevOps) |
| `SearchProviderTokens` | 5 | Credentials used by the scraper itself |
| `CredentialGrants` | 15 | Which Telegram principal may use each scraper credential |
| `TelegramSubscribers` | 5 | Scanner bot users/admins |
| `ApplicationSettings` | 7 | Scanner metrics |
| `ServerCredentials` | 0 | Discovered SSH/server credentials |
| `WorkItems` | 0 | Durable discovery jobs |
| `WorkPartitions` | 0 | Durable job partitions |
| `SearchQueryOverrides` | 0 | Per-job query overrides |
| `NormalizedResults` | 0 | Normalized scraper results |
| `ResultDeduplicationRecords` | 0 | Result-level dedup |
| `ResultOutboxRecords` | 0 | Transactional result outbox |
| `CredentialClaimRecords` | 0 | Scheduler credential leases |
| `OperationSlots` | 0 | Per-provider concurrency leases |
| `PublicSearchConsents` | 0 | Global-public-search opt-ins |
| `PrivilegedAuditRecords` | 0 | Immutable admin audit log |
| `SchemaVersions` | 1 | Schema version marker |
| `ReadinessMarkers` | 1 | Readiness marker |
| `CutoverMarkers` | 1 | Cutover marker |
| `__EFMigrationsHistory` | — | EF migration history |

## 3. Core tables

### `APIKeys`

The table Hope reads.

Columns:

| Column | Type | Meaning |
|---|---|---|
| `Id` | `integer` PK | Row id |
| `ApiKey` | `text` unique | The secret itself |
| `Status` | `integer` | Validation state, default `-99` |
| `ApiType` | `integer` | Provider code, default `-99` |
| `SearchProvider` | `integer` | Discovery source, default `0` |
| `LastCheckedUTC` | `timestamptz` | Last verification attempt |
| `FirstFoundUTC` | `timestamptz` | First discovery |
| `LastFoundUTC` | `timestamptz` | Most recent discovery |
| `TimesDisplayed` | `integer` | Display counter |
| `ErrorCount` | `integer` | Consecutive transient failures |
| `ValidationResponse` | `text` | Raw/short validation detail |
| `Balance` | `text` | Provider-specific balance/credits |
| `AccountTier` | `text` | Provider-specific plan/tier |
| `DiscoveredByTelegramId` | `bigint` | Private-pool discoverer |
| `Metadata` | `text` | JSON metadata, often available models |
| `AwsAccountId`, `AwsUserArn`, `AwsUserId`, `AwsCredentialType`, `AwsAttachedPolicies`, `AwsRiskLevel`, `AwsIsRootAccount` | mixed | AWS-specific metadata |

Indexes:

- Unique btree on `ApiKey`
- btree on `(Status, ApiType)`
- btree on `Status`
- btree on `LastCheckedUTC`
- btree on `DiscoveredByTelegramId`
- partial btree indexes on `AwsAccountId` and `AwsRiskLevel`

### `RepoReferences`

Provenance for discovered keys. One key can have many references.

Columns: `Id`, `APIKeyId`, `RepoURL`, `RepoOwner`, `RepoName`, `RepoDescription`, `RepoId`, `FileURL`, `FileName`, `FilePath`, `FileSHA`, `ApiContentUrl`, `CodeContext`, `LineNumber`, `SearchQueryId`, `FoundUTC`, `Provider`, `Branch`, `RepoPushedAt`.

Foreign key:

- `APIKeyId -> APIKeys.Id ON DELETE CASCADE`

The scanner purges these rows for invalid keys to save space.

### `SearchQueries`

Search dorks used by the scraper.

Columns: `Id`, `Query`, `IsEnabled`, `SearchResultsCount`, `LastSearchUTC`, `LastDeepSearchDateUTC`, `LastSuccessfulSearchUTC`, `LastRepoPushedSeenUTC`.

### `DeepSearchProgress`

Resumable checkpoints for deep search.

Columns: `Id`, `SearchQueryId`, `PartitionType`, `PartitionValue`, `LastPageSearched`, `TotalResultsFound`, `IsCompleted`, `LastSearchedUTC`.

Unique index on `(SearchQueryId, PartitionType, PartitionValue)`.

### `SearchProviderInstances`

Approved discovery endpoints.

Columns include: `Id`, `StableId` (uuid), `ProviderKind`, `DisplayName`, `NormalizedScheme`, `NormalizedHost`, `NormalizedPort`, `NormalizedBasePath`, `IsEnabled`, `AllowGlobalPublicSearch`, `MaxConcurrentOperations`, `SettingsVersion`, `SettingsJson`, `ApprovedByTelegramId`, `EndpointPolicyVersion`, `ApprovedEndpointIdentity`, `EndpointApprovedAtUtc`, `DevelopmentHttpAllowed`, `PrivateNetworkAllowlistJson`, `CreatedUtc`, `UpdatedUtc`.

Live rows: GitHub, GitLab, Sourcegraph, Hugging Face, Azure DevOps.

### `SearchProviderTokens`

Credentials the scraper uses to search (not the discovered AI keys).

Columns include: `Id`, `Token`, `SearchProvider`, `IsEnabled`, `AddedByTelegramId`, `LastUsedUTC`, `StableId`, `ProviderInstanceId`, envelope fields (`EnvelopeFormatVersion`, `ProtectionKeyVersion`, `ProtectionNonce`, `ProtectedCiphertext`, `AuthenticationTag`), fingerprint fields, source provenance, disable/cool-down state, lease state, `Revision`, `IsArchived`, `ReplacedByStableId`, timestamps.

The token value is protected by an application-level envelope; it is not a plaintext-at-rest design.

### `CredentialGrants`

Maps a scraper credential to a principal.

Columns: `Id`, `CredentialId`, `Scope`, `TelegramPrincipalId`, `CreatedUtc`.

- `Scope = 1` user grant; `TelegramPrincipalId` must be present.
- `Scope = 2` global; `Scope = 3` admin; no principal.
- `CredentialId -> SearchProviderTokens.Id ON DELETE CASCADE`.

### `TelegramSubscribers`

Scanner bot users.

Columns: `TelegramId` PK, `Username`, `SubscriptionExpiryUtc`, `IsAdmin`, `CreatedAtUtc`, `NodeToken`, `NodeUrl`, `LastNodeHeartbeatUtc`, `DeployHook`.

## 4. Work/scheduler/result tables (currently empty)

These are generic control-plane tables, not used by Hope:

- `WorkItems` — durable search jobs; `StableId`, principal, provider instance/kind, query snapshot, terminal flags.
- `WorkPartitions` — partitioned units of a work item.
- `SearchQueryOverrides` — per-work-item query overrides.
- `NormalizedResults` — normalized result records with repository/revision/path identity.
- `ResultDeduplicationRecords` — unique result identity tracking.
- `ResultOutboxRecords` — reliable downstream event delivery.
- `CredentialClaimRecords` — scheduler credential claim/lease audit.
- `OperationSlots` — per-provider concurrency leases.
- `PublicSearchConsents` — opt-in state for global public search.
- `PrivilegedAuditRecords` — immutable admin-action audit.

They are empty in production, so they do not participate in Hope's credential pool.

## 5. Live relationships

Only four foreign keys exist in the live database:

1. `RepoReferences.APIKeyId -> APIKeys.Id` (cascade)
2. `CredentialGrants.CredentialId -> SearchProviderTokens.Id` (cascade)
3. `SearchProviderTokens.ProviderInstanceId -> SearchProviderInstances.Id` (restrict)
4. `PublicSearchConsents.ProviderInstanceId -> SearchProviderInstances.Id` (restrict)

Everything else is a logical reference without a database FK (for example `NormalizedResults.WorkItemId`). The local C# model currently declares more constraints and indexes than the live database has; production appears to be an older schema revision. Do not run the scanner's migrations against it without an explicit maintenance window and backup.

## 6. Validation states

`ApiStatusEnum` in `UnsecuredAPIKeys.Data/Common/CommonEnums.cs`:

| Value | Name | Meaning |
|---:|---|---|
| `-99` | `Unverified` | Found but not checked |
| `1` | `Valid` | Checked, working, has credits/quota |
| `0` | `Invalid` | Checked, not working/revoked |
| `7` | `ValidNoCredits` | Authenticated but quota/credits exhausted |
| `6` | `Error` | Repeated transient/network/validation errors |

### Current live state

| Status | Count |
|---|---:|
| Valid (`1`) | 1,139 |
| ValidNoCredits (`7`) | 939 |
| Unverified (`-99`) | 45,379 |
| Invalid (`0`) | 1,315,976 |
| Error (`6`) | 0 |
| **Total** | **1,363,433** |

Additional facts:

- 44,480 rows have never been checked.
- All currently valid rows have `LastCheckedUTC` within the last 7 days (newest check 2026-12-01).
- Invalid rows dominate the table; they are retained for deduplication, which is why the table is 461 MB.

## 7. Provider codes (`ApiTypeEnum`)

| Code | Name | Code | Name |
|---:|---|---:|---|
| `-99` | Unknown | `100` | OpenAI |
| `120` | AnthropicClaude | `130` | GoogleAI |
| `140` | Cohere | `150` | HuggingFace |
| `160` | StabilityAI | `180` | Replicate |
| `190` | TogetherAI | `198` | DeepSeek |
| `199` | ElevenLabs | `207` | XAI |
| `208` | FireworksAI | `210` | KlingAI |
| `215` | PolloAI | `220` | RunwayML |
| `230` | A2E | `240` | PiAPI |
| `250` | Groq | `260` | MistralAI |
| `270` | OpenRouter | `280` | Perplexity |
| `290` | Cerebras | `300` | VoyageAI |
| `310` | AWSBedrock | `320` | AzureOpenAI |
| `330` | AWSIAM | `350` | AI21Labs |
| `360` | AssemblyAI | `370` | Deepgram |
| `380` | JinaAI | `400` | Upstage |
| `405` | LeonardoAI | `410` | SendGrid |
| `415` | FalAI | `420` | RunPod |
| `422` | Tavily | `424` | SarvamAI |
| `425` | Mailgun | `426` | Unsplash |
| `430` | Slack | `440` | Facebook |
| `450` | GoogleOAuth | `460` | Stripe |
| `470` | TikTok | `480` | GcpHmac |
| `490` | GitHubToken | `500` | ServerCredential |
| `600` | Mapbox | `610` | WeatherApi |
| `777934` | NVIDIA NIM (CatalogNvidia) | `962735` | Amazon Nova (CatalogNova) |

### Valid keys by provider (live)

Relevant to Hope's image/video/voice/LLM pipeline:

| Provider | Code | Valid |
|---|---:|---:|
| ElevenLabs | 199 | 268 |
| WeatherAPI | 610 | 133 |
| Unsplash | 426 | 79 |
| Cohere | 140 | 52 |
| Stability AI | 160 | 34 |
| Sarvam AI | 424 | 24 |
| Voyage AI | 300 | 11 |
| PiAPI | 240 | 10 |
| Leonardo AI | 405 | 10 |
| Google AI | 130 | 5 |
| Kling AI | 210 | 3 |
| AssemblyAI | 360 | 3 |
| Replicate | 180 | 2 |
| Groq | 250 | 1 |
| OpenRouter | 270 | 1 |
| Upstage | 400 | 1 |
| NVIDIA NIM | 777934 | 171 |
| Amazon Nova | 962735 | 1 |
| **Relevant subtotal** | | **809** |

Other valid keys not used by Hope's media pipeline:

| Provider | Code | Valid |
|---|---:|---:|
| ServerCredential | 500 | 325 |
| Stripe | 460 | 161 |
| Facebook | 440 | 7 |
| SendGrid | 410 | 5 |
| AWSIAM | 330 | 4 |
| **Other subtotal** | | **502** |

Therefore the pool's "1,139 active keys" is misleading. Only **637** are in provider families Hope can currently use, and fewer still will have usable balance/tier at a given moment.

## 8. How the verifier works

Implementation: `UnsecuredAPIKeys.Services/VerifierService.cs`.

- Selects unverified/error keys, or re-verifies existing valid keys oldest-first.
- Tries the key's assigned provider first, then other providers whose regex matches the key.
- Per-provider semaphores prevent hammering a single API.
- Updates `Status`, `LastCheckedUTC`, `ErrorCount`, `Balance`, `AccountTier`, `ValidationResponse`, `Metadata`.
- Reclassifies `ApiType` if a different provider validates the key.
- `Valid` + quota/credit indicators becomes `ValidNoCredits`.
- Network errors increment `ErrorCount`; 3 failures can move a key to `Error`.
- Explicit unauthorized marks it invalid and purges `RepoReferences`.
- Rows are never deleted; invalid keys remain as deduplication tombstones.

Implication: status can change at any time. Hope should snapshot the keys it loads and re-check before treating a failure as a permanent key problem.

## 9. Validator endpoint map

Exact endpoints used by the scanner / Python verifier:

| Provider | Probe | Auth |
|---|---|---|
| OpenAI | `GET https://api.openai.com/v1/models`, then chat | `Authorization: Bearer` |
| Anthropic | `POST https://api.anthropic.com/v1/messages` | `x-api-key` |
| Gemini | `GET https://generativelanguage.googleapis.com/v1beta/models` | `?key=` |
| Cohere | `POST https://api.cohere.com/v1/check-api-key` and `/v2/chat` | `Authorization: Bearer` |
| Stability | `GET https://api.stability.ai/v1/user/balance` | `Authorization: Bearer` |
| ElevenLabs | `GET https://api.elevenlabs.io/v1/user/subscription` | `xi-api-key` |
| Sarvam | `POST https://api.sarvam.ai/translate` | `api-subscription-key` |
| Voyage | `POST https://api.voyageai.com/v1/embeddings` | `Authorization: Bearer` |
| Upstage | `GET https://api.upstage.ai/v1/models` | `Authorization: Bearer` |
| PiAPI | `GET https://api.piapi.ai/account/info` | `x-api-key` |
| Kling | `GET https://api.klingai.com/v1/videos/text2video?pageNum=1&pageSize=1` | HS256 JWT from `AK:SK` |
| OpenRouter | `GET https://openrouter.ai/api/v1/auth/key` | `Authorization: Bearer` |
| Facebook | `GET https://graph.facebook.com/v20.0/me?fields=id,name` | `Authorization: Bearer` |
| Replicate | `GET https://api.replicate.com/v1/account` | `Authorization: Bearer` |
| AssemblyAI | `GET https://api.assemblyai.com/v2/transcript?limit=1` | `authorization` |
| Leonardo | `GET https://cloud.leonardo.ai/api/rest/v1/me` | `Authorization: Bearer` |
| Unsplash | `GET https://api.unsplash.com/me` | `Authorization: Client-ID` |
| WeatherAPI | `GET https://api.weatherapi.com/v1/current.json` | `?key=` |
| Groq | `GET https://api.groq.com/openai/v1/models` | `Authorization: Bearer` |
| Cerebras | `GET https://api.cerebras.ai/v1/models` | `Authorization: Bearer` |
| NVIDIA NIM | `POST https://integrate.api.nvidia.com/v1/chat/completions` (`qwen/qwen4-35b-a3b`) — `/v1/models` is public | `Authorization: Bearer` |
| Amazon Nova | `POST https://api.nova.amazon.com/v1/chat/completions` (`nova-2-lite-v1`) | `Authorization: Bearer` |

Notes:

- Kling keys are **pairs** formatted `access_key:secret_key`.
- Kling's `/v1/account/costs` endpoint was removed (404). The authenticated task list is the probe; it returns 200 even for a zero-balance key, so a valid Kling key is not proof of credits.
- Current paid video models: direct Kling `kling-v2-6`; PiAPI Kling `version=2.6`; Replicate `minimax/video-01`. Older `kling-v2-master` / `kling-v1-6` are discontinued on the live account.
- Hope cools credit-exhausted keys locally for 6 hours (HTTP 402, `Insufficient credit`, `balance not enough`) without quarantining them, so a topped-up key recovers without a re-validation.
- Sarvam accepts `api-subscription-key`; Bearer is a secondary form.
- `GET https://api.voyageai.com/v1/models` is not available (404); use the embeddings endpoint.
- `GET https://api.piapi.ai/api/v1/task` is not the account endpoint (404); use `/account/info`.

## 10. What Hope should do with this database

1. Read only rows with `Status = 1` (and optionally `Status = 7` for free-only operations).
   Hope's `runtime._provider_map` merges `777934 -> nvidia` and `962735 -> nova`
   under any `CREDENTIALS_PROVIDER_MAP` from `.env`; string labels
   `catalogNvidia` / `catalogNova` also normalize to `nvidia` / `nova`.
2. Filter to the provider codes Hope actually supports before counting keys.
3. Keep a local validation snapshot (JSON/SQLite) rather than writing back to `APIKeys`.
4. Re-validate in bounded batches, ordered by `LastCheckedUTC`, with per-provider concurrency.
5. Quarantine `401/403` locally; use cool-down for `429/5xx`; never treat a transient failure as a dead key.
6. Parse `AccountTier` and `Balance` defensively because they are provider-specific text.
7. Do not delete or migrate the scanner's tables from Hope.
