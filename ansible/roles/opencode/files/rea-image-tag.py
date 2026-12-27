#!/usr/bin/env python3

import hashlib
import pathlib
import sys


def main() -> int:
    if len(sys.argv) != 4:
        usage = f"usage: {sys.argv[0]} DOCKERFILE VERSION FAMILIES"
        print(usage, file=sys.stderr)
        return 2

    dockerfile_path, version, families = sys.argv[1:4]
    dockerfile = pathlib.Path(dockerfile_path).read_bytes()
    digest = hashlib.sha256(
        dockerfile + b"|" + version.encode() + b"|" + families.encode()
    )
    print(f"{version}-{digest.hexdigest()[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
