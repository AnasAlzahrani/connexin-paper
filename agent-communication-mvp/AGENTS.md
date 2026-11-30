# Agent Communication MVP Agents

This project defines exactly three product agents:

| Agent | Identity | Responsibility | Tools | Pipeline Stage |
| --- | --- | --- | --- | --- |
| Coordinator Agent | `coordinator` | Accepts UI tasks, opens connection requests, coordinates routing, records task state, and returns final results. | Control Plane client, notification writer, adapter boundary. | Intake and finalization |
| Analytics Agent | `analytics` | Produces synthetic analytics summaries and artifact metadata. | Synthetic data generator, artifact metadata builder. | Analysis |
| Reviewer Agent | `reviewer` | Reviews analytics output and approves or rejects the final artifact. | Review checklist evaluator. | Review |

All agent traffic crosses connector boundaries and the allowlisted Transport Router. There is no direct agent-to-agent network dependency in Phase 1.
