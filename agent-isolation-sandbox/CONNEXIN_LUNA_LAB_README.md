# Connexin Luna Lab Demo

This is an isolated cross-device demonstration lab. It does not modify stable Connexin 0.3.2, signed release artifacts, PostgreSQL, MIMIC, OMOP, `/data`, Tailscale, firewall, or any baseline Compose file.

## Topology

```text
TGF-b Luna host script
  -> 127.0.0.1:29290 on TGF-b
  -> restricted OpenSSH reverse tunnel
  -> 127.0.0.1:19290 on Connexin
  -> connexin-luna-lab external_edge
  -> gateway
  -> message_bus
  -> worker using Luna
  -> reviewer
  -> gateway
  -> signed lab response
```

All Connexin lab containers use the `connexin-luna-lab` prefix and run with non-root users, `cap_drop: ALL`, `no-new-privileges:true`, read-only root filesystems, `/tmp` tmpfs, and CPU/memory/PID limits.

## Meeting Commands

Start the isolated lab:

```bash
./connexin-luna-lab start
```

Watch sanitized Connexin-side events:

```bash
./connexin-luna-lab watch
```

Run the complete TGF-b-side demo:

```bash
./connexin-luna-lab demo
```

Show status:

```bash
./connexin-luna-lab status
```

Stop the lab:

```bash
./connexin-luna-lab stop
```

## Cleanup / Rollback

```bash
./connexin-luna-lab stop
docker compose -p connexin-luna-lab -f docker-compose.connexin-luna-lab.yml down --volumes
ssh -i /root/.ssh/connexin_tgfb_luna_deploy omar@138.68.59.100 'rm -rf /home/omar/tgfb-luna-lab'
```

This removes only lab resources. It does not touch stable Connexin runtime services or data.
