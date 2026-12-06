"""Exercise real forwarded TCP across a conntrack counter reset in isolated network namespaces."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "Scripts/Dashboard/traffic"


def verify(work):
    plugin = (SOURCE / "devnet.traffic").read_text()
    decoder = plugin[plugin.index("function historyFlows"):plugin.index("function snapshot")]
    collector = (SOURCE / "recent.uc").read_text().split("uloop.init();")[0]
    functions = "\n".join(line for line in collector.splitlines() if not line.startswith("import "))
    prefix = "import * as fs from 'fs';\nconst limit=512;\n" + decoder + functions + "\n"
    ucode = os.getenv("UCODE", "ucode")
    script = work / "test.uc"
    script.write_text(prefix + (SOURCE / "test-recent.uc").read_text())
    subprocess.run([ucode, script], check=True)
    script.write_text(prefix + (HERE / "check.uc").read_text())
    proof = subprocess.check_output([ucode, script, work / "evidence.json"])
    (work / "ui-data.json").write_bytes(proof)
    row, = json.loads(proof)["groups"]["rows"]
    print(f"PASS one connection, one server, {row['rx']} received and {row['tx']} sent")


def main():
    with tempfile.TemporaryDirectory(prefix="devnet-history-test-") as scratch:
        work = Path(scratch)
        subprocess.run(["unshare", "-Urn", "bash", HERE / "network.sh", work,
                        SOURCE / "recent.nft"], check=True,
                       env=dict(os.environ, DEVNET_TEST_PARENT_NETNS=os.readlink("/proc/self/ns/net")))
        verify(work)


if __name__ == "__main__":
    main()
