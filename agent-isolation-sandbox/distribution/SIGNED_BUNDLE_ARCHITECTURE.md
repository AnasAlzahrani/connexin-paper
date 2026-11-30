# Signed Bundle Architecture

Connexin signed-bundle distribution replaces registry-dependent delivery with
versioned Docker image archives and a signed release manifest.

## Flow

```text
Maintainer
  -> builds five runtime images
  -> exports one Docker image bundle per service
  -> signs the canonical release manifest
  -> publishes artifacts over HTTPS

Administrator
  -> creates a one-time invitation through the enrollment service

Recipient CLI
  -> redeems invitation
  -> receives an opaque device credential
  -> downloads only authorized bundle artifacts
  -> verifies signatures, checksums, sizes, service names, architecture, edition, and channel
  -> runs docker load
  -> creates recipient-local secrets and Compose
```

## Required Bundles

- `external-edge`
- `gateway`
- `message-bus`
- `worker`
- `reviewer`

The five services remain separate. They are not combined into one image or one
container.

## Backends

- `signed-bundle`: production default
- `local-file`: offline and test installation from a trusted signed bundle
- `oci-registry`: reserved extension point, not required now

The current implementation does not require Harbor, GHCR, Docker Hub, or any OCI
registry.
