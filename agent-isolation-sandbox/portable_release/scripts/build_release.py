#!/usr/bin/env python3
import hashlib
import shutil
import tarfile
import tempfile
from pathlib import Path


PORTABLE_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = PORTABLE_ROOT.parent
VERSION = (PORTABLE_ROOT / "PORTABLE_RELEASE_VERSION").read_text(encoding="utf-8").strip()
ARCHIVE_NAME = f"connexin-portable-{VERSION}.tar.gz"
RELEASES_DIR = PORTABLE_ROOT / "releases"
MANIFEST = PORTABLE_ROOT / "PORTABLE_RELEASE_MANIFEST.txt"


def manifest_paths() -> list[str]:
    return [
        line.strip()
        for line in MANIFEST.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def source_for(path: str) -> Path:
    portable_source = PORTABLE_ROOT / path
    if portable_source.exists():
        return portable_source
    workspace_source = WORKSPACE_ROOT / path
    if workspace_source.exists():
        return workspace_source
    raise FileNotFoundError(path)


def copy_allowlist(stage_root: Path) -> None:
    for rel in manifest_paths():
        source = source_for(rel)
        dest = stage_root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest)
        if rel == "gateway/main.py":
            text = dest.read_text(encoding="utf-8")
            legacy_agent_card_url = "http://" + "localhost" + ":18080/a2a"
            text = text.replace(
                'TOKEN_ENV_VAR = "CONNEXIN_GATEWAY_TOKEN"\n',
                'TOKEN_ENV_VAR = "CONNEXIN_GATEWAY_TOKEN"\nTOKEN_FILE_ENV_VAR = "CONNEXIN_GATEWAY_TOKEN_FILE"\n',
            )
            text = text.replace(
                "\n\ndef require_gateway_auth(authorization: str | None = Header(default=None)) -> None:\n"
                "    expected_token = os.environ.get(TOKEN_ENV_VAR)\n",
                "\n\ndef configured_gateway_token() -> str | None:\n"
                "    token_file = os.environ.get(TOKEN_FILE_ENV_VAR, '').strip()\n"
                "    if token_file:\n"
                "        try:\n"
                "            with open(token_file, encoding='utf-8') as handle:\n"
                "                value = handle.read().strip()\n"
                "        except OSError:\n"
                "            return None\n"
                "        return value or None\n"
                "    value = os.environ.get(TOKEN_ENV_VAR)\n"
                "    return value.strip() if value else None\n"
                "\n\n"
                "def require_gateway_auth(authorization: str | None = Header(default=None)) -> None:\n"
                "    expected_token = configured_gateway_token()\n",
            )
            text = text.replace(
                f'"url": "{legacy_agent_card_url}",',
                '"url": os.environ.get("CONNEXIN_PUBLIC_A2A_URL", "https://example.invalid/a2a"),',
            )
            text = text.replace(
                '"defaultInputModes": ["application/json", "text/plain"],',
                '"defaultInputModes": ["application/json"],',
            )
            text = text.replace(
                '"inputModes": ["application/json", "text/plain"],',
                '"inputModes": ["application/json"],',
            )
            dest.write_text(text, encoding="utf-8")


def build_archive() -> tuple[Path, Path, str]:
    RELEASES_DIR.mkdir(parents=True, exist_ok=True)
    archive_path = RELEASES_DIR / ARCHIVE_NAME
    checksum_path = RELEASES_DIR / f"{ARCHIVE_NAME}.sha256"
    if archive_path.exists():
        archive_path.unlink()
    if checksum_path.exists():
        checksum_path.unlink()

    with tempfile.TemporaryDirectory(prefix="connexin-portable-stage-") as tmp:
        stage_parent = Path(tmp)
        root_name = f"connexin-portable-{VERSION}"
        stage_root = stage_parent / root_name
        stage_root.mkdir()
        copy_allowlist(stage_root)
        with tarfile.open(archive_path, "w:gz") as tar:
            tar.add(stage_root, arcname=root_name)

    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    checksum_path.write_text(f"{digest}  {archive_path.name}\n", encoding="utf-8")
    return archive_path, checksum_path, digest


def main() -> int:
    archive, checksum, digest = build_archive()
    print(f"ARCHIVE: {archive.relative_to(WORKSPACE_ROOT)}")
    print(f"CHECKSUM: {checksum.relative_to(WORKSPACE_ROOT)}")
    print(f"SHA256: {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
