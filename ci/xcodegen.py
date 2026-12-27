"""Materialize one pinned Homebrew executable under the ephemeral runner directory."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
import tarfile
from urllib.request import Request, urlopen

DIGEST = "840226c324d2dccfd94794908bf80e34afbfdce0a014e69b4cefd42671f310a6"
SIZE = 2190963
PACKAGE = "homebrew/core/xcodegen"


def install(raw, destination):
    if len(raw) != SIZE or sha256(raw).hexdigest() != DIGEST:
        raise ValueError("unexpected XcodeGen package")
    with tarfile.open(fileobj=BytesIO(raw), mode="r:gz") as tar:
        files = [m for m in tar if m.name == "xcodegen/2.44.1/bin/xcodegen"]
        if len(files) != 1 or not files[0].isfile() or not 0 < files[0].size < 16_000_000:
            raise ValueError("unexpected XcodeGen layout")
        with destination.open("xb") as output:
            output.write(tar.extractfile(files[0]).read())
    destination.chmod(0o700)


def fetch():
    # Anonymous package pull. Do not forward the registry response token on redirects.
    with urlopen(f"https://ghcr.io/token?service=ghcr.io&scope=repository:{PACKAGE}:pull", timeout=30) as response:
        token = json.load(response)["token"]
    request = Request(f"https://ghcr.io/v2/{PACKAGE}/blobs/sha256:{DIGEST}")
    request.add_unredirected_header("Authorization", "Bearer " + token)
    with urlopen(request, timeout=40) as response:
        return response.read(SIZE + 1)


if __name__ == "__main__":
    try:
        install(fetch(), Path(sys.argv[1]))
    except Exception:
        sys.exit("Pinned XcodeGen download or verification failed")
    print("XcodeGen 2.44.1 package SHA-256", DIGEST)
