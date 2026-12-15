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
