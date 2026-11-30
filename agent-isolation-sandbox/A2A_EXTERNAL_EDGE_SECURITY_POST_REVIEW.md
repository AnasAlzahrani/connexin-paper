# External A2A Edge Security Post-Review

## Scope

This review covers only the experimental Phase 3B-A external A2A edge:

- `docker-compose.a2a-external-edge.yml`
- `a2a_external_edge/`
- `verifier/a2a_external_edge_validation.py`
- `.env.a2a.external`
- `secrets/a2a_edge_allowed_token`
- `secrets/a2a_edge_forbidden_token`
- `secrets/connexin_gateway_token`

No baseline Connexin service, baseline Compose file, policy file, schema, or baseline verifier was modified, rebuilt, restarted, or stopped. No external device was contacted. No host port was published.

## Checks Performed

Security checks covered:

- protected file permissions and symlink status
- source-control status
- Docker build context and Dockerfile copy scope
- Docker image history, image config, image environment, and exported filesystem scan
- runtime container inspect fields
- runtime secret delivery mechanism
- logs and artifact secret-value scans
- outbound destination allowlist behavior
- container hardening controls
- dependency pinning and `pip check`
- external-edge functional regression
- baseline verifier before and after

Secret values were read only into memory for comparison. No secret value, partial secret, encoded secret, hash, or surrounding matched content was printed.

## Protected File Results

Protected paths:

```text
.env.a2a.external
secrets/a2a_edge_allowed_token
secrets/a2a_edge_forbidden_token
secrets/connexin_gateway_token
```

Results:

- `.env.a2a.external`: PASS, regular file, not a symlink, mode `600`
- `secrets/a2a_edge_allowed_token`: PASS, regular file, not a symlink, mode `600`
- `secrets/a2a_edge_forbidden_token`: PASS, regular file, not a symlink, mode `600`
- `secrets/connexin_gateway_token`: PASS, regular file, not a symlink, mode `600`
- `secrets/`: PASS, mode corrected to `700`

Ownership note:

- `.env.a2a.external` and `secrets/` are owned by the host administrator account.
- The three secret source files are owned by UID `10001` so the non-root experimental containers can read them while keeping mode `600`.
- This was necessary because the local Docker Compose implementation reported that secret `uid`, `gid`, and `mode` options are ignored for file-backed secrets.

## Source-Control Audit

Result:

```text
PASS: project is not a Git repository
```

Evidence:

- `git rev-parse --is-inside-work-tree` returned `not a git repository`.

Implications:

- No protected file is currently tracked in Git.
- No Git history rewrite is required.
- No `.gitignore` change was required for this workspace.

If this project is later placed under Git, the exact required ignore rules are:

```text
/.env.a2a.external
/secrets/a2a_edge_allowed_token
/secrets/a2a_edge_forbidden_token
/secrets/connexin_gateway_token
```

## Docker Build-Context Decision

Result:

```text
PASS
```

The experimental build context is:

```text
./a2a_external_edge
```

Therefore these protected paths are outside the Docker build context:

- `.env.a2a.external`
- `secrets/a2a_edge_allowed_token`
- `secrets/a2a_edge_forbidden_token`
- `secrets/connexin_gateway_token`

Fixes applied to experimental files:

- Added `a2a_external_edge/.dockerignore`
- Replaced broad Dockerfile `COPY . /app` with narrow copies:
  - `COPY config.py /app/config.py`
  - `COPY executor.py /app/executor.py`
  - `COPY server.py /app/server.py`
  - `COPY client.py /app/client.py`

The Dockerfile does not use:

- `ADD .`
- remote `ADD`
- secret build arguments
- secret environment values

## Image Audit

Images audited:

- `connexin-a2a-external-edge-a2a_external_edge:latest`
- `connexin-a2a-external-edge-a2a_conformance_peer:latest`

Results:

- Docker image history: PASS
- Image configuration: PASS
- Image environment: PASS
- Exported image filesystem contents: PASS

No protected secret value was found in image history, image config, image environment, or exported image filesystem contents.

Required token rotation:

```text
None
```

The real Connexin Gateway token was not found in the experimental image or persistent logs.

## Runtime Secret Delivery

Result:

```text
PASS
```

Credentials are delivered to experimental containers as read-only files under:

```text
/run/secrets/...
```

Container environment variables contain only non-secret file paths such as:

```text
A2A_EDGE_ALLOWED_TOKEN_FILE=/run/secrets/a2a_edge_allowed_token
A2A_EDGE_FORBIDDEN_TOKEN_FILE=/run/secrets/a2a_edge_forbidden_token
CONNEXIN_GATEWAY_TOKEN_FILE=/run/secrets/connexin_gateway_token
```

Raw credential values were not found in:

- container environment variables
- container labels
- command
- entrypoint
- healthcheck
- Docker inspect output
- process command lines

## Runtime Hardening

Experimental services audited:

- `a2a_external_edge`
- `a2a_conformance_peer`

Results:

- non-root user: PASS
- privileged mode disabled: PASS
- `cap_drop: ALL`: PASS
- `no-new-privileges:true`: PASS
- read-only root filesystem: PASS
- `/tmp` tmpfs: PASS
- CPU limit: PASS
- memory limit: PASS
- PID limit: PASS
- no Docker socket mount: PASS
- no sensitive host mounts: PASS
- no host networking: PASS
- no host-published ports: PASS
- no baseline Docker network attachment: PASS

The conformance peer also cannot directly resolve baseline service names:

- `message_bus`: PASS
- `worker`: PASS
- `reviewer`: PASS

## Log And Artifact Audit

Result:

```text
PASS
```

Protected values were compared against:

- external-edge container logs
- conformance-peer container logs
- source files
- Compose files
- Dockerfiles
- verifier files
- Markdown reports
- generated dependency report

No protected secret value was found.

Authorization headers and credential values were not logged.

Ticket payload persistence:

- No intentional ticket payload persistence is implemented in the external edge.
- Runtime logs did not contain protected credential values.
- The baseline Message Bus ledger still records metadata events as designed; it does not store full payload bodies as a payload-level audit log.

## Outbound Destination Validation

Result:

```text
PASS
```

The outbound SDK client now rejects destinations before network access unless they match the configured allowlist.

Rejected test cases:

- arbitrary external URL: PASS
- unconfigured localhost URL: PASS
- Docker service-name URL: PASS
- unsupported scheme: PASS
- URL containing user-info credentials: PASS

The allowed local test Agent Card URL remains:

```text
http://a2a_external_edge:8080/.well-known/agent-card.json
```

No public internet or doctor device was contacted.

## Dependency Audit

Direct dependency pin:

```text
a2a-sdk[fastapi]==1.1.1
```

Result:

- direct dependency pin exact: PASS
- `pip check` inside the edge container: PASS
- resolved dependency versions recorded in `a2a_external_edge/DEPENDENCIES_RESOLVED.txt`

No vulnerability scanner was installed.

## Functional Regression

Baseline before changes:

```json
{
  "connectivity": "PASS",
  "isolation": "PASS",
  "metrics_report": "PASS",
  "overall": "PASS"
}
```

Compile:

```text
python3 -m compileall a2a_external_edge verifier/a2a_external_edge_validation.py
PASS
```

External edge validation:

```text
python3 verifier/a2a_external_edge_validation.py
PASS
```

The external-edge verifier confirmed:

- Agent Card discovery through the official SDK
- auth rejection for missing and wrong tokens
- `403` for valid identity without skill permission
- malformed/unsupported request handling
- outbound destination rejection
- ten successful official SDK `SendMessage` requests
- ledger correlation through the real Gateway, Message Bus, worker, and reviewer
- no secret values in experimental logs

Latency summary from the final verifier run:

```json
{
  "connexin_workflow_latency_ms": {
    "avg": 593.678,
    "count": 10,
    "max": 812.993,
    "min": 536.133
  },
  "sdk_client_http_latency_ms": {
    "avg": 611.221,
    "count": 10,
    "max": 831.141,
    "min": 551.965
  },
  "total_edge_to_edge_latency_ms": {
    "avg": 726.976,
    "count": 10,
    "max": 933.525,
    "min": 657.461
  }
}
```

Baseline after changes:

```json
{
  "connectivity": "PASS",
  "isolation": "PASS",
  "metrics_report": "PASS",
  "overall": "PASS"
}
```

## Files Modified

Experimental files modified during this review:

- `a2a_external_edge/Dockerfile`
- `a2a_external_edge/config.py`
- `a2a_external_edge/client.py`
- `verifier/a2a_external_edge_validation.py`

Experimental files created during this review:

- `a2a_external_edge/.dockerignore`
- `a2a_external_edge/DEPENDENCIES_RESOLVED.txt`
- `A2A_EXTERNAL_EDGE_SECURITY_POST_REVIEW.md`

Protected file permission correction:

- `secrets/` changed to mode `700`

No baseline files were modified.

## Remaining Limitations

- The edge is not externally exposed.
- Tailscale Phase 3B-B is not implemented.
- HTTPS external profile has not been deployed.
- No doctor device or Endoglin endpoint was contacted.
- The local Docker Compose implementation ignores secret `uid`, `gid`, and `mode` options, so host-side ownership is used to allow non-root runtime reads.
- This review does not replace a full dependency vulnerability scan.
- This review does not prove production-grade authorization, rate limiting, replay protection, or long-term credential lifecycle management.

## Final Decision

```text
EXTERNAL A2A EDGE SECURITY POST-REVIEW PASS
```
