# Connexin Release Process

This is the maintainer-side process for a private registry-backed release.

## Inputs

- private Git repository access for maintainers
- configured private OCI registry
- selected channel: `stable` or `beta`
- selected edition: `runtime` or `admin`
- semantic release version; mutable tags such as `latest` are not allowed

## Local Rehearsal

The maintainer tool can produce a dry-run manifest with deterministic fake
digests for local validation:

```bash
python3 distribution/maintainer/build_release.py \
  --registry registry.example.invalid \
  --namespace connexin \
  --version 0.2.0-test \
  --channel beta \
  --edition runtime \
  --dry-run \
  --allow-dirty
```

## Real Private Release

A real release must:

1. Run baseline and distribution tests.
2. Refuse dirty Git state unless this is an explicit development rehearsal.
3. Build the five runtime images:
   - `external-edge`
   - `gateway`
   - `message-bus`
   - `worker`
   - `reviewer`
4. Push only versioned images to the private registry.
5. Record immutable image digests.
6. Generate a versioned release manifest and checksum.
7. Generate SBOM/provenance where configured tooling supports it.
8. Sign images and manifests using the selected secure mechanism.
9. Publish to `stable` only after validations pass.

The current local implementation does not log in to a registry or push images.
