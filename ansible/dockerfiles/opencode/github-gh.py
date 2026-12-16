#!/usr/bin/env python3
import base64
import json
import os
import socket
import socketserver
import subprocess
import sys

SOCKET_PATH = "/run/opencode/gh.sock"
WORKSPACE = "/workspace"
WORKSPACE_SOURCE = os.environ.get("OPENCODE_SANDBOX_WORKSPACE", "/workspace-sandbox")
ALLOWED_PR = {
    "checks",
    "comment",
    "create",
    "diff",
    "edit",
    "list",
    "ready",
    "status",
    "view",
}
FORMATTABLE_PR = {"checks", "list", "status", "view"}


def has_formatter_arg(argv):
    for arg in argv:
        if arg in ("--jq", "-q", "--template"):
            return True
        if arg.startswith("--jq=") or arg.startswith("--template="):
            return True
        if arg.startswith("-q") and not arg.startswith("--"):
            return True
        if arg.startswith("-t") and not arg.startswith("--"):
            return True
    return False


def allowed(argv):
    if argv in (["--version"], ["version"], ["--help"]):
        return True
    if argv == ["auth", "status"]:
        return True
    if argv and argv[0] == "search":
        return not has_formatter_arg(argv[1:])
    if len(argv) >= 2 and argv[0] == "pr" and argv[1] in ALLOWED_PR:
        return argv[1] not in FORMATTABLE_PR or not has_formatter_arg(argv[2:])
    return False


def resolve_cwd(cwd):
    if not isinstance(cwd, str):
        return None
    real = os.path.realpath(cwd)
    if real != WORKSPACE and not real.startswith(WORKSPACE + os.sep):
        return None
    if not os.path.isdir(real):
        return None
    return real


def git_output(cwd, *args):
    try:
        result = subprocess.run(
            ["git", "-C", cwd, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=30,
            check=False,
        )
    except Exception:
        return ""
    return result.stdout if result.returncode == 0 else ""


def github_proxy_base():
    try:
        result = subprocess.run(
            ["git", "config", "--system", "--get-regexp", r"^url\..*\.insteadof$"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=30,
            check=False,
        )
    except Exception:
        return None
    for line in result.stdout.splitlines():
        key, _, value = line.partition(" ")
        if (
            value in ("https://github.com/", "git@github.com:")
            and key.startswith("url.")
            and key.endswith(".insteadof")
        ):
            return key[len("url.") : -len(".insteadof")]
    return None


GITHUB_PREFIXES = (
    "https://github.com/",
    "http://github.com/",
    "ssh://git@github.com/",
    "git@github.com:",
)


def github_owner_repo(url, base):
    for prefix in (base, *GITHUB_PREFIXES):
        if not prefix or not url.startswith(prefix):
            continue
        path = url[len(prefix) :]
        if path.endswith(".git"):
            path = path[: -len(".git")]
        parts = path.strip("/").split("/")
        if len(parts) == 2 and all(parts):
            return f"{parts[0]}/{parts[1]}"
        return None
    return None


def remote_urls(cwd):
    remotes = {}
    for field in ("url", "pushurl"):
        pattern = r"^remote\..*\." + field + "$"
        listing = git_output(cwd, "config", "--local", "--get-regexp", pattern)
        for line in listing.splitlines():
            key, _, url = line.partition(" ")
            name = key[len("remote.") : -len(f".{field}")]
            remotes.setdefault(name, {}).setdefault(field, url)
    return remotes


# gh resolves the repository from `git remote -v`, which reports the URL after
# the insteadOf rewrite, so it sees the local proxy instead of github.com. Its
# git therefore runs without the system config, which leaves the stored URL
# visible, and gets a proxy push URL for remotes that have none. A push URL the
# repository configured itself is left alone unless it also points at GitHub.
# The gh git wrapper restores the system rewrite for push commands.
def github_remote_config(cwd):
    base = github_proxy_base()
    config = {}
    if not base:
        return False, config
    has_github_remote = False
    for name, urls in remote_urls(cwd).items():
        owner_repo = github_owner_repo(urls.get("url", ""), base)
        if not owner_repo:
            continue
        has_github_remote = True
        push_url = urls.get("pushurl")
        if push_url is None:
            config[f"remote.{name}.pushurl"] = f"{base}{owner_repo}.git"
            continue
        push_owner_repo = github_owner_repo(push_url, base)
        if push_owner_repo:
            config[f"remote.{name}.pushurl"] = f"{base}{push_owner_repo}.git"
    return has_github_remote, config


def github_push_urls(cwd):
    """Return push URL config overrides for GitHub remotes in cwd."""
    _, config = github_remote_config(cwd)
    return config


def run_gh(request):
    argv = request.get("argv")
    if not isinstance(argv, list) or not all(isinstance(arg, str) for arg in argv):
        return {"error": "invalid command"}
    if not allowed(argv):
        return {"error": "command not allowed"}
    cwd = resolve_cwd(request.get("cwd"))
    if cwd is None:
        return {"error": "working directory is outside the workspace"}
    token = os.environ.get("GH_TOKEN", "").strip()
    if not token:
        return {"error": "GitHub authentication is not configured"}
    try:
        stdin_data = base64.b64decode(request.get("stdin", ""))
    except Exception:
        return {"error": "invalid stdin"}
    command = [
        "bwrap",
        "--die-with-parent",
        "--unshare-user",
        "--unshare-pid",
        "--unshare-uts",
        "--unshare-ipc",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--ro-bind",
        "/usr",
        "/usr",
        "--ro-bind-try",
        "/bin",
        "/bin",
        "--ro-bind-try",
        "/sbin",
        "/sbin",
        "--ro-bind-try",
        "/lib",
        "/lib",
        "--ro-bind-try",
        "/lib64",
        "/lib64",
        "--ro-bind",
        "/etc",
        "/etc",
        "--ro-bind-try",
        "/etc/resolv.conf",
        "/etc/resolv.conf",
        "--ro-bind-try",
        "/etc/hosts",
        "/etc/hosts",
        "--ro-bind-try",
        "/etc/hostname",
        "/etc/hostname",
        "--dev",
        "/dev",
        "--tmpfs",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--bind",
        WORKSPACE_SOURCE,
        WORKSPACE,
        "--chdir",
        cwd,
        "--",
        "/usr/bin/gh",
        *argv,
    ]
    environment = {
        "PATH": "/usr/local/lib/opencode/gh-sandbox-bin:/usr/bin:/bin",
        "HOME": "/tmp",
        "GH_TOKEN": token,
        "GH_PROMPT_DISABLED": "1",
        "GH_PAGER": "cat",
        "PAGER": "cat",
        "GIT_PAGER": "cat",
        "BROWSER": "true",
        "GIT_TERMINAL_PROMPT": "0",
    }
    has_github_remote, push_urls = github_remote_config(cwd)
    for index, (key, value) in enumerate(push_urls.items()):
        environment[f"GIT_CONFIG_KEY_{index}"] = key
        environment[f"GIT_CONFIG_VALUE_{index}"] = value
    if push_urls:
        environment["GIT_CONFIG_COUNT"] = str(len(push_urls))
    if has_github_remote:
        environment["GIT_CONFIG_NOSYSTEM"] = "1"
    try:
        process = subprocess.run(
            command,
            input=stdin_data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=300,
            check=False,
            env=environment,
        )
    except Exception:
        return {"error": "failed to execute gh"}
    return {
        "returncode": process.returncode,
        "stdout": base64.b64encode(process.stdout).decode(),
        "stderr": base64.b64encode(process.stderr).decode(),
    }


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline(64 * 1024 * 1024)
        if not line:
            return
        try:
            response = run_gh(json.loads(line))
        except Exception:
            response = {"error": "invalid request"}
        self.wfile.write((json.dumps(response) + "\n").encode())


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


def serve():
    try:
        os.unlink(SOCKET_PATH)
    except FileNotFoundError:
        pass
    server = Server(SOCKET_PATH, Handler)
    os.chmod(SOCKET_PATH, 0o666)
    server.serve_forever()


def client():
    argv = sys.argv[1:]
    stdin_data = b""
    if not sys.stdin.isatty():
        stdin_data = sys.stdin.buffer.read()
    request = {
        "argv": argv,
        "cwd": os.getcwd(),
        "stdin": base64.b64encode(stdin_data).decode(),
    }
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.connect(SOCKET_PATH)
        sock.sendall(json.dumps(request).encode() + b"\n")
        response_line = b""
        while not response_line.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                break
            response_line += chunk
        response = json.loads(response_line)
    except Exception:
        print("gh: GitHub authentication helper is unavailable", file=sys.stderr)
        return 1
    finally:
        sock.close()
    if "error" in response:
        print(f"gh: {response['error']}", file=sys.stderr)
        return 1
    if response.get("stdout"):
        sys.stdout.buffer.write(base64.b64decode(response["stdout"]))
    if response.get("stderr"):
        sys.stderr.buffer.write(base64.b64decode(response["stderr"]))
    return int(response.get("returncode", 1))


def main():
    if os.path.basename(sys.argv[0]) == "github-gh.py" and sys.argv[1:2] == ["serve"]:
        serve()
        return 0
    return client()


if __name__ == "__main__":
    sys.exit(main())
