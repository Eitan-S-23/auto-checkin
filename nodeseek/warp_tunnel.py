"""Start an owned WARP proxy, reconnecting through supported WireGuard ports."""

import os
from pathlib import Path
import re
import subprocess
import time


# Cloudflare's documented WireGuard fallback ports. Keep the generated host/key.
# https://developers.cloudflare.com/cloudflare-one/team-and-resources/devices/cloudflare-one-client/deployment/firewall/#wireguard
PORTS = (None, 500, 1701, 4500)
TRACE_URLS = (
    "https://www.cloudflare.com/cdn-cgi/trace",
    "https://1.1.1.1/cdn-cgi/trace",  # Also test without tunnel DNS resolution.
)
PROBES_PER_PORT = 6
ENDPOINT = re.compile(
    r"^(Endpoint[ \t]*=[ \t]*)(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.-]+):([0-9]+)[ \t]*$",
    re.MULTILINE,
)


def probe(url):
    """Never return raw curl output: it may contain sensitive network details."""
    try:
        result = subprocess.run(
            ["curl", "--fail", "--silent", "--connect-timeout", "5", "--max-time", "10",
             "--proxy", "socks5h://127.0.0.1:40000", "--noproxy", "", url],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=12,
        )
    except subprocess.TimeoutExpired:
        return False, "probe timed out"
    if result.returncode:
        return False, f"curl exit {result.returncode}"
    if any(line in ("warp=on", "warp=plus") for line in result.stdout.splitlines()):
        return True, "warp=on/plus"
    return False, "trace did not confirm WARP"


def stop(process):
    """Wait for our process to release the SOCKS port before starting another."""
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


def start_tunnel(runtime, ports=PORTS):
    profile = (runtime / "wgcf-profile.conf").read_text()
    matches = list(ENDPOINT.finditer(profile))
    if len(matches) != 1 or not 0 < int(matches[0][3]) < 65536:
        raise ValueError("Invalid generated endpoint")
    original_port = int(matches[0][3])
    selected_ports = tuple(dict.fromkeys(original_port if p is None else p for p in ports))
    for index, port in enumerate(selected_ports, 1):
        active = ENDPOINT.sub(lambda m: f"{m[1]}{m[2]}:{port}", profile)
        active_path = runtime / "wgcf-active.conf"
        active_path.write_text(active)
        active_path.chmod(0o600)
        print(f"WARP connection {index}/{len(selected_ports)}: UDP port {port}", flush=True)
        process = None
        ready = False
        reason = "proxy did not start"
        try:
            with (runtime / "wireproxy.log").open("ab") as log:
                process = subprocess.Popen(
                    [str(runtime / "wireproxy"), "-c", str(runtime / "wireproxy.conf")],
                    stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                )
            (runtime / "wireproxy.pid").write_text(str(process.pid) + "\n")
            for attempt in range(PROBES_PER_PORT):
                if process.poll() is not None:
                    reason = "owned proxy process exited"
                    break
                ready, reason = probe(TRACE_URLS[attempt % len(TRACE_URLS)])
                if ready:
                    print(f"::notice title=WARP connection::WARP SOCKS5 proxy verified "
                          f"on UDP port {port} (attempt {index}/{len(selected_ports)})", flush=True)
                    return True
                if attempt + 1 < PROBES_PER_PORT:
                    time.sleep(3)
        finally:
            if not ready:
                if process is not None:
                    stop(process)
                (runtime / "wireproxy.pid").unlink(missing_ok=True)
        print(f"::warning title=WARP connection::UDP port {port} unavailable: {reason}", flush=True)
    print("::error title=WARP connection::All WARP connection attempts failed; "
          "check-in cannot use this proxy. No direct fallback was attempted.", flush=True)
    return False


def main():
    os.umask(0o077)
    runtime = Path(__file__).resolve().parents[1] / ".cache/nodeseek/warp"
    try:
        return 0 if start_tunnel(runtime) else 1
    except Exception as error:
        print(f"::error title=WARP connection::Proxy startup failed ({type(error).__name__}); "
              "private configuration and logs are not published.", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
