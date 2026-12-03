"""The container images a full-stack scaffold runs beside its own code (R11): Postgres, and the browsers the
end-to-end tests drive.

Each is pinned twice, to a version tag (for people) and to the digest of that tag (for Docker, which then takes no
other image under the same name). `its scaffold` writes them into `compose.yaml` and the browser image's Dockerfile
(`templates/workspace/`). To move to a new version, change the tag and the digest together: `docker buildx
imagetools inspect NAME:TAG` prints the digest. For the browser image also change PLAYWRIGHT, and the
`package.json` and `package-lock.json` beside its Dockerfile, which the unit tests hold to the same version.

Everything here is pure.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Image:
    name: str
    tag: str
    digest: str  # `sha256:` and 64 hex digits: the tag's manifest list, so every platform gets its own build

    @property
    def reference(self) -> str:
        """What Docker pulls: the name, the tag (which Docker ignores beside a digest) and the digest."""
        return f"{self.name}:{self.tag}@{self.digest}"


POSTGRES = Image("postgres", "17.12-alpine", "sha256:f9cf3e1f0066f0eb0c48707d864f0ac5941e9ff454a072077d97a4d278d07d73")
# Playwright's image holds the browsers of one Playwright release, and only that release's client can drive them.
PLAYWRIGHT = "1.65.2"
BROWSER = Image("mcr.microsoft.com/playwright", f"v{PLAYWRIGHT}-noble",
                "sha256:d25b33f3d4d72b7cdc149823ebe8ced8df5d9cd2ceb543cfc92e1bfac071d2e5")


def variables() -> dict[str, str]:
    """What the workspace templates are filled in with."""
    return {"postgres_image": POSTGRES.reference, "browser_image": BROWSER.reference,
            "playwright_version": PLAYWRIGHT}
