"""Run the DFX reader on an explicitly selected SSH host."""

import io
import json
import re
import shlex
import subprocess
import tarfile
import tempfile
from contextlib import contextmanager
from pathlib import Path


REMOTE_RUNNER = """
import json
import os
import signal
import subprocess
import sys

root = sys.argv[1]
request = json.load(sys.stdin)
env = {"PATH": os.environ["PATH"], **request["env"]}
env.update(HOME=root, XDG_CONFIG_HOME=root + "/config", XDG_DATA_HOME=root + "/data",
           XDG_CACHE_HOME=root + "/cache", DSH_HOME=root + "/dsh", DSH_AGENTS_HOME=root + "/agents")
os.chdir(root)
binary = request["binary"]
child = subprocess.Popen([binary, *request["args"]], env=env, start_new_session=True)
try:
    sys.exit(child.wait(timeout=60))
except subprocess.TimeoutExpired:
    os.killpg(child.pid, signal.SIGKILL)
    child.wait()
    sys.exit(124)
"""


class RemoteDsh:
    def __init__(self, ssh, root, binary, service_port, model_port):
        self.ssh = ssh
        self.root = root
        self.binary = binary
        self.service_url = f"https://127.0.0.1:{service_port}"
        self.model_url = f"http://127.0.0.1:{model_port}"

    def run(self, args, *, workspace, room, token):
        command = shlex.join(["python3", "-c", REMOTE_RUNNER, self.root])
        payload = {
            "binary": self.binary,
            "args": args,
            "env": {
                "TEAM_URL": self.service_url, "TEAM_WORKSPACE": workspace, "TEAM_ROOM_ID": room,
                "TEAM_TOKEN": token, "NODE_EXTRA_CA_CERTS": self.root + "/root.crt",
                "DEEPSEEK_BASE_URL": self.model_url, "DEEPSEEK_API_KEY": "fixture-key",
                "DSH_TELEMETRY_DISABLED": "1", "NO_PROXY": "127.0.0.1,localhost",
            },
        }
        return subprocess.run([*self.ssh, command], input=json.dumps(payload), capture_output=True,
                              text=True, timeout=70)


@contextmanager
def remote_dsh(host, binary, *, bundle, ca_file, service_port, model_port, ssh_config=None):
    if not host or host.startswith("-") or any(char.isspace() for char in host):
        raise ValueError("Use a single SSH host or host alias")
    with tempfile.TemporaryDirectory(prefix="qm-dfx-ssh-", dir="/tmp") as directory:
        base = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                "-o", "StrictHostKeyChecking=yes", "-o", "ExitOnForwardFailure=yes"]
        if ssh_config:
            base.extend(["-F", ssh_config])
        base.extend(["-S", str(Path(directory) / "mux")])
        clean_connection = [*base, "-o", "ClearAllForwardings=yes"]
        subprocess.run([*clean_connection, "-M", "-f", "-N", host], check=True, timeout=15)
        ssh = [*clean_connection, "-T", host]
        root = None
        try:
            def forward(port):
                output = subprocess.check_output(
                    [*base, "-O", "forward", "-R", f"127.0.0.1:0:127.0.0.1:{port}", host],
                    text=True, timeout=10,
                )
                remote_port = int(output.strip())
                if not 1 <= remote_port <= 65535:
                    raise ValueError("Invalid forwarded port")
                return remote_port

            check = "import tempfile; print(tempfile.mkdtemp(prefix='qm-dfx-dsh-',dir='/tmp'))"
            result = subprocess.check_output([*ssh, shlex.join(["python3", "-c", check])],
                                             text=True, timeout=10).strip()
            if re.fullmatch(r"/tmp/qm-dfx-dsh-[a-z0-9_]+", result) is None:
                raise ValueError("SSH host returned an unexpected test directory")
            root = result
            payload = io.BytesIO()
            with tarfile.open(fileobj=payload, mode="w") as archive:
                archive.add(bundle, arcname="bundle")
                archive.add(ca_file, arcname="root.crt")
            subprocess.run([*ssh, shlex.join(["tar", "-xf", "-", "-C", root])],
                           input=payload.getvalue(), check=True, timeout=15)
            yield RemoteDsh(ssh, root, binary, forward(service_port), forward(model_port))
        finally:
            try:
                if root is not None:
                    cleanup = "import shutil,sys; shutil.rmtree(sys.argv[1])"
                    subprocess.run([*ssh, shlex.join(["python3", "-c", cleanup, root])],
                                   check=True, timeout=10)
            finally:
                subprocess.run([*base, "-O", "exit", host], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=10)
