# Connexin / TGF-b Dual-Luna Lab Report

## Result

CONNEXIN DUAL-LUNA LAB PASS

The isolated cross-device lab completed successfully after correcting the OpenRouter Luna request parameters. The demo used `openai/gpt-5.6-luna` on both TGF-b and the Connexin lab worker, with ZDR/privacy constraints preserved and no fallback or mock model.

## Files Created

- `connexin_luna_lab/app.py`
- `connexin_luna_lab/Dockerfile`
- `docker-compose.connexin-luna-lab.yml`
- `tgfb_luna_lab/tgfb_luna_demo.py`
- `connexin-luna-lab`
- `verifier/connexin_luna_lab_validation.py`
- `CONNEXIN_LUNA_LAB_README.md`
- `CONNEXIN_LUNA_LAB_REPORT.md`

## Files Modified During Compatibility Fix

- `tgfb_luna_lab/tgfb_luna_demo.py`
- `connexin_luna_lab/app.py`
- `connexin-luna-lab`
- `verifier/connexin_luna_lab_validation.py`

## Isolated Lab Topology

```text
TGF-b host script
  -> 127.0.0.1:29290 on TGF-b
  -> restricted OpenSSH reverse tunnel
  -> 127.0.0.1:19290 on Connexin
  -> connexin-luna-lab external_edge
  -> gateway
  -> message_bus
  -> worker
  -> reviewer
  -> gateway
  -> signed lab response
```

The stable Connexin runtime was not modified, stopped, restarted, rebuilt, or replaced.

## Security Validation Completed

- Baseline verifier before lab startup: PASS.
- Corrected metadata-safe OpenRouter probe with Connexin key: PASS.
- Corrected metadata-safe OpenRouter probe with TGF-b key: PASS.
- Lab containers ran under project `connexin-luna-lab`.
- Lab edge was bound to `127.0.0.1:19290` only.
- No lab service except `external_edge` published a host port.
- Lab containers used non-root UID, `cap_drop: ALL`, `no-new-privileges:true`, read-only root filesystems, `/tmp` tmpfs, and CPU/memory/PID limits.
- No Docker socket mount was detected.
- Missing Bearer authentication was rejected.
- Wrong Bearer/HMAC was rejected.
- Expired signed request was rejected.
- Nonce replay was rejected.
- Oversized unauthenticated payload did not reach the workflow.
- Recent lab logs did not contain obvious token, Authorization, or OpenRouter secret patterns.
- Restricted tunnel key could not execute arbitrary shell commands.
- Unrelated reverse forwarding was rejected by the `permitlisten` restriction.
- Message Bus ledger contained the complete lab route:
  - `gateway -> worker`
  - `worker -> reviewer`
  - `reviewer -> gateway`
- Baseline verifier after the successful lab run: PASS.

## OpenRouter Compatibility Diagnosis

The initial TGF-b Luna preparation step called:

```text
https://openrouter.ai/api/v1/chat/completions
model: openai/gpt-5.6-luna
```

OpenRouter returned HTTP 404 because the request included parameters that were not compatible with `provider.require_parameters=true` for the Azure Luna endpoint. The fixed request uses:

- `model: openai/gpt-5.6-luna`
- `max_completion_tokens`
- no `max_tokens`
- no `temperature`
- no `top_p`
- no `tools`
- `response_format` with strict `json_schema`
- `provider.zdr: true`
- `provider.data_collection: deny`
- `provider.require_parameters: true`
- `provider.allow_fallbacks: false`
- `provider.only: ["azure"]`

Both Connexin and TGF-b metadata-safe probes passed after this correction.

## Demo Output Polish

The live demo output was polished without changing the architecture, transport, security controls, model, ZDR policy, or stable Connexin runtime.

Changes:

- Recorded `finish_reason` for every Luna response.
- Failed closed unless `finish_reason == "stop"`.
- Increased `max_completion_tokens` conservatively to `512`.
- Kept strict JSON schemas with bounded `maxLength` fields.
- Normalized presentation text with Unicode NFKC.
- Printed JSON with `ensure_ascii=False`.
- Added readable transcript lines for:
  - Connexin External Edge
  - Gateway
  - Message Bus
  - Worker Luna
  - Reviewer
  - response return to TGF-b
- Kept full sanitized JSON output after the readable transcript.

Diagnosis:

- The previous implementation did not record `finish_reason`, so the old run cannot prove whether OpenRouter stopped because of a completion limit.
- The polished implementation now records and validates `finish_reason`.
- Two live runs after the fix both returned `finish=stop` for TGF-b Luna preparation and final summary.
- Both live runs displayed complete `recommended_action` and final summary sentences.

## Live Demo Evidence

The live TGF-b-side command completed:

```bash
./connexin-luna-lab demo
```

Observed sanitized result:

- TGF-b Luna structured task: PASS.
- TGF-b Luna model: `openai/gpt-5.6-luna`.
- Signed A2A request sent through the restricted SSH reverse tunnel: PASS.
- Connexin lab edge accepted signature and nonce: PASS.
- Connexin lab worker Luna model use recorded: `openai/gpt-5.6-luna`.
- Reviewer approved the result.
- Signed response returned.
- Final TGF-b Luna summary: PASS.
- Final HTTP status: `200`.
- Workflow status: `completed`.
- Trace ID: `e59dbcdb-6072-4668-abf1-72a06a69d44f`.
- Task ID: `a8794caf-5b91-4dce-b92f-df50ce5c50ca`.
- Reported route:
  - `external_edge -> gateway`
  - `gateway -> message_bus -> worker`
  - `worker -> message_bus -> reviewer`
  - `reviewer -> message_bus -> gateway`

Additional polished-output validation:

- Run 1 task ID: `228c2924-92a1-4afb-ae09-106aa2783781`.
- Run 1 trace ID: `933e6cdc-bbb4-4e57-b215-ea0e0d50af4c`.
- Run 1 TGF-b Luna finish reasons: `stop`, `stop`.
- Run 1 displayed recommendation and summary ended with complete sentence punctuation.
- Run 2 task ID: `b3cf93f8-11b4-489d-b3c9-b04e61816371`.
- Run 2 trace ID: `d539f0cc-8230-4fed-9405-e1ce0c05155c`.
- Run 2 TGF-b Luna finish reasons: `stop`, `stop`.
- Run 2 displayed recommendation and summary ended with complete sentence punctuation.
- Lab verifier after polish: PASS.
- Stable baseline verifier after polish: PASS.

## Secret Handling

No secret values, Authorization headers, OpenRouter API keys, HMAC secrets, or Bearer tokens were printed or written into source files. Lab secret files were kept mode `0600`; local lab secret ownership was adjusted to UID `10001` so non-root containers could read file-backed secrets without making them world-readable.

## Current Lab State

The isolated lab remains running because the functional and security validation passed.

## Cleanup / Rollback

The lab containers and lab Docker networks were stopped and removed with:

```bash
./connexin-luna-lab stop
```

Full lab cleanup, if desired:

```bash
./connexin-luna-lab stop
docker compose -p connexin-luna-lab -f docker-compose.connexin-luna-lab.yml down --volumes
ssh -i /root/.ssh/connexin_tgfb_luna_deploy omar@138.68.59.100 'rm -rf /home/omar/tgfb-luna-lab'
```

## Remaining Limitations

- This is an isolated lab, not a modification of stable Connexin 0.3.2.
- The lab uses synthetic ticket data only.
- The lab uses a minimal lab A2A/HMAC envelope, not a claim of full external production A2A readiness.
- OpenSSH reverse tunnel setup is lab-specific and intentionally loopback-bound.
