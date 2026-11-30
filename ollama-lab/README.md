# Ollama Cloud WebUI

Private Open WebUI deployment connected to Ollama Cloud. No local model runtime
is installed in this Compose stack.

## Access

- Tailscale HTTPS: https://connexin.tail0a1917.ts.net

The interface is available only to devices signed in to this Tailscale
network. Secure session cookies are enabled, so use the HTTPS address above.

The first account created in Open WebUI becomes the administrator. New
sign-ups are disabled by Open WebUI after that bootstrap account is created.

Configure the provider in **Admin Panel > Settings > Connections**:

- URL: `https://ollama.com/v1`
- API key: an Ollama Cloud API key entered directly in the WebUI

## Operations

```sh
cd /opt/ollama-lab
docker compose ps
docker compose logs -f
```

Model inference runs in Ollama Cloud. Prompts and responses therefore leave this
VPS and are handled under the Ollama account associated with the API key.
